#!/usr/bin/env python3
"""Fetch the CMS NCCI procedure-to-procedure (PTP) and MUE tables onto THIS machine.

Saves them under data/reference/ncci/<quarter>/ where ml/codingict/ncci.py reads them.
Python 3.9+, standard library only.

  python scripts/fetch_ncci.py                  # the quarter in force today
  python scripts/fetch_ncci.py --quarter 2026Q4
  python scripts/fetch_ncci.py --quarter 2027Q1 # next quarter, once CMS posts it

The practitioner PTP files sit behind CMS's AMA CPT licence page; this script follows it
the way a browser does (?agree=yes). MUE tables are a direct download from the MUE page or
its archive. Both contain AMA CPT codes, so data/reference/ncci/ is git-ignored: keep what
you fetch local and do not commit it to the public repo.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("CODINGICT_REFDATA", Path(__file__).resolve().parents[1] / "data" / "reference")) / "ncci"
BASE = "https://www.cms.gov"
NCCI = BASE + "/medicare/coding-billing/national-correct-coding-initiative-ncci-edits"
PTP_PAGE = NCCI + "/medicare-ncci-procedure-procedure-ptp-edits"
MUE_PAGES = [NCCI + "/medicare-ncci-medically-unlikely-edits-mues",
             NCCI + "/medicare-ncci-medically-unlikely-edit-mue-archive"]
UA = {"User-Agent": "codingict-ncci-fetch/1.0"}


def current_quarter(today: dt.date | None = None) -> str:
    today = today or dt.date.today()
    return f"{today.year}Q{(today.month - 1) // 3 + 1}"


def quarter_bounds(quarter: str) -> tuple[str, str]:
    m = re.fullmatch(r"(\d{4})Q([1-4])", quarter.upper())
    if not m:
        sys.exit(f"Quarter must look like 2026Q4, got {quarter!r}")
    y, q = int(m.group(1)), int(m.group(2))
    start = dt.date(y, 3 * (q - 1) + 1, 1)
    next_start = dt.date(y + 1, 1, 1) if q == 4 else dt.date(y, 3 * q + 1, 1)
    end = next_start - dt.timedelta(days=1)
    return start.isoformat(), end.isoformat()


def get(url: str, timeout: int = 180) -> bytes:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            return r.read()
    except (urllib.error.URLError, TimeoutError) as e:
        sys.exit(f"Could not download {url}\n  {e}\nOpen {url} in a browser and retry when the site is reachable.")


def page_links(url: str) -> list[str]:
    html = get(url).decode("utf-8", errors="replace")
    return sorted({h.replace("&amp;", "&") for h in re.findall(r'href="([^"]+)"', html)})


def matches_quarter(name: str, quarter: str) -> bool:
    m = re.fullmatch(r"(\d{4})Q([1-4])", quarter.upper())
    y, q = m.group(1), m.group(2)
    norm = re.sub(r"[^a-z0-9]", "", name.lower())
    return f"{y}q{q}" in norm or f"q{q}{y}" in norm


def ptp_urls(quarter: str) -> list[str]:
    """The four practitioner PTP zip parts for a quarter (hospital edits are not fetched)."""
    out = []
    for link in page_links(PTP_PAGE):
        low = link.lower()
        if "practitioner-ptp-edits" not in low or "quarterly" in low or "addition" in low:
            continue
        m = re.search(r"file=(/files/zip/[^&]+)", link)
        target = m.group(1) if m else (link if link.lower().startswith("/files/zip/") else None)
        if target and target.lower().endswith(".zip") and matches_quarter(target, quarter):
            out.append(f"{BASE}{target}?agree=yes")
    parts = sorted(set(out))
    if not parts:
        sys.exit(f"No practitioner PTP files for {quarter} found at {PTP_PAGE}.")
    return parts


def mue_url(quarter: str) -> str:
    for page in MUE_PAGES:
        for link in page_links(page):
            low = link.lower()
            if "practitioner-services-mue-table" in low and "quarterly" not in low and "addition" not in low:
                target = link if link.startswith("/") else "/" + link.split("cms.gov/", 1)[-1]
                if target.lower().endswith(".zip") and matches_quarter(target, quarter):
                    return BASE + target
    sys.exit(f"No practitioner-services MUE table for {quarter} found on the MUE page or archive.")


def save_zip_members(blob: bytes, out_dir: Path, suffix: str, source: str, manifest: dict) -> None:
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        sys.exit(f"{source} did not return a zip file.")
    for info in z.infolist():
        if info.is_dir() or not info.filename.lower().endswith(suffix):
            continue
        data = z.read(info)
        name = Path(info.filename).name
        (out_dir / name).write_bytes(data)
        manifest["files"].append({"path": str((out_dir / name).relative_to(out_dir.parents[1]).as_posix()),
                                  "source": source, "bytes": len(data),
                                  "sha256": hashlib.sha256(data).hexdigest()})
        print(f"  saved {out_dir / name} ({len(data):,} bytes)")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--quarter", default=None, help="e.g. 2026Q4 (default: the quarter in force today)")
    p.add_argument("--ptp-only", action="store_true")
    p.add_argument("--mue-only", action="store_true")
    a = p.parse_args()
    quarter = (a.quarter or current_quarter()).upper()
    start, end = quarter_bounds(quarter)
    out = ROOT / quarter
    manifest = {"quarter": quarter, "effective_from": start, "effective_to": end,
                "source_pages": [PTP_PAGE, *MUE_PAGES], "files": []}
    print(f"NCCI {quarter} (date of service {start} .. {end}) -> {out}")
    if not a.mue_only:
        ptp_dir = out / "ptp"
        ptp_dir.mkdir(parents=True, exist_ok=True)
        for url in ptp_urls(quarter):
            print(f"Downloading {url}")
            save_zip_members(get(url), ptp_dir, ".txt", url.split("?")[0], manifest)
    if not a.ptp_only:
        mue_dir = out / "mue"
        mue_dir.mkdir(parents=True, exist_ok=True)
        url = mue_url(quarter)
        print(f"Downloading {url}")
        save_zip_members(get(url), mue_dir, ".csv", url, manifest)
    manifest["fetched_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Done. Kept local in {out} (git-ignored: the tables carry AMA CPT codes; do not commit).")


if __name__ == "__main__":
    main()
