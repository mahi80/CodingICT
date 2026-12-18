# Specialty coding coverage

What CodingICT can code today, by specialty, care setting, code set and date, and the design for HCC and quality
measures. Every figure below was read from the code on 18 Dec 2026. Coverage means "the model has labels and the rules
know the code", not "validated on real charts": nothing here is validated on real charts yet (see
[CLINICAL_VALIDATION_PROGRAM.md](CLINICAL_VALIDATION_PROGRAM.md)).

## Part A. Coverage map

### Care settings

| Setting | Status | Notes |
|---|---|---|
| Outpatient professional, office/clinic visit | **Covered (L3)** | The only setting the model is trained for |
| Urgent care | Covered as a specialty within outpatient | Synthetic notes only |
| Telehealth | Not modelled | Needs place-of-service and modifier 95/93 rules |
| Emergency department (professional, 99281–99285) | Not covered | E/M codes absent |
| Outpatient hospital / ambulatory surgery (facility, 837I) | Not covered | No 837I, no facility coding |
| Inpatient (ICD-10-PCS, MS-DRG, POA) | Not covered | No PCS, no grouper |
| Home health, SNF, hospice | Not covered | |
| India: cashless and reimbursement hospital claims | Covered for the TPA workflow (L3) | Diagnosis validation uses a WHO ICD-10 starter subset; package rates are demo rows |

### Code sets

| Code set | Status | Where | Date handling |
|---|---|---|---|
| ICD-10-CM | 303-code catalogue for the model (`codes.py`, 18 categories); full FY2026 and FY2027 tabular files for validity | `codes.py`, `codeset.py`, `data/reference/icd10cm/2026`, `2027` | By date of service: FY editions (1 Oct–30 Sep). A date outside the loaded editions answers "unknown", never a guess. The 1 April update is not modelled |
| E/M (CPT) | 8 office codes: 99202–99205, 99212–99215, levelled by MDM | `codes.py` `EM_LEVELS`, `mdm.py` | 2021+ office E/M rules; 99211 and time-based levelling are not modelled |
| CPT (other) | Only with the customer's own AMA-licensed file | `cptdata.py` (reads `data/reference/cpt/cpt.tsv`, git-ignored) | None |
| HCPCS Level II | Not loaded | `market.py` lists it as partial | n/a |
| Modifiers | Not modelled except where NCCI edits read them | `ncci.py` | n/a |
| ICD-10-PCS | Not covered | n/a | n/a |
| NCCI PTP and MUE | Edit engine; tables fetched by `scripts/fetch_ncci.py`, not committed | `ncci.py`, `edits.py` | By quarter |
| WHO ICD-10 (India) | Starter subset bundled; full national copy from the customer | `policies/who_icd10.py` | Not dated |
| SNOMED CT, RxNorm | Not used (licensed) | n/a | n/a |

### Specialties

The model's labels come from synthetic notes in seven specialties (`synth.py` `SPECIALTIES`): primary care,
cardiology, endocrinology, behavioural health, pulmonology, orthopaedics and urgent care. The 303 ICD-10-CM codes fall into these categories:

| Category | Codes | Category | Codes |
|---|---|---|---|
| Musculoskeletal | 39 | Renal | 13 |
| Endocrine | 35 | Status (incl. BMI Z68) | 13 |
| Respiratory | 30 | Infectious | 10 |
| Circulatory | 29 | ENT | 8 |
| Symptoms | 28 | Reproductive | 8 |
| Digestive | 22 | Eye, Genitourinary, Haematology | 4 each |
| Behavioural | 20 | Encounter (Z00, Z23) | 3 |
| Dermatology | 18 | | |
| Neurology | 15 | | |

Not covered at all: oncology, obstetrics, paediatrics-specific coding, surgery (global periods, procedure coding),
radiology, pathology/lab, anaesthesia, emergency medicine, injury and external-cause coding (S/T/V–Y codes).

### Per-capability record

