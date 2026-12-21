"""Document intake: turn an uploaded file into note text, with a quality verdict.

Blueprint 3.1 steps 2-3 and the section 27 "document quality" gate. A file is never trusted by its
name: the type comes from its first bytes. Nothing here codes anything; it only produces text and
says how much to trust it.

  text PDF, DOCX, TXT   text is read directly, with page numbers kept
  scanned PDF, image    OCR (Tesseract) page by page, with the engine's confidence kept
  CSV                   one encounter per row, with the note column found or named

Quality is a traffic light, using the same hard / soft / info words as the coding findings:
  red    a hard finding: do not code from this, ask for a better source
  amber  a soft finding: usable, but a person should look at the source
  green  nothing found
"""
from __future__ import annotations

import csv
import io
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

MAX_BYTES = 12 * 1024 * 1024
MAX_DOCX_UNPACKED = 4 * MAX_BYTES   # a .docx is a zip: 12 MB of it can declare gigabytes, all read into memory on opening
MAX_XLSX_UNPACKED = 4 * MAX_BYTES   # an .xlsx is a zip too, held to the same bound
MAX_XLSX_CELLS = 200_000            # a hospital bill or lab sheet is far smaller; more is read up to here and flagged
MAX_PAGES = 30
MAX_CSV_ROWS = 200
MAX_CELL_CHARS = 20_000
MIN_NOTE_CHARS = 40
OCR_DPI = 200
OCR_RED_BELOW = 55.0      # mean word confidence (0-100): too poor to read reliably
OCR_AMBER_BELOW = 80.0
TEXT_PAGE_MIN = 20        # a page with fewer characters than this is probably blank or unreadable


class IntakeError(ValueError):
    """The file cannot be used at all (wrong type, too big, corrupt)."""


class IntakeUnavailable(IntakeError):
    """This server could not read the file this time (no OCR engine, or reading ran out of time). The file itself may
    be fine, so the same file may be read later. A person sees the same message either way; a sending system is told
    to send it again (inbound_api.py)."""


NAME_MAX = 200   # characters of a file's name


def clean_name(raw: str | None, encoded: bool = True) -> str:
    """A file's name as its sender gave it, made fit to keep and to show: the last part of any path, no control
    characters, at most NAME_MAX characters. Empty when none was given. `encoded` says the name is percent-encoded,
    as it is in the X-File-Name header. The name is checked against the content and shown to people; it is never
    used as a path."""
    from urllib.parse import unquote
    name = unquote(raw or "", errors="replace") if encoded else (raw or "")
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = " ".join("".join(ch if ch.isprintable() else " " for ch in name).split())
    if len(name) > NAME_MAX:
        raise IntakeError(f"The file name is longer than {NAME_MAX} characters.")
    return name


def upload_name(header: str | None, query: str = "") -> str:
    """The name of an uploaded file: from the X-File-Name header, which stays out of addresses and so out of request
    logs, or, for callers that still send it there, from the `filename` query parameter."""
    return clean_name(header) or clean_name(query, encoded=False)


def ocr_available() -> bool:
    return shutil.which("tesseract") is not None


def _finding(severity: str, fid: str, message: str, page: int | None = None) -> dict:
    return {"id": fid, "severity": severity, "message": message, "page": page}


# --------------------------------------------------------------------------- type sniffing
def sniff(data: bytes, filename: str = "") -> str:
    """pdf | docx | xlsx | png | jpeg | tiff | csv | txt. Magic bytes first; the name only breaks ties."""
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:4] == b"PK\x03\x04":
        import zipfile
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    # The sizes the archive declares are what the reader will unpack, never more (zipfile stops there).
                    if sum(i.file_size for i in z.infolist()) > MAX_DOCX_UNPACKED:
                        raise IntakeError(f"This Word file unpacks to more than {MAX_DOCX_UNPACKED // (1024 * 1024)} MB. "
                                          "It was not opened.")
                    if z.getinfo("word/document.xml").file_size > MAX_BYTES:      # its text: no more than a text file may hold
                        raise IntakeError(f"The text of this Word file is larger than {MAX_BYTES // (1024 * 1024)} MB. "
                                          "It was not opened.")
                    return "docx"
                if "xl/workbook.xml" in z.namelist():
                    if sum(i.file_size for i in z.infolist()) > MAX_XLSX_UNPACKED:
                        raise IntakeError(f"This Excel file unpacks to more than {MAX_XLSX_UNPACKED // (1024 * 1024)} MB. "
                                          "It was not opened.")
                    return "xlsx"
        except zipfile.BadZipFile as e:
            raise IntakeError("The file looks like a zip archive but cannot be opened.") from e
        raise IntakeError("Only Word (.docx) and Excel (.xlsx) archives are accepted here, not other zip files. "
                          "A zip of a patient's documents goes to the patient bundle upload.")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise IntakeError("This is an old Office file (.xls or .doc). Save it as .xlsx or .docx and upload that.")
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    head = data[:4096]
    if b"\x00" in head:
        raise IntakeError("This file type is not supported. Use PDF, Word, an image, CSV or plain text.")
    ext = Path(filename).suffix.lower()
    if ext == ".csv":
        return "csv"
    return "txt"


