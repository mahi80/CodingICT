"""Turn CMS Medicare Coverage Database (MCD) billing-and-coding article tables into the simple form coverage.py reads.

The MCD downloads carry AMA CPT codes, so they are used under CMS's licence terms and never committed (the output
folder, data/reference/coverage/, is git-ignored). Download the article tables yourself from the MCD downloads page,
unzip them, and run:

    python scripts/import_mcd_articles.py <folder with the article CSVs> <release name> [--contractor "Novitas JL"]

It looks for three tables by file name: the articles (titles and dates), the article-to-HCPCS/CPT table and the
article-to-covered-ICD-10 table. Columns are found by name (article id, version, code, group, dates) and the script
prints which column it used for what: check that against CMS's data dictionary before trusting the result.

How groups are paired: when an article's procedure groups and covered-diagnosis groups have the same numbers, group
N of procedures is paired with group N of diagnoses; otherwise every covered diagnosis of the article counts for
every procedure of it. Policies that need two diagnoses together, or limit frequency, are not represented.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path


def _find(folder: Path, *words: str) -> Path | None:
    for p in sorted(folder.glob("*.csv")):
        name = p.name.lower()
        if all(w in name for w in words):
            return p
    return None


def _col(header: list[str], *options: str, required: bool = True) -> str | None:
    low = {h.lower().strip(): h for h in header}
    for o in options:
        for k, h in low.items():
            if k == o or k.endswith(o):
                return h
    if required:
        sys.exit(f"no column like {options} in {header}")
    return None


def _rows(path: Path) -> tuple[list[str], list[dict]]:
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
        r = csv.DictReader(fh)
        return list(r.fieldnames or []), list(r)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("release")
    ap.add_argument("--contractor", default=None)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "data" / "reference" / "coverage")
    a = ap.parse_args(argv)
    arts, hcpc, icd = _find(a.folder, "article"), _find(a.folder, "hcpc"), _find(a.folder, "icd10", "covered")
    if not (hcpc and icd):
        sys.exit("need the article-to-HCPCS table and the article-to-covered-ICD-10 table (*hcpc*.csv, *icd10*covered*.csv)")
    titles, dates = {}, {}
    if arts and arts not in (hcpc, icd):
        h, rows = _rows(arts)
        aid, title = _col(h, "article_id"), _col(h, "title", required=False)
        start, end = _col(h, "article_eff_date", "eff_date", required=False), _col(h, "date_retired", "end_date", required=False)
        print(f"articles: {arts.name}: id={aid} title={title} from={start} to={end}")
        for r in rows:
            titles[r[aid]] = (r.get(title) or "").strip() if title else ""
            dates[r[aid]] = ((r.get(start) or "")[:10] if start else "", (r.get(end) or "")[:10] if end else "")
    h, rows = _rows(hcpc)
    aid, code, grp = _col(h, "article_id"), _col(h, "hcpc_code_id", "hcpc_code"), _col(h, "hcpc_code_group", "group", required=False)
    print(f"procedures: {hcpc.name}: id={aid} code={code} group={grp}")
    procs = defaultdict(lambda: defaultdict(set))
    for r in rows:
        procs[r[aid]][(r.get(grp) or "1").strip() if grp else "1"].add(r[code].strip().upper())
    h, rows = _rows(icd)
    aid2, dx, grp2 = _col(h, "article_id"), _col(h, "icd10_code_id", "icd10_code"), _col(h, "icd10_covered_group", "group", required=False)
    print(f"diagnoses: {icd.name}: id={aid2} code={dx} group={grp2}")
    dxs = defaultdict(lambda: defaultdict(set))
    for r in rows:
        dxs[r[aid2]][(r.get(grp2) or "1").strip() if grp2 else "1"].add(r[dx].strip().upper())
    out_dir = a.out / a.release
    out_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(out_dir / "policies.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["policy_id", "title", "group", "procedure", "icd10", "effective_from", "effective_to"])
        for art, groups in procs.items():
            covered = dxs.get(art) or {}
            paired = set(groups) == set(covered)
            start, end = dates.get(art, ("", ""))
            for g, codes in groups.items():
                allowed = covered.get(g, set()) if paired else set().union(*covered.values()) if covered else set()
                for p in sorted(codes):
                    for d in sorted(allowed):
                        w.writerow([f"A{art}", titles.get(art, ""), g, p, d, start, end])
                        n += 1
    (out_dir / "manifest.json").write_text(json.dumps({"source": "CMS Medicare Coverage Database, billing and coding articles",
                                                       "contractor": a.contractor, "imported_from": [p.name for p in (arts, hcpc, icd) if p]},
                                                      indent=2))
    print(f"wrote {n} rows to {out_dir / 'policies.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
