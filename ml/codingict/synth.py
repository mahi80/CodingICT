"""Synthetic outpatient encounter generator.

Real clinical notes need credentialed access (e.g. MIMIC-IV), so this module
produces realistic, *fully synthetic* office-visit notes with known ground truth.
The notes deliberately include the things that make real coding hard:

* abbreviations and surface-form variation (HTN, DM2, CKD 3b, OA R knee ...)
* negated findings ("denies chest pain"), family history and resolved history
* uncertain diagnoses ("rule out CAD"), which are NOT coded in the outpatient setting
* conditions listed in past history but not addressed today
* missing laterality, BMI without an obesity diagnosis, type 1 diabetics on insulin
* status cues that drive E/M leveling, including traps such as "not worsening"
* a small rate (1%) of label noise to mimic coder disagreement

Each encounter carries three kinds of ground truth:
  concepts  - clinical facts documented as active today (what the neural model learns)
  codes     - the final ICD-10-CM claim codes after the coding guidelines are applied
  em        - the office E/M level from medical decision making (None for preventive visits)
"""

from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .mdm import Problem, mdm_level, em_code
from .rules import apply_guidelines

# --------------------------------------------------------------------------- concepts

CHRONIC = "chronic"
ACUTE = "acute"


@dataclass(frozen=True)
class Concept:
    code: str
    kind: str
    mentions: tuple[str, ...]
    drugs: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()