def _decode(data: bytes) -> tuple[str, bool]:
    """UTF-8 (with or without a BOM) first; Latin-1 as a flagged fallback."""
    try:
        return data.decode("utf-8-sig"), False
    except UnicodeDecodeError:
        return data.decode("latin-1"), True


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{4,}", "\n\n\n", text).strip()


# --------------------------------------------------------------------------- OCR
def _tesseract(png_path: Path) -> tuple[str, float | None]:
    """Run Tesseract on one image. Returns text and the mean word confidence (0-100)."""
    try:
        r = subprocess.run(["tesseract", str(png_path), "stdout", "-l", "eng", "--psm", "6", "tsv"],
                           capture_output=True, text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired as e:
        raise IntakeUnavailable("Reading the scan took too long. Try a smaller or cleaner file.") from e
    if r.returncode != 0:
        raise IntakeError("The OCR engine could not read this image.")
    lines: dict[tuple[str, str, str], list[str]] = {}
    confs: list[float] = []
    for row in r.stdout.splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or c[0] != "5":
            continue
        word, conf = c[11].strip(), float(c[10])
        if not word or conf < 0:
            continue
        lines.setdefault((c[2], c[3], c[4]), []).append(word)
        confs.append(conf)
    text = "\n".join(" ".join(w) for _, w in sorted(lines.items(), key=lambda kv: tuple(int(x) for x in kv[0])))
    return text, (sum(confs) / len(confs) if confs else None)


def _ocr_images(images: list) -> list[dict]:
    """images: list of PIL images. One page dict per image."""
    pages = []
    with tempfile.TemporaryDirectory() as d:
        for i, im in enumerate(images, 1):
            p = Path(d) / f"p{i}.png"
            im.convert("L").save(p)
            text, conf = _tesseract(p)
            pages.append({"page": i, "method": "ocr", "text": _tidy(text), "confidence": None if conf is None else round(conf, 1)})
    return pages


def _open_image(data: bytes):
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 60_000_000
    try:
        im = Image.open(io.BytesIO(data))
        frames = []
        n = getattr(im, "n_frames", 1)
        if n > MAX_PAGES:
            raise IntakeError(f"This image has {n} pages. The limit is {MAX_PAGES}.")
        for i in range(n):
            im.seek(i)
            frames.append(ImageOps.exif_transpose(im.copy()))
        return frames
    except IntakeError:
        raise
    except Exception as e:  # corrupt or oversized image
        raise IntakeError("The image could not be opened.") from e


def _render_pdf_pages(data: bytes, page_numbers: list[int]) -> list:
    """Render the given 1-based PDF pages with poppler, one at a time."""
    from PIL import Image
    if not shutil.which("pdftoppm"):
        raise IntakeUnavailable("Scanned PDFs need poppler, which is not installed on this server.")
    out = []
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "in.pdf"
        src.write_bytes(data)
        for n in page_numbers:
            prefix = Path(d) / f"r{n}"
            r = subprocess.run(["pdftoppm", "-r", str(OCR_DPI), "-f", str(n), "-l", str(n), "-png", str(src), str(prefix)],
                               capture_output=True, timeout=120, check=False)
            files = sorted(Path(d).glob(f"r{n}*.png"))
            if r.returncode != 0 or not files:
                raise IntakeError(f"Page {n} could not be drawn for reading.")
            out.append((n, Image.open(files[0]).copy()))
    return out


# --------------------------------------------------------------------------- per-type extraction
def _pdf_pages(data: bytes, findings: list[dict]) -> list[dict]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise IntakeError("This PDF is password-protected. Remove the password and upload it again.")
        n = len(reader.pages)
    except IntakeError:
        raise
    except (PdfReadError, Exception) as e:  # noqa: BLE001 - any parser failure means an unusable file
        raise IntakeError("The PDF is damaged or not a real PDF.") from e
    if n == 0:
        raise IntakeError("The PDF has no pages.")
    if n > MAX_PAGES:
        raise IntakeError(f"This PDF has {n} pages. The limit is {MAX_PAGES}.")
    pages: list[dict] = []
    for i, pg in enumerate(reader.pages, 1):
        try:
            t = _tidy(pg.extract_text() or "")
        except Exception:  # noqa: BLE001
            t = ""
        pages.append({"page": i, "method": "text", "text": t, "confidence": None})
    # Pages with no text layer are scans: read them with OCR.
    need = [p["page"] for p in pages if len(p["text"]) < TEXT_PAGE_MIN]
    if need and ocr_available():
        for n_, im in _render_pdf_pages(data, need):
            res = _ocr_images([im])[0]
            res["page"] = n_
            pages[n_ - 1] = res
    return pages


def _docx_pages(data: bytes) -> list[dict]:
    import docx
    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as e:  # noqa: BLE001
        raise IntakeError("The Word file is damaged or not a real .docx.") from e
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return [{"page": 1, "method": "text", "text": _tidy("\n".join(parts)), "confidence": None}]


def _xlsx_pages(data: bytes, extra: list[dict]) -> list[dict]:
    """Each sheet is a page: its rows as "cell | cell | cell" lines, values as shown (formulas read as their last
    saved result). Empty rows and columns are dropped. openpyxl parses the XML through defusedxml when it is
    installed, as it is here, so entity tricks in a workbook are refused."""
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 - any failure to open is a damaged or fake file to the person
        raise IntakeError("The Excel file is damaged or not a real .xlsx.") from e
    pages, cells = [], 0
    try:
        for n, ws in enumerate(wb.worksheets, start=1):
            lines = []
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else (v.isoformat()[:10] if hasattr(v, "isoformat") else str(v).strip()) for v in row]
                cells += len(vals)
                if any(vals):
                    while vals and not vals[-1]:
                        vals.pop()
                    lines.append(" | ".join(vals))
                if cells > MAX_XLSX_CELLS:
                    extra.append(_finding("soft", "sheet-cut", f"The workbook has more than {MAX_XLSX_CELLS:,} cells; "
                                          f"reading stopped in sheet '{ws.title}'.", n))
                    break
            pages.append({"page": n, "method": "text", "text": _tidy(f"Sheet: {ws.title}\n" + "\n".join(lines)),
                          "confidence": None})
            if cells > MAX_XLSX_CELLS:
                break
    finally:
        wb.close()
    return pages or [{"page": 1, "method": "text", "text": "", "confidence": None}]


