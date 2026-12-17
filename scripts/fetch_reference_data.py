#!/usr/bin/env python3
"""Fetch reference code sets onto THIS machine and save them where the app reads them.

Run it from the repo root on a computer with normal internet access (the build sandbox blocks
these hosts). Python 3.9+, standard library only.

  python scripts/fetch_reference_data.py icd10cm --year 2027
  python scripts/fetch_reference_data.py icd10cm --url <zip url from the CMS page>
  python scripts/fetch_reference_data.py rxnorm
  python scripts/fetch_reference_data.py snomed --rf2 ~/Downloads/SnomedCT_InternationalRF2_...

What is safe to commit to the PUBLIC repo:
  icd10cm   yes. CMS/NCHS publish it in the public domain.
  rxnorm    keep local. RxNorm is free but comes under NLM's terms; this script git-ignores it.
  snomed    NEVER. SNOMED CT is licensed. The output is git-ignored; share it only under your licence.
CPT (AMA) is a paid licence and is not fetched at all.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data" / "reference"
CMS_PAGE = "https://www.cms.gov/medicare/coding-billing/icd-10-codes"
UA = {"User-Agent": "codingict-reference-fetch/1.0"}


def get(url: str, timeout: int = 120) -> bytes:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
            return r.read()
    except (urllib.error.URLError, TimeoutError) as e:
        sys.exit(f"Could not download {url}\n  {e}\nOpen the source page in a browser, download the file, and use the local-file option instead.")


def cmd_icd10cm(a: argparse.Namespace) -> None:
    year = str(a.year)
    if a.file:
        blob = Path(a.file).read_bytes()
    else:
        url = a.url or f"https://www.cms.gov/files/zip/{year}-code-descriptions-tabular-order.zip"
        print(f"Downloading {url}")
        blob = get(url)
    out = ROOT / "icd10cm" / year
    out.mkdir(parents=True, exist_ok=True)
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        sys.exit(f"That is not a zip file. CMS changes its file names each year: find the current 'Code Descriptions in Tabular Order' zip at {CMS_PAGE} and pass it with --url or --file.")
    n = 0
    for name in z.namelist():
        low = name.lower()
        if low.endswith(".txt") and "order" in low and "addenda" not in low:
            (out / Path(name).name).write_bytes(z.read(name))
            n += 1
            print(f"  saved {out / Path(name).name}")
    if not n:
        sys.exit("No order file found in the zip. Expected a file like icd10cm_order_<year>.txt.")
    print(f"Done. ICD-10-CM {year} is in {out} and may be committed (public domain).")


def cmd_tabular(a: argparse.Namespace) -> None:
    """The ICD-10-CM tabular XML (Excludes1, Code first and Use additional code notes). Public domain."""
    year = str(a.year)
    if a.file:
        blob = Path(a.file).read_bytes()
    else:
        if not a.url:
            sys.exit(f"CMS changes its file names each year. Open {CMS_PAGE}, find 'Code Tables, Tabular and Index', and pass the zip with --url or --file.")
        print(f"Downloading {a.url}")
        blob = get(a.url)
    out = ROOT / "icd10cm" / year
    out.mkdir(parents=True, exist_ok=True)
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        sys.exit("That is not a zip file.")
    names = [n for n in z.namelist() if "tabular" in n.lower() and n.lower().endswith(".xml") and "addenda" not in n.lower()]
    if not names:
        sys.exit("No tabular XML found in the zip. Expected icd10cm_tabular_<year>.xml.")
    (out / Path(names[0]).name).write_bytes(z.read(names[0]))
    print(f"Saved {out / Path(names[0]).name}. The graph loads its Excludes1 notes from it on the next start.")


def cmd_rxnorm(a: argparse.Namespace) -> None:
    """Ingredient and clinical-drug names from NLM's RxNav (no key needed)."""
    out = ROOT / "rxnorm"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for tty in ("IN", "SCD", "SBD"):
        print(f"Fetching RxNorm {tty} concepts")
        data = json.loads(get(f"https://rxnav.nlm.nih.gov/REST/allconcepts.json?tty={tty}", 300))
        for c in data.get("minConceptGroup", {}).get("minConcept", []):
            rows.append((c["rxcui"], c["tty"], c["name"]))
    with open(out / "rxnorm_names.tsv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["rxcui", "tty", "name"])
        w.writerows(rows)
    print(f"Saved {len(rows)} names to {out / 'rxnorm_names.tsv'} (git-ignored; keep local).")


def cmd_snomed(a: argparse.Namespace) -> None:
    """Build a compact SNOMED -> ICD-10 map from the RF2 files you downloaded under your licence."""
    base = Path(a.rf2).expanduser()
    maps = sorted(base.rglob("*ExtendedMapSnapshot*.txt")) or sorted(base.rglob("*ICD10*Snapshot*.txt"))
    descs = sorted(base.rglob("sct2_Description_Snapshot-en*.txt"))
    if not maps or not descs:
        sys.exit("Expected the RF2 Snapshot folder with an ExtendedMap (or ICD10) refset file and sct2_Description_Snapshot-en*.txt.")
    term: dict[str, str] = {}
    with open(descs[0], encoding="utf-8") as f:
        next(f)
        for line in f:
            c = line.rstrip("\n").split("\t")
            if len(c) > 7 and c[2] == "1" and c[6] == "900000000000013009":  # active synonym
                term.setdefault(c[4], c[7])
    out = ROOT / "snomed"
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(maps[0], encoding="utf-8") as f, open(out / "snomed_to_icd10.tsv", "w", encoding="utf-8") as o:
        next(f)
        o.write("snomed_id\tterm\ticd10\n")
        for line in f:
            c = line.rstrip("\n").split("\t")
            if len(c) > 10 and c[2] == "1" and c[10]:
                o.write(f"{c[5]}\t{term.get(c[5], '')}\t{c[10]}\n")
                n += 1
    print(f"Saved {n} mappings to {out / 'snomed_to_icd10.tsv'} (git-ignored; SNOMED CT is licensed, do not commit).")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    i = s.add_parser("icd10cm")
    i.add_argument("--year", type=int, default=2027)
    i.add_argument("--url")
    i.add_argument("--file", help="a zip you already downloaded")
    i.set_defaults(fn=cmd_icd10cm)
    t = s.add_parser("tabular")
    t.add_argument("--year", default="2027")
    t.add_argument("--url")
    t.add_argument("--file")
    t.set_defaults(fn=cmd_tabular)
    s.add_parser("rxnorm").set_defaults(fn=cmd_rxnorm)
    n = s.add_parser("snomed")
    n.add_argument("--rf2", required=True, help="folder you unzipped from your licensed SNOMED CT release")
    n.set_defaults(fn=cmd_snomed)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
