# Bundled starter tables

These files make the India rule pack testable offline. They are **not official data**:

- `who_icd10_starter.csv` is a small subset of common WHO ICD-10 codes, not the complete WHO ICD-10 release.
- `india_pmjay_packages.csv` and `india_cghs_packages.csv` use `DEMO` package codes and illustrative rates only.

Replace them locally with the official files from your health authority (NHA PM-JAY HBP, CGHS, WHO ICD-10):

- WHO ICD-10: put `who_icd10.csv` / `.tsv` / `.json` in `data/reference/who_icd10/` or set `CODINGICT_WHO_ICD10`.
- Package rates: put `pmjay_packages.csv` or `cghs_packages.csv` in `data/reference/india/` or set
  `CODINGICT_INDIA_RATES`. Columns: `package_code, package_name, category, rate_inr, version, source, official`
  (`official=true` marks a verified schedule).

Both `data/reference/who_icd10/` and `data/reference/india/` are git-ignored so third-party or licensed files
stay out of commits.