# --------------------------------------------------------------------------- quality
def _quality(kind: str, pages: list[dict], findings: list[dict]) -> dict:
    total = sum(len(p["text"]) for p in pages)
    if total < MIN_NOTE_CHARS:
        findings.append(_finding("hard", "no-readable-text",
                                 "No readable text was found. Upload a clearer copy or the typed note."))
    for p in pages:
        if total >= MIN_NOTE_CHARS and len(p["text"]) < TEXT_PAGE_MIN:
            findings.append(_finding("soft", "page-nearly-empty",
                                     f"Page {p['page']} has almost no readable text. It may be blank or an unreadable scan.", p["page"]))
        c = p.get("confidence")
        if p["method"] == "ocr" and c is not None:
            if c < OCR_RED_BELOW:
                findings.append(_finding("hard", "ocr-too-poor",
                                         f"Page {p['page']} was read with only {c:.0f}% confidence. Rescan it at a higher quality.", p["page"]))
            elif c < OCR_AMBER_BELOW:
                findings.append(_finding("soft", "ocr-low-confidence",
                                         f"Page {p['page']} was read with {c:.0f}% confidence. Check the text against the source.", p["page"]))
        if p["method"] == "text" and len(p["text"]) >= TEXT_PAGE_MIN:
            junk = sum(1 for ch in p["text"] if not (ch.isalnum() or ch.isspace() or ch in ".,;:()-/%+'\"#&")) / len(p["text"])
            if junk > 0.3:
                findings.append(_finding("soft", "garbled-text",
                                         f"Page {p['page']} has many unreadable symbols. The text layer may be damaged.", p["page"]))
    if any(p["method"] == "ocr" for p in pages):
        findings.append(_finding("info", "read-by-ocr", "Some pages were read from images. OCR can misread numbers and abbreviations."))
    if total > 60_000:
        findings.append(_finding("soft", "very-long", "This document is very long for one encounter. Check that it is a single visit."))
    status = "red" if any(f["severity"] == "hard" for f in findings) else "amber" if any(f["severity"] == "soft" for f in findings) else "green"
    return {"status": status, "findings": findings}


def _assemble(kind: str, pages: list[dict], extra: list[dict] | None = None) -> dict:
    findings = list(extra or [])
    quality = _quality(kind, pages, findings)
    text, offsets, pos = "", [], 0
    for p in pages:
        if text:
            text += "\n\n"
            pos = len(text)
        offsets.append({"page": p["page"], "start": pos, "end": pos + len(p["text"])})
        text += p["text"]
        pos = len(text)
    return {"kind": kind, "text": text, "pages": [{k: p[k] for k in ("page", "method", "confidence")} | {"chars": len(p["text"])} for p in pages],
            "page_offsets": offsets, "quality": quality, "ocr_available": ocr_available()}


