"""Load an official PM-JAY (NHA health benefit packages) or CGHS rate schedule into the India rule pack.

    python scripts/import_india_rates.py --program pmjay  HBP_2_2_packages.xlsx
    python scripts/import_india_rates.py --program cghs   cghs_rates_delhi.pdf --rate-column 2
    python scripts/import_india_rates.py --program cghs   rates.csv --sheet "Delhi" --dry-run

Reads .xlsx, .csv or .pdf (text PDFs; a scanned PDF must be read by OCR first). Writes
data/reference/india/<program>_packages.csv, the file ml/codingict/policies/india.py loads, with the columns
package_code, package_name, rate_inr, category, source, source_row. That folder is git-ignored: official
schedules are used locally, not committed.

Spreadsheets: the header row is found by its words (code / package / procedure, and rate / amount / tariff), in
the first 30 rows of the chosen sheet. PDFs: each line that starts with a code and ends with numbers is a row; the
rate is the last number on the line, or the one --rate-column names counting from the right (CGHS lists show
non-NABH and NABH rates side by side: pick the one the hospital is paid at). Lines that do not fit are written to
<program>_packages.review.csv for a person to check, and nothing is guessed. The importer never decides which
city, tier or accreditation rate applies; choose the file and column that match the hospital.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "reference" / "india"
CODE_WORDS = ("package code", "procedure code", "hbp code", "code", "s.no", "sr. no", "sl no")
NAME_WORDS = ("package name", "procedure name", "name of", "procedure", "package", "description", "investigation", "treatment")
RATE_WORDS = ("rate", "amount", "tariff", "price", "cost", "rs", "inr", "₹")
CAT_WORDS = ("specialty", "speciality", "category", "group", "department")
_NUM = re.compile(r"^-?\d[\d,]*(?:\.\d+)?$")
_CODE = re.compile(r"^([A-Z]{1,4}[0-9]{2,4}[A-Z]?(?:\.[0-9A-Z]+)*|[0-9]{1,5}(?:\.[0-9]+)?)\b")


def _money(v) -> float | None:
    if v is None:
        return None
    s = str(v).replace("₹", "").replace("Rs.", "").replace("Rs", "").replace("/-", "").strip()
    return float(s.replace(",", "")) if _NUM.match(s) else None


def _find(header: list[str], words: tuple[str, ...], skip: set[int]) -> int | None:
    low = [h.lower().strip() for h in header]
    for w in words:
        for i, h in enumerate(low):
            if i not in skip and w in h:
                return i
    return None


def _from_rows(rows: list[list], source: str) -> tuple[list[dict], list[dict]]:
    """Spreadsheet or CSV rows: find the header, then read each row under it."""
    for hi, row in enumerate(rows[:30]):
        header = ["" if c is None else str(c) for c in row]
        rate = _find(header, RATE_WORDS, set())
        code = _find(header, CODE_WORDS, {rate} if rate is not None else set())
        name = _find(header, NAME_WORDS, {i for i in (rate, code) if i is not None})
        if rate is not None and code is not None and name is not None:
            cat = _find(header, CAT_WORDS, {rate, code, name})
            break
    else:
        raise SystemExit("No header row with a code, a name and a rate column was found in the first 30 rows. "
                         "Check the sheet (--sheet) or export the table to CSV with those headings.")
    good, review = [], []
    for n, row in enumerate(rows[hi + 1:], start=hi + 2):
        cells = ["" if c is None else str(c).strip() for c in row]
        if not any(cells):
            continue
        get = lambda i: cells[i] if i is not None and i < len(cells) else ""   # noqa: E731
        r = _money(get(rate))
        if not get(code) or not get(name) or r is None or r < 0:
            review.append({"source_row": n, "line": " | ".join(cells), "why": "no code, name or numeric rate"})
            continue
        good.append({"package_code": get(code), "package_name": get(name), "rate_inr": r,
                     "category": get(cat), "source": source, "source_row": n})
    return good, review


def _from_pdf(path: Path, rate_col: int, source: str) -> tuple[list[dict], list[dict]]:
    sys.path.insert(0, str(ROOT / "ml"))
    from codingict.intake import extract_document   # the app's own PDF text reader
    text = extract_document(path.read_bytes(), path.name)["text"]
    good, review = [], []
    for n, line in enumerate(text.splitlines(), start=1):
        line = " ".join(line.split())
        m = _CODE.match(line)
        tokens = line.split(" ")
        nums = []
        while tokens and _money(tokens[-1]) is not None:
            nums.insert(0, _money(tokens.pop()))
        if not m or not nums:
            if m or nums:
                review.append({"source_row": n, "line": line, "why": "a code or numbers, but not both"})
            continue
        if len(nums) < rate_col:
            review.append({"source_row": n, "line": line, "why": f"fewer than {rate_col} numbers at the end"})
            continue
        name = " ".join(tokens)[len(m.group(1)):].strip(" .-:|")
        if not name:
            review.append({"source_row": n, "line": line, "why": "no name between the code and the rates"})
            continue
        good.append({"package_code": m.group(1), "package_name": name, "rate_inr": nums[-rate_col],
                     "category": "", "source": source, "source_row": n})
    return good, review


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file", type=Path)
    ap.add_argument("--program", required=True, choices=["pmjay", "cghs"])
    ap.add_argument("--sheet", help="sheet name in an .xlsx (default: the first)")
    ap.add_argument("--rate-column", type=int, default=1, help="PDF: which number from the right is the rate (1 = last)")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    src, suffix = a.file.name, a.file.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(a.file, read_only=True, data_only=True)
        ws = wb[a.sheet] if a.sheet else wb.worksheets[0]
        good, review = _from_rows([list(r) for r in ws.iter_rows(values_only=True)], f"{src}:{ws.title}")
    elif suffix in (".csv", ".tsv"):
        with a.file.open(newline="", encoding="utf-8-sig") as f:
            good, review = _from_rows(list(csv.reader(f, delimiter="\t" if suffix == ".tsv" else ",")), src)
    elif suffix == ".pdf":
        good, review = _from_pdf(a.file, a.rate_column, src)
    else:
        raise SystemExit("Give an .xlsx, .csv, .tsv or .pdf file. An old .xls: save it as .xlsx first.")
    seen, dups = {}, 0
    for g in good:
        if g["package_code"] in seen:
            dups += 1
            review.append({"source_row": g["source_row"], "line": f"{g['package_code']} {g['package_name']} {g['rate_inr']}",
                           "why": f"code also on row {seen[g['package_code']]['source_row']}; the first was kept"})
        else:
            seen[g["package_code"]] = g
    rows = list(seen.values())
    print(f"{a.program}: {len(rows)} packages read, {dups} duplicate codes, {len(review)} lines for a person to check")
    if not rows:
        raise SystemExit("Nothing usable was read; nothing written.")
    if a.dry_run:
        for r in rows[:5]:
            print(f"  {r['package_code']:>10}  {r['rate_inr']:>12,.2f}  {r['package_name'][:70]}")
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    out = a.out / f"{a.program}_packages.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["package_code", "package_name", "rate_inr", "category", "source", "source_row"])
        w.writeheader(); w.writerows(rows)
    rev = a.out / f"{a.program}_packages.review.csv"
    with rev.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["source_row", "line", "why"])
        w.writeheader(); w.writerows(review)
    print(f"wrote {out} and {rev}. Restart the API, then check GET /reference/status.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