CONCEPTS: dict[str, Concept] = {
    c.code: c
    for c in [
        Concept("E11.9", CHRONIC, ("type 2 diabetes mellitus", "T2DM", "DM2", "type II diabetes", "diabetes mellitus type 2"), ("metformin", "glipizide", "empagliflozin"), ("A1c",)),
        Concept("E11.65", CHRONIC, ("type 2 diabetes with hyperglycemia", "T2DM with hyperglycemia", "DM2, poorly controlled with hyperglycemia", "type 2 diabetes mellitus with hyperglycemia"), ("metformin", "glipizide", "semaglutide"), ("A1c",)),
        Concept("E10.9", CHRONIC, ("type 1 diabetes mellitus", "T1DM", "DM1", "type I diabetes"), ("insulin lispro", "insulin glargine"), ("A1c",)),
        Concept("R73.03", CHRONIC, ("prediabetes", "pre-diabetes"), ("metformin",), ("A1c",)),
        Concept("E78.5", CHRONIC, ("hyperlipidemia", "HLD", "dyslipidemia"), ("atorvastatin", "rosuvastatin"), ("lipid panel",)),
        Concept("E66.9", CHRONIC, ("obesity", "obesity, unspecified"), ("phentermine",), ()),
        Concept("E03.9", CHRONIC, ("hypothyroidism", "hypothyroid", "underactive thyroid"), ("levothyroxine",), ("TSH",)),
        Concept("I10", CHRONIC, ("hypertension", "HTN", "essential hypertension", "high blood pressure"), ("lisinopril", "amlodipine", "losartan"), ("BMP",)),
        Concept("I50.9", CHRONIC, ("heart failure", "CHF", "congestive heart failure"), ("furosemide", "carvedilol"), ("BNP", "echocardiogram")),
        Concept("I48.91", CHRONIC, ("atrial fibrillation", "AFib", "a-fib"), ("apixaban", "metoprolol"), ("ECG",)),
        Concept("I25.10", CHRONIC, ("coronary artery disease", "CAD", "atherosclerotic heart disease"), ("aspirin", "atorvastatin"), ("stress test",)),
        Concept("N18.30", CHRONIC, ("CKD stage 3", "chronic kidney disease stage 3"), (), ("BMP", "renal panel")),
        Concept("N18.31", CHRONIC, ("CKD stage 3a", "chronic kidney disease stage 3a", "CKD 3a"), (), ("BMP", "renal panel")),
        Concept("N18.32", CHRONIC, ("CKD stage 3b", "chronic kidney disease stage 3b", "CKD 3b"), (), ("BMP", "renal panel")),
        Concept("N18.4", CHRONIC, ("CKD stage 4", "chronic kidney disease stage 4", "CKD 4"), (), ("BMP", "renal panel")),
        Concept("N39.0", ACUTE, ("urinary tract infection", "UTI"), ("nitrofurantoin",), ("urinalysis", "urine culture")),
        Concept("J45.909", CHRONIC, ("asthma", "reactive airway disease"), ("albuterol inhaler", "fluticasone inhaler"), ("spirometry",)),
        Concept("J44.9", CHRONIC, ("COPD", "chronic obstructive pulmonary disease"), ("tiotropium", "albuterol inhaler"), ("spirometry", "chest x-ray")),
        Concept("J06.9", ACUTE, ("upper respiratory infection", "URI", "viral upper respiratory infection"), (), ()),
        Concept("G47.33", CHRONIC, ("obstructive sleep apnea", "OSA"), (), ("sleep study",)),
        Concept("R05.9", ACUTE, ("cough",), ("benzonatate",), ("chest x-ray",)),
        Concept("K21.9", CHRONIC, ("GERD", "gastroesophageal reflux disease", "acid reflux"), ("omeprazole", "famotidine"), ()),
        Concept("M17.11", CHRONIC, ("primary osteoarthritis of the right knee", "right knee osteoarthritis", "OA right knee"), ("meloxicam",), ("knee x-ray",)),
        Concept("M17.12", CHRONIC, ("primary osteoarthritis of the left knee", "left knee osteoarthritis", "OA left knee"), ("meloxicam",), ("knee x-ray",)),
        Concept("M17.0", CHRONIC, ("bilateral knee osteoarthritis", "osteoarthritis of both knees", "OA bilateral knees"), ("meloxicam",), ("knee x-ray",)),
        Concept("M17.10", CHRONIC, ("knee osteoarthritis", "osteoarthritis of the knee", "degenerative joint disease of the knee"), ("meloxicam",), ("knee x-ray",)),
        Concept("M25.561", ACUTE, ("right knee pain", "pain in right knee"), ("meloxicam",), ("knee x-ray",)),
        Concept("M25.562", ACUTE, ("left knee pain", "pain in left knee"), ("meloxicam",), ("knee x-ray",)),
        Concept("M54.50", ACUTE, ("low back pain", "LBP", "lumbago"), ("cyclobenzaprine",), ("lumbar x-ray",)),
        Concept("F32.A", CHRONIC, ("depression", "depressive disorder"), ("sertraline", "escitalopram"), ()),
        Concept("F33.1", CHRONIC, ("major depressive disorder, recurrent, moderate", "recurrent MDD, moderate", "MDD, recurrent episode, moderate severity"), ("sertraline", "bupropion"), ()),
        Concept("F41.1", CHRONIC, ("generalized anxiety disorder", "GAD"), ("buspirone", "escitalopram"), ()),
        Concept("F43.10", CHRONIC, ("PTSD", "post-traumatic stress disorder"), ("prazosin", "sertraline"), ()),
        Concept("F90.9", CHRONIC, ("ADHD", "attention deficit hyperactivity disorder"), ("methylphenidate", "atomoxetine"), ()),
        Concept("F17.210", CHRONIC, ("nicotine dependence, cigarettes", "tobacco use disorder, cigarettes", "cigarette smoker with nicotine dependence"), ("nicotine patch", "varenicline"), ()),
        Concept("R07.9", ACUTE, ("chest pain",), (), ("ECG", "troponin")),
        Concept("R51.9", ACUTE, ("headache", "cephalgia"), (), ()),
    ]
}

# Concepts that are never an "assessment" line on their own.
STATUS_CONCEPTS = {"Z79.4", "Z79.84", "Z00.00", "Z23"}

# The label space the neural model predicts.
CONCEPT_LABELS: list[str] = sorted(set(CONCEPTS) | STATUS_CONCEPTS)

SPECIALTIES: dict[str, list[str]] = {
    "Primary care": ["E11.9", "E11.65", "R73.03", "E78.5", "E66.9", "E03.9", "I10", "K21.9", "J06.9", "N39.0", "M54.50", "F32.A", "F17.210", "R51.9", "N18.31", "N18.32", "G47.33"],
    "Cardiology": ["I10", "I50.9", "I48.91", "I25.10", "E78.5", "R07.9", "N18.30", "N18.4", "E11.9", "F17.210"],
    "Endocrinology": ["E11.9", "E11.65", "E10.9", "R73.03", "E03.9", "E66.9", "E78.5", "N18.31", "N18.32", "N18.4", "I10"],
    "Behavioral health": ["F32.A", "F33.1", "F41.1", "F43.10", "F90.9", "F17.210", "G47.33"],
    "Pulmonology": ["J45.909", "J44.9", "G47.33", "R05.9", "F17.210", "E66.9", "K21.9"],
    "Orthopedics": ["M17.11", "M17.12", "M17.0", "M17.10", "M25.561", "M25.562", "M54.50", "E66.9"],
    "Urgent care": ["J06.9", "N39.0", "R05.9", "R07.9", "R51.9", "M54.50", "M25.561", "M25.562", "J45.909"],
}
SPECIALTY_WEIGHTS = [0.28, 0.14, 0.13, 0.13, 0.10, 0.10, 0.12]

