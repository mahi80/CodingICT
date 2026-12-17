# Reference code sets

Filled by `python scripts/fetch_reference_data.py` and `python scripts/fetch_ncci.py`
(run on a machine with internet access).

| Folder | Source | Commit it? |
|---|---|---|
| `icd10cm/<year>/` | CMS/NCHS order file, public domain | Yes |
| `rxnorm/` | NLM RxNav drug names | No (git-ignored) |
| `snomed/` | Derived from your licensed SNOMED CT release | Never (git-ignored) |
| `ncci/<quarter>/` | CMS NCCI practitioner PTP and MUE tables (carry AMA CPT codes; `fetch_ncci.py` accepts the CMS CPT licence) | No (git-ignored) |
| `who_icd10/` | WHO ICD-10 code set supplied locally (your licensed/national release) | No (git-ignored) |
| `india/` | PM-JAY / CGHS package-rate schedules supplied locally (official NHA/CGHS files) | No (git-ignored) |

The app reads these through `ml/codingict/refdata.py` (`GET /reference/status`, `GET /reference/icd10cm?q=`)
and `ml/codingict/ncci.py`, which turns each fetched quarter into a versioned claim-edit pack
(`ncci-2026Q4`, version `2026Q4`) used by the `medicare` payer in `edits.py`.
The coding model ships with a 303-code outpatient catalog (`ml/codingict/codes.py`), a curated subset of
the FY2027 ICD-10-CM file. FY2026 and FY2027 are both loaded so `/codeset/check` and `graphstore/reference.py`
answer by date of service. Using the full code set means retraining and re-validating it.

India market data is read by `ml/codingict/policies/who_icd10.py` and `ml/codingict/policies/india.py`
(`CODINGICT_WHO_ICD10`, `CODINGICT_INDIA_RATES`). The bundled files under `ml/codingict/policies/data/` are a
small WHO starter subset and clearly labelled illustrative DEMO PM-JAY/CGHS rows, not official schedules.
