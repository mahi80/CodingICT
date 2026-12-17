# Reference code sets

Filled by `python scripts/fetch_reference_data.py` (run on a machine with internet access).

| Folder | Source | Commit it? |
|---|---|---|
| `icd10cm/<year>/` | CMS/NCHS order file, public domain | Yes |
| `rxnorm/` | NLM RxNav drug names | No (git-ignored) |
| `snomed/` | Derived from your licensed SNOMED CT release | Never (git-ignored) |

The app reads these through `ml/codingict/refdata.py` (`GET /reference/status`, `GET /reference/icd10cm?q=`).
The coding model still uses the 56-code demo catalog; using the full set means retraining and re-validating it.