# Groups where at most one member may be active in the same note.
EXCLUSIVE_GROUPS = [
    {"E11.9", "E11.65", "E10.9", "R73.03"},
    {"N18.30", "N18.31", "N18.32", "N18.4"},
    {"M17.11", "M17.12", "M17.0", "M17.10"},
    {"F32.A", "F33.1"},
]

STATUS_TEXT = {
    "stable": ["stable", "well controlled", "at goal", "doing well on current regimen", "not worsening", "unchanged and stable"],
    "worsening": ["worsening", "not at goal", "uncontrolled", "progressing despite treatment", "exacerbation noted"],
    "severe": ["severe exacerbation", "markedly worse with severe exacerbation"],
    "acute": ["new onset, uncomplicated", "acute, uncomplicated", "new problem, uncomplicated"],
}
UNCERTAIN = ["rule out", "possible", "suspected", "probable", "cannot exclude"]
SYMPTOM_NEGATIONS = ["chest pain", "shortness of breath", "fever", "cough", "headache", "dysuria", "palpitations", "abdominal pain"]
HISTORIANS = ["daughter", "son", "spouse", "caregiver"]
EXTERNAL = ["outside cardiology notes", "records from prior PCP", "hospital discharge summary"]


@dataclass
class Encounter:
    id: str
    specialty: str
    patient_type: str  # "new" | "established"
    preventive: bool
    text: str
    concepts: list[str]
    codes: list[str]
    em: str | None
    mdm: dict = field(default_factory=dict)
    facts: dict = field(default_factory=dict)


def _typo(word: str, rng: random.Random) -> str:
    if len(word) < 6 or not word.isalpha() or word.isupper():
        return word
    i = rng.randrange(1, len(word) - 2)
    return word[:i] + word[i + 1] + word[i] + word[i + 2 :]


def _noisy(sentence: str, rng: random.Random, p: float = 0.02) -> str:
    return " ".join(_typo(w, rng) if rng.random() < p else w for w in sentence.split(" "))


def _pick_conditions(spec: str, rng: random.Random, n: int) -> list[str]:
    pool = SPECIALTIES[spec][:]
    rng.shuffle(pool)
    chosen: list[str] = []
    for code in pool:
        if len(chosen) >= n:
            break
        if any(code in g and g & set(chosen) for g in EXCLUSIVE_GROUPS):
            continue
        chosen.append(code)
    return chosen


