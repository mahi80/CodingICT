"""Code catalog: the ICD-10-CM subset this demo covers, plus outpatient E/M levels.

ICD-10-CM code titles are published by CMS/NCHS and are in the public domain.
E/M levels are referenced by number only, with plain-language labels written
for this project (no AMA CPT descriptors are reproduced).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Code:
    code: str
    title: str
    category: str  # body-system grouping, used by rules and reporting


ICD10: dict[str, Code] = {
    c.code: c
    for c in [
        # Endocrine / metabolic
        Code("E11.9", "Type 2 diabetes mellitus without complications", "endocrine"),
        Code("E11.65", "Type 2 diabetes mellitus with hyperglycemia", "endocrine"),
        Code("E11.22", "Type 2 diabetes mellitus with diabetic chronic kidney disease", "endocrine"),
        Code("E10.9", "Type 1 diabetes mellitus without complications", "endocrine"),
        Code("R73.03", "Prediabetes", "endocrine"),
        Code("E78.5", "Hyperlipidemia, unspecified", "endocrine"),
        Code("E66.9", "Obesity, unspecified", "endocrine"),
        Code("E03.9", "Hypothyroidism, unspecified", "endocrine"),
        Code("Z79.4", "Long term (current) use of insulin", "status"),
        Code("Z79.84", "Long term (current) use of oral hypoglycemic drugs", "status"),
        Code("Z68.30", "Body mass index [BMI] 30.0-30.9, adult", "status"),
        Code("Z68.31", "Body mass index [BMI] 31.0-31.9, adult", "status"),
        Code("Z68.32", "Body mass index [BMI] 32.0-32.9, adult", "status"),
        Code("Z68.33", "Body mass index [BMI] 33.0-33.9, adult", "status"),
        Code("Z68.34", "Body mass index [BMI] 34.0-34.9, adult", "status"),
        Code("Z68.35", "Body mass index [BMI] 35.0-35.9, adult", "status"),
        Code("Z68.36", "Body mass index [BMI] 36.0-36.9, adult", "status"),
        Code("Z68.37", "Body mass index [BMI] 37.0-37.9, adult", "status"),
        Code("Z68.38", "Body mass index [BMI] 38.0-38.9, adult", "status"),
        Code("Z68.39", "Body mass index [BMI] 39.0-39.9, adult", "status"),
        # Circulatory
        Code("I10", "Essential (primary) hypertension", "circulatory"),
        Code("I11.0", "Hypertensive heart disease with heart failure", "circulatory"),
        Code("I12.9", "Hypertensive chronic kidney disease with stage 1 through stage 4 chronic kidney disease, or unspecified chronic kidney disease", "circulatory"),
        Code("I13.0", "Hypertensive heart and chronic kidney disease with heart failure and stage 1 through stage 4 chronic kidney disease, or unspecified chronic kidney disease", "circulatory"),
        Code("I50.9", "Heart failure, unspecified", "circulatory"),
        Code("I48.91", "Unspecified atrial fibrillation", "circulatory"),
        Code("I25.10", "Atherosclerotic heart disease of native coronary artery without angina pectoris", "circulatory"),
        # Renal / GU
        Code("N18.30", "Chronic kidney disease, stage 3 unspecified", "renal"),
        Code("N18.31", "Chronic kidney disease, stage 3a", "renal"),
        Code("N18.32", "Chronic kidney disease, stage 3b", "renal"),
        Code("N18.4", "Chronic kidney disease, stage 4 (severe)", "renal"),
        Code("N39.0", "Urinary tract infection, site not specified", "renal"),
        # Respiratory
        Code("J45.909", "Unspecified asthma, uncomplicated", "respiratory"),
        Code("J44.9", "Chronic obstructive pulmonary disease, unspecified", "respiratory"),
        Code("J06.9", "Acute upper respiratory infection, unspecified", "respiratory"),
        Code("G47.33", "Obstructive sleep apnea (adult) (pediatric)", "respiratory"),
        Code("R05.9", "Cough, unspecified", "symptom"),
        # Digestive
        Code("K21.9", "Gastro-esophageal reflux disease without esophagitis", "digestive"),
        # Musculoskeletal
        Code("M17.11", "Unilateral primary osteoarthritis, right knee", "musculoskeletal"),
        Code("M17.12", "Unilateral primary osteoarthritis, left knee", "musculoskeletal"),
        Code("M17.10", "Unilateral primary osteoarthritis, unspecified knee", "musculoskeletal"),
        Code("M17.0", "Bilateral primary osteoarthritis of knee", "musculoskeletal"),
        Code("M25.561", "Pain in right knee", "symptom"),
        Code("M25.562", "Pain in left knee", "symptom"),
        Code("M54.50", "Low back pain, unspecified", "musculoskeletal"),
        # Behavioral health
        Code("F32.A", "Depression, unspecified", "behavioral"),
        Code("F33.1", "Major depressive disorder, recurrent, moderate", "behavioral"),
        Code("F41.1", "Generalized anxiety disorder", "behavioral"),
        Code("F43.10", "Post-traumatic stress disorder, unspecified", "behavioral"),
        Code("F90.9", "Attention-deficit hyperactivity disorder, unspecified type", "behavioral"),
        Code("F17.210", "Nicotine dependence, cigarettes, uncomplicated", "behavioral"),
        # Symptoms / encounters
        Code("R07.9", "Chest pain, unspecified", "symptom"),
        Code("R51.9", "Headache, unspecified", "symptom"),
        Code("Z00.00", "Encounter for general adult medical examination without abnormal findings", "encounter"),
        Code("Z00.01", "Encounter for general adult medical examination with abnormal findings", "encounter"),
        Code("Z23", "Encounter for immunization", "encounter"),
    ]
}

ICD_CODES: list[str] = sorted(ICD10)

# Office/outpatient E/M levels selected by medical decision making (MDM).
EM_LEVELS: dict[str, str] = {
    "99202": "New patient, straightforward MDM",
    "99203": "New patient, low MDM",
    "99204": "New patient, moderate MDM",
    "99205": "New patient, high MDM",
    "99212": "Established patient, straightforward MDM",
    "99213": "Established patient, low MDM",
    "99214": "Established patient, moderate MDM",
    "99215": "Established patient, high MDM",
}

MDM_ORDER = ["straightforward", "low", "moderate", "high"]
EM_BY_MDM = {
    ("new", "straightforward"): "99202",
    ("new", "low"): "99203",
    ("new", "moderate"): "99204",
    ("new", "high"): "99205",
    ("established", "straightforward"): "99212",
    ("established", "low"): "99213",
    ("established", "moderate"): "99214",
    ("established", "high"): "99215",
}


def bmi_code(bmi: float) -> str | None:
    """Map an adult BMI value to the Z68.3x code this demo supports (30.0-39.9)."""
    if 30.0 <= bmi < 40.0:
        return f"Z68.3{int(bmi) - 30}"
    return None


def title(code: str) -> str:
    if code in ICD10:
        return ICD10[code].title
    return EM_LEVELS.get(code, code)