| | |
|---|---|
| Existing code | `pipeline.py` (transformer + TF-IDF + rules + router), `rules.py` (guideline rules), `mdm.py` (E/M), `codeset.py` (editions), `edits.py` and `ncci.py` (claim edits), `intelligence/verifier.py` (V1 code set by date) |
| Integration path | A flow's coding node calls `CodingPipeline`; the router decides auto or review; `code_validity` checks each code against the edition for the date of service in the second look |
| Maturity | L3 for the covered slice; L0 for everything listed as not covered |
| Missing | Specialty packs beyond seven; ED, facility, inpatient; CPT/HCPCS procedure coding with the customer's licence; modifiers; time-based E/M; ICD-10-CM April updates; dated WHO ICD-10 |
| Dependencies | Real de-identified charts per specialty (M11); customer CPT licence; ICD-10-PCS and grouper for inpatient |
| Acceptance criteria | Per specialty: adjudicated test set of at least 300 encounters; claim-level exact match and per-code precision/recall published with 95% intervals; automation rate at a stated selective-risk ceiling; no specialty marketed as covered before this |
| Tests | `test_pipeline.py`, `test_rules.py`, `test_codeset.py`, `test_claim_edits.py`, `test_ncci.py`, `test_mdm_synth.py`, `test_llm_verifier.py` |
| Production blockers | No real-chart validation; narrow label set; no procedure coding without a CPT licence |
| Milestone | M18 (coverage expansion), gated on M11 |

Expansion order once M11 exists: first the specialties a design partner brings with volume, then ED professional,
then outpatient facility (837I). Inpatient is a separate product decision.

## Part B. HCC and quality measures

### HCC (risk adjustment)

| | |
|---|---|
| Existing code | None for HCC. Reusable: ICD-10-CM codes with evidence spans, `evidence_check`, `documentation_gap_detector` (specificity queries), retrieval cubes |
| Design | An `hcc` tool in the intelligence registry maps final ICD-10-CM codes to CMS-HCC categories (V28) for the payment year, applies hierarchies, and reports for each HCC: the supporting evidence span, whether it is documented as assessed at this visit (MEAT: monitored, evaluated, assessed, treated), and a specificity gap where a more specific code would map to a different HCC. Output is a **suggestion with evidence** for a coder; it never adds a code by itself. Suspected conditions with no documentation at the visit are listed as "consider at next visit", never coded |
| Data | CMS publishes the ICD-10-CM to HCC mappings and coefficients for each payment year; they are public. Loaded per year like the ICD-10-CM editions; dated by payment year and model version |
| Maturity | L1 (this design) |
| Missing | Mapping loader, hierarchy logic, MEAT checks, RAF calculation, prospective vs retrospective workflow, RADV-style audit trail |
| Dependencies | M11 gold sets annotated for HCC and MEAT; payment-year mapping files |
| Acceptance criteria | On an adjudicated set: HCC precision ≥ the partner's current process and recall measured; every suggested HCC has a cited span; zero HCCs from negated, historical or family-history text (V-rule tests) |
| Tests | None yet |
| Production blockers | Overcoding risk: an HCC suggestion that a coder accepts without MEAT support is a compliance exposure. Needs M12 sampling of accepted HCCs |
| Milestone | M17 |

### Quality measures

| | |
|---|---|
| Existing code | None. Reusable: case registry, encounter codes, extraction of vitals (BMI is read today) |
| Design | A measure engine that reads **public CMS eCQM / MIPS** measure specifications (value sets from VSAC need a free UMLS licence per customer) and reports gaps per patient: numerator met, excluded, or open, with the evidence. HEDIS is licensed by NCQA and is out of scope unless a customer brings the licence |
| Maturity | L1 |
| Missing | Measure loader, value sets, patient-level longitudinal record (today the unit is an encounter), reporting periods |
| Dependencies | Longitudinal patient data from the EHR (M13); UMLS licence per customer |
| Acceptance criteria | For each supported measure, results match the reference test deck published with the measure; per-patient evidence |
| Tests | None yet |
| Production blockers | No longitudinal data; licensing |
| Milestone | M17 |