def extract_document(data: bytes, filename: str = "") -> dict:
    """Bytes in, note text and a quality verdict out. Raises IntakeError for unusable files."""
    if not data:
        raise IntakeError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise IntakeError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    kind = sniff(data, filename)
    extra: list[dict] = []
    if kind == "csv":
        raise IntakeError("CSV files hold many encounters. Use the batch upload for those.")
    if kind == "pdf":
        pages = _pdf_pages(data, extra)
        if any(p["method"] == "text" and len(p["text"]) < TEXT_PAGE_MIN for p in pages) and not ocr_available():
            extra.append(_finding("soft", "ocr-unavailable", "Some pages are scans and this server has no OCR engine, so they were skipped."))
    elif kind == "docx":
        pages = _docx_pages(data)
    elif kind == "xlsx":
        pages = _xlsx_pages(data, extra)
    elif kind in ("png", "jpeg", "tiff"):
        if not ocr_available():
            raise IntakeUnavailable("Reading images needs an OCR engine, which is not installed on this server. Upload the typed note or a text PDF.")
        pages = _ocr_images(_open_image(data))
    else:
        text, fallback = _decode(data)
        pages = [{"page": 1, "method": "text", "text": _tidy(text), "confidence": None}]
        if fallback:
            extra.append(_finding("soft", "odd-encoding", "The file is not UTF-8. It was read as Latin-1, so accents may be wrong."))
    return _assemble(kind, pages, extra)


# --------------------------------------------------------------------------- CSV batches
_NOTE_COLS = ("note", "text", "clinical_note", "clinical note", "document", "body", "encounter_note", "narrative")
_ID_COLS = ("encounter_id", "encounter id", "id", "encounter", "visit_id", "mrn_token")
_SPEC_COLS = ("specialty", "department")


def parse_csv(data: bytes, note_column: str | None = None) -> dict:
    """One encounter per row. The note column is chosen by name, else the column with the longest text."""
    if not data:
        raise IntakeError("The file is empty.")
    if len(data) > MAX_BYTES:
        raise IntakeError(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    if sniff(data, "x.csv") not in ("csv", "txt"):
        raise IntakeError("This does not look like a CSV file.")
    raw, fallback = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    csv.field_size_limit(MAX_CELL_CHARS * 2)
    reader = csv.DictReader(io.StringIO(raw), dialect=dialect)
    cols = [c.strip() for c in (reader.fieldnames or []) if c is not None]
    if not cols:
        raise IntakeError("The CSV has no header row.")
    rows = []
    truncated = False
    for r in reader:
        if len(rows) >= MAX_CSV_ROWS:
            truncated = True
            break
        rows.append({(k or "").strip(): (v or "") for k, v in r.items() if k is not None})
    if not rows:
        raise IntakeError("The CSV has a header but no rows.")
    lower = {c.lower(): c for c in cols}
    note = note_column if note_column in cols else next((lower[c] for c in _NOTE_COLS if c in lower), None)
    if note is None:
        note = max(cols, key=lambda c: sum(len(r.get(c, "")) for r in rows))
    idc = next((lower[c] for c in _ID_COLS if c in lower), None)
    spc = next((lower[c] for c in _SPEC_COLS if c in lower), None)
    out, soft = [], 0
    for i, r in enumerate(rows, 1):
        text = _tidy(r.get(note, ""))[:MAX_CELL_CHARS]
        issues = []
        if len(text) < MIN_NOTE_CHARS:
            issues.append("Note is empty or too short to code.")
        out.append({"row": i, "encounter_id": (r.get(idc, "") if idc else "").strip() or f"row-{i}",
                    "specialty": (r.get(spc, "") if spc else "").strip() or None,
                    "text": text, "chars": len(text), "issues": issues,
                    "status": "red" if issues else "green"})
        soft += bool(issues)
    findings = []
    if fallback:
        findings.append(_finding("soft", "odd-encoding", "The file is not UTF-8. It was read as Latin-1, so accents may be wrong."))
    if truncated:
        findings.append(_finding("soft", "truncated", f"Only the first {MAX_CSV_ROWS} rows were read."))
    if soft:
        findings.append(_finding("soft", "short-notes", f"{soft} row{'' if soft == 1 else 's'} {'has' if soft == 1 else 'have'} no usable note and will be skipped."))
    if len({r["encounter_id"] for r in out}) != len(out):
        findings.append(_finding("soft", "duplicate-ids", "Some encounter ids appear more than once."))
    status = "amber" if findings else "green"
    return {"columns": cols, "note_column": note, "id_column": idc, "rows": out, "count": len(out),
            "usable": sum(1 for r in out if not r["issues"]), "truncated": truncated,
            "quality": {"status": status, "findings": findings}}