def generate_encounter(idx: int, rng: random.Random) -> Encounter:
    spec = rng.choices(list(SPECIALTIES), weights=SPECIALTY_WEIGHTS)[0]
    preventive = spec == "Primary care" and rng.random() < 0.12
    patient_type = "new" if rng.random() < 0.25 else "established"
    age = rng.randint(19, 88)
    sex = rng.choice(["male", "female"])
    pron = "He" if sex == "male" else "She"

    n = rng.choices([1, 2, 3, 4], weights=[0.25, 0.35, 0.28, 0.12])[0]
    if preventive:
        n = rng.choice([0, 1, 1, 2])
    conds = _pick_conditions(spec, rng, n) if n else []
    # Rare documentation conflict (type 1 and type 2 both documented) to exercise Excludes1.
    if spec == "Endocrinology" and rng.random() < 0.03 and "E10.9" not in conds:
        conds = [c for c in conds if c not in {"E11.9", "E11.65", "R73.03"}] + ["E11.9", "E10.9"]

    statuses: dict[str, str] = {}
    for c in conds:
        if CONCEPTS[c].kind == ACUTE:
            statuses[c] = "acute"
        elif preventive:
            statuses[c] = "stable"
        else:
            statuses[c] = rng.choices(["stable", "worsening", "severe"], weights=[0.6, 0.34, 0.06])[0]

    concepts = set(conds)
    meds: list[str] = []
    has_t2 = bool({"E11.9", "E11.65"} & concepts)
    if has_t2:
        if rng.random() < 0.7:
            meds.append("metformin 1000 mg twice daily")
            concepts.add("Z79.84")
        if rng.random() < 0.35:
            meds.append("insulin glargine 20 units nightly")
            concepts.add("Z79.4")
    if "E10.9" in concepts:
        meds.append("insulin glargine 18 units nightly")
        meds.append("insulin lispro sliding scale")
        concepts.add("Z79.4")
    for c in conds:
        if CONCEPTS[c].drugs and rng.random() < 0.6:
            d = rng.choice(CONCEPTS[c].drugs)
            if "insulin" in d or d == "metformin":
                continue  # diabetes medications are handled above
            meds.append(f"{d} as directed")
    if preventive:
        concepts.add("Z00.00")
    vaccine = rng.random() < (0.5 if preventive else 0.08)
    if vaccine:
        concepts.add("Z23")

    # BMI: obese patients get 30-39.9; others usually lower but sometimes >= 30 without a diagnosis.
    if "E66.9" in concepts:
        bmi = round(rng.uniform(30.0, 39.9), 1)
    elif rng.random() < 0.15:
        bmi = round(rng.uniform(30.0, 36.0), 1)  # trap: BMI documented, no weight diagnosis
    else:
        bmi = round(rng.uniform(19.0, 29.9), 1)
    abnormal = preventive and bool(conds) and rng.random() < 0.5

    # ---------------- data reviewed / ordered (MDM data element)
    tests: list[str] = []
    for c in conds:
        for t in CONCEPTS[c].tests:
            if rng.random() < 0.45 and t not in tests:
                tests.append(t)
    data_lines = []
    for t in tests:
        data_lines.append(f"{rng.choice(['Reviewed', 'Ordered'])} {t}.")
    if rng.random() < 0.15:
        data_lines.append(f"Reviewed {rng.choice(EXTERNAL)}.")
        tests.append("external")
    historian = rng.random() < 0.08
    if historian:
        data_lines.append(f"History obtained from {rng.choice(HISTORIANS)} as independent historian.")

    # ---------------- plan / risk element
    plan_lines: dict[str, str] = {}
    risk_flags = {"rx": False, "otc": False, "hospital": False}
    for c in conds:
        st = statuses[c]
        con = CONCEPTS[c]
        if st == "severe":
            plan_lines[c] = "Discussed hospital admission; patient prefers close outpatient follow-up."
            risk_flags["hospital"] = True
        elif con.drugs and rng.random() < 0.7:
            d = rng.choice(con.drugs)
            verb = rng.choice(["Continue", "Increase", "Start", "Refill"] if st != "stable" else ["Continue", "Refill"])
            plan_lines[c] = f"{verb} {d}."
            risk_flags["rx"] |= verb in {"Increase", "Start"}  # only changed therapy counts as Rx management
        elif con.kind == ACUTE and rng.random() < 0.6:
            plan_lines[c] = rng.choice(["Recommend OTC acetaminophen.", "Supportive care with fluids and rest, OTC analgesics as needed."])
            risk_flags["otc"] = True
        else:
            plan_lines[c] = rng.choice(["Monitor.", "No changes today.", "Recheck at next visit."])

    # ---------------- ground truth: concepts -> guideline codes, MDM -> E/M
    problems = [Problem(kind=CONCEPTS[c].kind, status=statuses[c]) for c in conds]
    n_data = len(tests)
    mdm = mdm_level(problems, n_data_items=n_data, independent_historian=historian,
                    rx=risk_flags["rx"], otc=risk_flags["otc"], hospital=risk_flags["hospital"])
    em = None if preventive else em_code(patient_type, mdm["level"])
    result = apply_guidelines(concepts, bmi=bmi, abnormal_findings=abnormal)
    codes = list(result.codes)
    if codes and rng.random() < 0.01:  # coder disagreement / label noise
        codes.remove(rng.choice(codes))

    # ---------------- render note text
    lines: list[str] = []
    visit = "Annual preventive exam" if preventive else f"{patient_type.capitalize()} patient office visit"
    lines.append(f"VISIT TYPE: {visit}")
    lines.append(f"SPECIALTY: {spec}")
    if conds:
        cc = ", ".join(rng.choice(CONCEPTS[c].mentions) for c in conds[:2])
        lines.append(f"CHIEF COMPLAINT: {'follow-up of ' if patient_type == 'established' and not preventive else ''}{cc}")
    else:
        lines.append("CHIEF COMPLAINT: routine physical")

    hpi = [f"{age}-year-old {sex} presents {'for an annual physical' if preventive else 'for evaluation'}."]
    for c in conds:
        hpi.append(f"{pron} reports {rng.choice(['ongoing', 'continued', 'follow-up of'])} {rng.choice(CONCEPTS[c].mentions)}.")
    negs = rng.sample(SYMPTOM_NEGATIONS, k=rng.randint(1, 3))
    hpi.append(f"{rng.choice(['Denies', 'Negative for', 'No'])} {', '.join(negs)}.")
    lines.append("HPI: " + " ".join(hpi))

    # Past history: active conditions plus inactive/resolved distractors.
    pmh = [rng.choice(CONCEPTS[c].mentions) for c in conds if CONCEPTS[c].kind == CHRONIC]
    distractors = [c for c in CONCEPTS if c not in concepts and not any(c in g and g & concepts for g in EXCLUSIVE_GROUPS)]
    for c in rng.sample(distractors, k=rng.choice([0, 0, 1, 2])):
        m = rng.choice(CONCEPTS[c].mentions)
        pmh.append(rng.choice([f"remote history of {m}", f"{m} - resolved", f"history of {m}, resolved"]))
    rng.shuffle(pmh)
    lines.append("PAST MEDICAL HISTORY: " + ("; ".join(pmh) if pmh else "none"))
    lines.append("MEDICATIONS: " + ("; ".join(meds) if meds else "none"))
    if rng.random() < 0.4:
        fc = rng.choice([c for c in CONCEPTS if CONCEPTS[c].kind == CHRONIC])
        lines.append(f"FAMILY HISTORY: {rng.choice(['Mother', 'Father', 'Sibling'])} with {rng.choice(CONCEPTS[fc].mentions)}.")
    lines.append(f"VITALS: BP {rng.randint(108, 168)}/{rng.randint(64, 98)}, HR {rng.randint(58, 104)}, BMI {bmi}")
    if data_lines:
        lines.append("DATA: " + " ".join(data_lines))

    ap = ["ASSESSMENT AND PLAN:"]
    k = 0
    for c in conds:
        k += 1
        mention = rng.choice(CONCEPTS[c].mentions)
        options = STATUS_TEXT[statuses[c]]
        if c in {"E11.9", "E10.9"}:  # "uncontrolled" diabetes indexes to hyperglycemia/hypoglycemia codes
            options = [o for o in options if o != "uncontrolled"]
        ap.append(f"{k}. {mention[0].upper() + mention[1:]} - {rng.choice(options)}. {plan_lines[c]}")
    if rng.random() < 0.25:  # uncertain diagnosis: must NOT be coded
        uc = rng.choice([c for c in CONCEPTS if c not in concepts and not any(c in g and g & concepts for g in EXCLUSIVE_GROUPS)])
        k += 1
        ap.append(f"{k}. {rng.choice(UNCERTAIN).capitalize()} {rng.choice(CONCEPTS[uc].mentions)}; workup as above.")
    if preventive:
        k += 1
        ap.append(f"{k}. Annual preventive examination completed. Age-appropriate screening reviewed.")
        if abnormal:
            ap.append("Abnormal findings identified on today's exam and screening; addressed above.")
        else:
            ap.append("No abnormal findings on today's exam.")
    if vaccine:
        k += 1
        ap.append(f"{k}. {rng.choice(['Influenza vaccine administered today.', 'Tdap vaccine given today.', 'Pneumococcal vaccine administered.'])}")
    if "Z79.84" in concepts and rng.random() < 0.5:
        ap.append("Long-term use of oral hypoglycemic noted.")
    lines.append("\n".join(ap))

    text = "\n".join(_noisy(l, rng) if not l.startswith(("VISIT", "SPECIALTY", "VITALS")) else l for l in lines)
    return Encounter(
        id=f"enc-{idx:05d}",
        specialty=spec,
        patient_type=patient_type,
        preventive=preventive,
        text=text,
        concepts=sorted(concepts),
        codes=codes,
        em=em,
        mdm=mdm,
        facts={"bmi": bmi, "abnormal_findings": abnormal, "historian": historian, "n_data_items": n_data},
    )


def generate(n: int, seed: int = 7) -> list[Encounter]:
    rng = random.Random(seed)
    return [generate_encounter(i, rng) for i in range(n)]


def save_jsonl(encs: list[Encounter], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for e in encs:
            f.write(json.dumps(asdict(e)) + "\n")


def load_jsonl(path: Path) -> list[Encounter]:
    with path.open() as f:
        return [Encounter(**json.loads(line)) for line in f]
