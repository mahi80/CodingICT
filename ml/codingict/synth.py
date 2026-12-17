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
        # --- expanded catalog: endocrine / metabolic
        Concept("E11.21", CHRONIC, ("type 2 diabetes with diabetic nephropathy", "diabetic nephropathy due to type 2 diabetes"), ("metformin", "dapagliflozin"), ("A1c", "urine albumin")),
        Concept("E11.29", CHRONIC, ("type 2 diabetes with other diabetic kidney complication", "other diabetic kidney complication in type 2 diabetes"), ("metformin",), ("A1c", "BMP")),
        Concept("E11.40", CHRONIC, ("type 2 diabetes with diabetic neuropathy", "diabetic neuropathy in type 2 diabetes"), ("metformin", "gabapentin"), ("A1c",)),
        Concept("E11.42", CHRONIC, ("type 2 diabetes with diabetic polyneuropathy", "diabetic polyneuropathy"), ("metformin", "pregabalin"), ("A1c",)),
        Concept("E11.319", CHRONIC, ("type 2 diabetes with unspecified diabetic retinopathy without macular edema", "diabetic retinopathy in type 2 diabetes"), ("metformin",), ("A1c", "dilated eye exam")),
        Concept("E10.65", CHRONIC, ("type 1 diabetes with hyperglycemia", "type 1 diabetes mellitus with hyperglycemia"), ("insulin glargine", "insulin lispro"), ("A1c",)),
        Concept("E13.9", CHRONIC, ("other specified diabetes mellitus without complications", "secondary diabetes mellitus without complications"), ("metformin",), ("A1c",)),
        Concept("E09.9", CHRONIC, ("drug-induced diabetes mellitus without complications", "steroid-induced diabetes mellitus"), ("metformin",), ("A1c",)),
        Concept("E78.00", CHRONIC, ("pure hypercholesterolemia", "familial hypercholesterolemia", "elevated cholesterol"), ("atorvastatin", "rosuvastatin"), ("lipid panel",)),
        Concept("E78.1", CHRONIC, ("hypertriglyceridemia", "elevated triglycerides", "pure hyperglyceridemia"), ("fenofibrate", "icosapent ethyl"), ("lipid panel",)),
        Concept("E78.2", CHRONIC, ("mixed hyperlipidemia", "combined hyperlipidemia"), ("atorvastatin", "fenofibrate"), ("lipid panel",)),
        Concept("E78.41", CHRONIC, ("elevated lipoprotein(a)", "elevated Lp(a)"), ("atorvastatin",), ("lipid panel",)),
        Concept("E66.01", CHRONIC, ("morbid obesity", "severe obesity due to excess calories"), ("semaglutide", "phentermine"), ()),
        Concept("E66.3", CHRONIC, ("overweight", "overweight status"), (), ("lipid panel",)),
        Concept("E04.1", CHRONIC, ("nontoxic single thyroid nodule", "solitary thyroid nodule"), (), ("thyroid ultrasound", "TSH")),
        Concept("E04.9", CHRONIC, ("nontoxic goiter", "goiter, unspecified", "thyroid goiter"), (), ("TSH", "thyroid ultrasound")),
        Concept("E05.90", CHRONIC, ("thyrotoxicosis", "hyperthyroidism"), ("methimazole", "propranolol"), ("TSH", "free T4")),
        Concept("E06.3", CHRONIC, ("autoimmune thyroiditis", "Hashimoto thyroiditis"), ("levothyroxine",), ("TSH", "thyroid peroxidase antibody")),
        Concept("E55.9", CHRONIC, ("vitamin D deficiency", "low vitamin D"), ("cholecalciferol",), ("vitamin D level",)),
        Concept("E53.8", CHRONIC, ("vitamin B deficiency", "vitamin B12 deficiency"), ("cyanocobalamin",), ("vitamin B12 level",)),
        Concept("E87.1", ACUTE, ("hyponatremia", "low sodium"), (), ("BMP",)),
        Concept("E87.5", ACUTE, ("hyperkalemia", "elevated potassium"), (), ("BMP",)),
        Concept("E87.6", ACUTE, ("hypokalemia", "low potassium"), ("potassium chloride",), ("BMP",)),
        Concept("E86.0", ACUTE, ("dehydration", "volume depletion"), (), ("BMP",)),
        Concept("E28.2", CHRONIC, ("polycystic ovary syndrome", "PCOS", "polycystic ovarian syndrome"), ("metformin", "combined oral contraceptive"), ("testosterone level", "pelvic ultrasound")),
        Concept("E21.0", CHRONIC, ("primary hyperparathyroidism", "hyperparathyroidism"), ("cinacalcet",), ("calcium level", "PTH level")),
        Concept("E27.40", CHRONIC, ("adrenocortical insufficiency", "adrenal insufficiency"), ("hydrocortisone", "fludrocortisone"), ("cortisol level", "ACTH stimulation test")),
        # --- hematology
        Concept("D50.9", CHRONIC, ("iron deficiency anemia", "iron deficiency anemia, unspecified"), ("ferrous sulfate",), ("iron studies", "CBC")),
        Concept("D64.9", CHRONIC, ("anemia, unspecified", "unspecified anemia"), (), ("CBC",)),
        Concept("D51.9", CHRONIC, ("vitamin B12 deficiency anemia", "B12 deficiency anemia"), ("cyanocobalamin",), ("vitamin B12 level", "CBC")),
        Concept("D69.6", CHRONIC, ("thrombocytopenia", "low platelets"), (), ("CBC", "peripheral smear")),
        # --- circulatory
        Concept("I20.0", ACUTE, ("unstable angina",), ("aspirin", "nitroglycerin"), ("ECG", "troponin")),
        Concept("I20.9", CHRONIC, ("angina pectoris", "stable angina"), ("nitroglycerin", "metoprolol"), ("stress test", "ECG")),
        Concept("I25.2", CHRONIC, ("old myocardial infarction", "history of myocardial infarction", "prior MI"), ("aspirin", "atorvastatin"), ("echocardiogram",)),
        Concept("I25.5", CHRONIC, ("ischemic cardiomyopathy", "ischemic cardiomyopathy with reduced ejection fraction"), ("carvedilol", "lisinopril", "furosemide"), ("echocardiogram", "BNP")),
        Concept("I48.0", CHRONIC, ("paroxysmal atrial fibrillation", "paroxysmal AFib"), ("apixaban", "metoprolol"), ("ECG", "Holter monitor")),
        Concept("I48.11", CHRONIC, ("longstanding persistent atrial fibrillation", "chronic atrial fibrillation"), ("apixaban", "metoprolol"), ("ECG", "echocardiogram")),
        Concept("I50.22", CHRONIC, ("chronic systolic heart failure", "systolic heart failure", "HFrEF"), ("sacubitril valsartan", "carvedilol", "furosemide"), ("echocardiogram", "BNP")),
        Concept("I50.32", CHRONIC, ("chronic diastolic heart failure", "diastolic heart failure", "HFpEF"), ("furosemide", "spironolactone"), ("echocardiogram", "BNP")),
        Concept("I50.42", CHRONIC, ("chronic combined systolic and diastolic heart failure", "combined heart failure"), ("carvedilol", "furosemide"), ("echocardiogram", "BNP")),
        Concept("I73.9", CHRONIC, ("peripheral vascular disease", "peripheral artery disease", "PAD"), ("aspirin", "atorvastatin"), ("ankle-brachial index",)),
        Concept("I70.209", CHRONIC, ("atherosclerosis of extremities with intermittent claudication", "intermittent claudication"), ("cilostazol", "atorvastatin"), ("ankle-brachial index",)),
        Concept("I65.21", CHRONIC, ("occlusion and stenosis of right carotid artery", "right carotid artery stenosis"), ("aspirin", "atorvastatin"), ("carotid ultrasound",)),
        Concept("I15.9", CHRONIC, ("secondary hypertension", "secondary hypertension, unspecified"), ("amlodipine", "losartan"), ("renal ultrasound", "aldosterone level")),
        Concept("I16.0", ACUTE, ("hypertensive urgency", "elevated blood pressure with symptoms"), ("amlodipine",), ("ECG", "BMP")),
        Concept("I16.1", ACUTE, ("hypertensive emergency", "malignant hypertension"), ("labetalol",), ("ECG", "troponin")),
        Concept("I49.9", CHRONIC, ("cardiac arrhythmia", "unspecified arrhythmia"), ("metoprolol",), ("ECG", "Holter monitor")),
        Concept("I82.401", ACUTE, ("acute deep vein thrombosis of right lower extremity", "right lower extremity DVT"), ("apixaban", "warfarin"), ("venous duplex ultrasound",)),
        Concept("I82.402", ACUTE, ("acute deep vein thrombosis of left lower extremity", "left lower extremity DVT"), ("apixaban", "warfarin"), ("venous duplex ultrasound",)),
        Concept("I82.409", ACUTE, ("acute deep vein thrombosis of lower extremity", "DVT of unspecified lower extremity"), ("apixaban",), ("venous duplex ultrasound",)),
        Concept("I26.99", ACUTE, ("acute pulmonary embolism", "pulmonary embolism"), ("apixaban", "warfarin"), ("CT pulmonary angiography", "troponin")),
        Concept("I83.90", CHRONIC, ("asymptomatic varicose veins", "varicose veins of lower extremity"), (), ("venous duplex ultrasound",)),
        Concept("I87.2", CHRONIC, ("chronic venous insufficiency", "venous insufficiency"), (), ("venous duplex ultrasound",)),
        # --- respiratory
        Concept("J00", ACUTE, ("acute nasopharyngitis", "common cold"), (), ()),
        Concept("J01.00", ACUTE, ("acute maxillary sinusitis", "acute maxillary sinusitis, unspecified"), ("amoxicillin-clavulanate",), ()),
        Concept("J01.90", ACUTE, ("acute sinusitis", "acute sinusitis, unspecified"), ("amoxicillin-clavulanate", "doxycycline"), ()),
        Concept("J02.9", ACUTE, ("acute pharyngitis", "sore throat"), (), ("rapid strep test",)),
        Concept("J03.90", ACUTE, ("acute tonsillitis", "tonsillitis"), ("penicillin V",), ("rapid strep test",)),
        Concept("J04.0", ACUTE, ("acute laryngitis", "laryngitis"), (), ()),
        Concept("J12.9", ACUTE, ("viral pneumonia", "viral pneumonia, unspecified"), (), ("chest x-ray",)),
        Concept("J18.9", ACUTE, ("pneumonia", "pneumonia, unspecified organism"), ("azithromycin", "ceftriaxone"), ("chest x-ray",)),
        Concept("J20.9", ACUTE, ("acute bronchitis", "acute bronchitis, unspecified"), ("albuterol inhaler",), ("chest x-ray",)),
        Concept("J22", ACUTE, ("acute lower respiratory infection", "lower respiratory tract infection"), (), ("chest x-ray",)),
        Concept("J30.9", CHRONIC, ("allergic rhinitis", "hay fever"), ("fluticasone nasal spray", "cetirizine"), ()),
        Concept("J31.0", CHRONIC, ("chronic rhinitis", "nonallergic rhinitis"), ("fluticasone nasal spray",), ()),
        Concept("J32.9", CHRONIC, ("chronic sinusitis", "chronic sinusitis, unspecified"), ("fluticasone nasal spray",), ("sinus CT",)),
        Concept("J35.01", CHRONIC, ("chronic tonsillitis", "recurrent tonsillitis"), (), ()),
        Concept("J40", ACUTE, ("bronchitis, not specified as acute or chronic", "unspecified bronchitis"), (), ("chest x-ray",)),
        Concept("J42", CHRONIC, ("chronic bronchitis", "chronic bronchitis, unspecified"), ("tiotropium",), ("spirometry",)),
        Concept("J43.9", CHRONIC, ("emphysema", "emphysema, unspecified"), ("tiotropium",), ("spirometry", "chest CT")),
        Concept("J44.0", ACUTE, ("COPD with acute lower respiratory infection", "COPD exacerbation with lower respiratory infection"), ("prednisone", "azithromycin"), ("chest x-ray",)),
        Concept("J44.1", ACUTE, ("COPD with acute exacerbation", "acute exacerbation of COPD"), ("prednisone", "albuterol inhaler"), ("chest x-ray", "spirometry")),
        Concept("J45.20", CHRONIC, ("mild intermittent asthma", "intermittent asthma"), ("albuterol inhaler",), ("spirometry",)),
        Concept("J45.30", CHRONIC, ("mild persistent asthma", "mild persistent asthma, uncomplicated"), ("fluticasone inhaler", "albuterol inhaler"), ("spirometry",)),
        Concept("J45.40", CHRONIC, ("moderate persistent asthma", "moderate persistent asthma, uncomplicated"), ("fluticasone salmeterol inhaler", "albuterol inhaler"), ("spirometry",)),
        Concept("J45.50", CHRONIC, ("severe persistent asthma", "severe persistent asthma, uncomplicated"), ("budesonide formoterol inhaler",), ("spirometry",)),
        Concept("J45.901", ACUTE, ("asthma with acute exacerbation", "asthma exacerbation"), ("prednisone", "albuterol inhaler"), ("peak flow measurement",)),
        Concept("J47.9", CHRONIC, ("bronchiectasis", "bronchiectasis, uncomplicated"), ("albuterol inhaler",), ("chest CT",)),
        Concept("J84.10", CHRONIC, ("pulmonary fibrosis", "idiopathic pulmonary fibrosis", "IPF"), ("pirfenidone",), ("chest CT", "pulmonary function test")),
        # --- digestive
        Concept("K22.70", CHRONIC, ("Barrett's esophagus", "Barrett esophagus without dysplasia"), ("omeprazole",), ("upper endoscopy",)),
        Concept("K25.9", CHRONIC, ("gastric ulcer", "gastric ulcer without hemorrhage"), ("omeprazole",), ("upper endoscopy", "H. pylori test")),
        Concept("K27.9", CHRONIC, ("peptic ulcer", "peptic ulcer disease"), ("omeprazole",), ("upper endoscopy",)),
        Concept("K29.70", CHRONIC, ("gastritis", "gastritis without bleeding"), ("omeprazole",), ("upper endoscopy",)),
        Concept("K30", CHRONIC, ("functional dyspepsia", "dyspepsia"), ("omeprazole",), ()),
        Concept("K50.90", CHRONIC, ("Crohn's disease", "Crohn disease without complications"), ("mesalamine", "adalimumab"), ("colonoscopy", "fecal calprotectin")),
        Concept("K51.90", CHRONIC, ("ulcerative colitis", "ulcerative colitis without complications"), ("mesalamine", "budesonide"), ("colonoscopy", "fecal calprotectin")),
        Concept("K57.30", CHRONIC, ("diverticulosis", "diverticulosis of large intestine"), (), ("colonoscopy",)),
        Concept("K57.32", ACUTE, ("diverticulitis", "diverticulitis of large intestine"), ("ciprofloxacin", "metronidazole"), ("CT abdomen",)),
        Concept("K58.0", CHRONIC, ("irritable bowel syndrome with diarrhea", "IBS with diarrhea", "IBS-D"), ("loperamide",), ()),
        Concept("K58.9", CHRONIC, ("irritable bowel syndrome", "IBS"), ("dicyclomine",), ()),
        Concept("K59.00", CHRONIC, ("constipation", "constipation, unspecified"), ("polyethylene glycol",), ()),
        Concept("K59.1", CHRONIC, ("functional diarrhea", "chronic diarrhea"), ("loperamide",), ()),
        Concept("K64.9", CHRONIC, ("hemorrhoids", "internal hemorrhoids"), ("hydrocortisone cream",), ("anoscopy",)),
        Concept("K52.9", ACUTE, ("noninfective gastroenteritis", "gastroenteritis and colitis"), (), ("stool studies",)),
        Concept("K75.81", CHRONIC, ("nonalcoholic steatohepatitis", "NASH"), ("semaglutide", "vitamin E"), ("liver panel", "liver ultrasound")),
        Concept("K76.0", CHRONIC, ("fatty liver", "hepatic steatosis", "NAFLD"), (), ("liver panel", "liver ultrasound")),
        Concept("K80.10", CHRONIC, ("gallstone with chronic cholecystitis", "calculus of gallbladder with chronic cholecystitis"), (), ("abdominal ultrasound",)),
        Concept("K80.20", CHRONIC, ("gallstones", "cholelithiasis", "calculus of gallbladder"), (), ("abdominal ultrasound",)),
        Concept("K81.9", ACUTE, ("cholecystitis", "cholecystitis, unspecified"), ("ceftriaxone",), ("abdominal ultrasound",)),
        Concept("K85.90", ACUTE, ("acute pancreatitis", "pancreatitis without necrosis"), (), ("lipase level", "CT abdomen")),
        # --- musculoskeletal
        Concept("M10.9", CHRONIC, ("gout", "gout, unspecified"), ("allopurinol", "colchicine"), ("uric acid level",)),
        Concept("M06.9", CHRONIC, ("rheumatoid arthritis", "rheumatoid arthritis, unspecified"), ("methotrexate", "hydroxychloroquine"), ("RF and anti-CCP",)),
        Concept("M15.0", CHRONIC, ("primary generalized osteoarthritis", "generalized osteoarthritis"), ("acetaminophen",), ("hand x-ray",)),
        Concept("M16.0", CHRONIC, ("bilateral primary osteoarthritis of hip", "bilateral hip osteoarthritis", "OA bilateral hips"), ("meloxicam",), ("hip x-ray",)),
        Concept("M16.10", CHRONIC, ("primary osteoarthritis of unspecified hip", "hip osteoarthritis", "OA hip unspecified"), ("meloxicam",), ("hip x-ray",)),
        Concept("M16.11", CHRONIC, ("primary osteoarthritis of the right hip", "right hip osteoarthritis", "OA right hip"), ("meloxicam",), ("hip x-ray",)),
        Concept("M16.12", CHRONIC, ("primary osteoarthritis of the left hip", "left hip osteoarthritis", "OA left hip"), ("meloxicam",), ("hip x-ray",)),
        Concept("M18.0", CHRONIC, ("bilateral primary osteoarthritis of first carpometacarpal joints", "thumb base osteoarthritis"), ("meloxicam",), ("hand x-ray",)),
        Concept("M19.011", CHRONIC, ("primary osteoarthritis of right shoulder", "right shoulder osteoarthritis"), ("meloxicam",), ("shoulder x-ray",)),
        Concept("M19.012", CHRONIC, ("primary osteoarthritis of left shoulder", "left shoulder osteoarthritis"), ("meloxicam",), ("shoulder x-ray",)),
        Concept("M25.511", ACUTE, ("right shoulder pain", "pain in right shoulder"), ("meloxicam",), ("shoulder x-ray",)),
        Concept("M25.512", ACUTE, ("left shoulder pain", "pain in left shoulder"), ("meloxicam",), ("shoulder x-ray",)),
        Concept("M25.519", ACUTE, ("shoulder pain", "pain in unspecified shoulder"), ("meloxicam",), ("shoulder x-ray",)),
        Concept("M25.531", ACUTE, ("right wrist pain", "pain in right wrist"), ("meloxicam",), ("wrist x-ray",)),
        Concept("M25.532", ACUTE, ("left wrist pain", "pain in left wrist"), ("meloxicam",), ("wrist x-ray",)),
        Concept("M25.551", ACUTE, ("right hip pain", "pain in right hip"), ("meloxicam",), ("hip x-ray",)),
        Concept("M25.552", ACUTE, ("left hip pain", "pain in left hip"), ("meloxicam",), ("hip x-ray",)),
        Concept("M25.571", ACUTE, ("right ankle pain", "pain in right ankle and foot"), ("meloxicam",), ("ankle x-ray",)),
        Concept("M25.572", ACUTE, ("left ankle pain", "pain in left ankle and foot"), ("meloxicam",), ("ankle x-ray",)),
        Concept("M47.816", CHRONIC, ("lumbar spondylosis", "spondylosis without myelopathy, lumbar region"), ("acetaminophen",), ("lumbar x-ray",)),
        Concept("M48.061", CHRONIC, ("lumbar spinal stenosis", "spinal stenosis, lumbar region"), ("meloxicam",), ("lumbar MRI",)),
        Concept("M51.26", CHRONIC, ("lumbar disc displacement", "intervertebral disc displacement, lumbar region"), ("cyclobenzaprine",), ("lumbar MRI",)),
        Concept("M54.2", ACUTE, ("cervicalgia", "neck pain"), ("cyclobenzaprine",), ("cervical x-ray",)),
        Concept("M54.12", ACUTE, ("cervical radiculopathy", "radiculopathy, cervical region"), ("gabapentin",), ("cervical MRI",)),
        Concept("M54.16", ACUTE, ("lumbar radiculopathy", "sciatica"), ("gabapentin",), ("lumbar MRI",)),
        Concept("M75.40", CHRONIC, ("impingement syndrome of unspecified shoulder", "shoulder impingement"), ("meloxicam",), ("shoulder x-ray",)),
        Concept("M75.41", CHRONIC, ("impingement syndrome of right shoulder", "right shoulder impingement"), ("meloxicam",), ("shoulder x-ray",)),
        Concept("M75.42", CHRONIC, ("impingement syndrome of left shoulder", "left shoulder impingement"), ("meloxicam",), ("shoulder x-ray",)),
        Concept("M75.100", CHRONIC, ("rotator cuff tear of unspecified shoulder", "unspecified rotator cuff tear"), ("meloxicam",), ("shoulder MRI",)),
        Concept("M75.101", CHRONIC, ("rotator cuff tear of right shoulder", "right rotator cuff tear"), ("meloxicam",), ("shoulder MRI",)),
        Concept("M77.11", CHRONIC, ("lateral epicondylitis of right elbow", "right tennis elbow"), ("meloxicam",), ()),
        Concept("M77.12", CHRONIC, ("lateral epicondylitis of left elbow", "left tennis elbow"), ("meloxicam",), ()),
        Concept("M79.10", ACUTE, ("myalgia", "muscle aches", "myalgia, unspecified site"), ("ibuprofen",), ()),
        Concept("M81.0", CHRONIC, ("age-related osteoporosis", "osteoporosis without current fracture"), ("alendronate", "calcium and vitamin D"), ("DEXA scan",)),
        # --- behavioral health
        Concept("F03.90", CHRONIC, ("unspecified dementia", "dementia without behavioral disturbance"), ("donepezil", "memantine"), ("cognitive assessment",)),
        Concept("F20.9", CHRONIC, ("schizophrenia", "schizophrenia, unspecified"), ("risperidone", "aripiprazole"), ()),
        Concept("F31.9", CHRONIC, ("bipolar disorder", "bipolar disorder, unspecified"), ("lithium", "quetiapine"), ("lithium level",)),
        Concept("F31.81", CHRONIC, ("bipolar II disorder", "bipolar type 2 disorder"), ("lamotrigine", "quetiapine"), ()),
        Concept("F40.10", CHRONIC, ("social phobia", "social anxiety disorder"), ("sertraline", "propranolol"), ()),
        Concept("F41.0", CHRONIC, ("panic disorder", "panic attacks"), ("sertraline", "alprazolam"), ()),
        Concept("F41.9", CHRONIC, ("anxiety disorder, unspecified", "unspecified anxiety disorder"), ("buspirone",), ()),
        Concept("F42.9", CHRONIC, ("obsessive-compulsive disorder", "OCD"), ("fluoxetine", "sertraline"), ()),
        Concept("F43.20", CHRONIC, ("adjustment disorder", "adjustment disorder, unspecified"), (), ()),
        Concept("F45.1", CHRONIC, ("undifferentiated somatoform disorder", "somatic symptom disorder"), (), ()),
        Concept("F10.10", CHRONIC, ("alcohol abuse", "alcohol abuse, uncomplicated"), ("naltrexone",), ("AUDIT-C screening",)),
        Concept("F10.20", CHRONIC, ("alcohol dependence", "alcohol dependence, uncomplicated"), ("naltrexone", "acamprosate"), ("liver panel",)),
        Concept("F11.20", CHRONIC, ("opioid dependence", "opioid use disorder"), ("buprenorphine", "naloxone"), ("urine drug screen",)),
        Concept("F12.20", CHRONIC, ("cannabis dependence", "cannabis use disorder"), (), ()),
        # --- neurology
        Concept("G20.A1", CHRONIC, ("Parkinson's disease", "Parkinson disease without dyskinesia"), ("carbidopa levodopa", "pramipexole"), ("daTscan",)),
        Concept("G25.81", CHRONIC, ("restless legs syndrome", "RLS"), ("ropinirole", "gabapentin"), ("iron studies",)),
        Concept("G30.9", CHRONIC, ("Alzheimer's disease", "Alzheimer disease"), ("donepezil", "memantine"), ("MRI brain",)),
        Concept("G31.84", CHRONIC, ("mild cognitive impairment", "MCI"), ("donepezil",), ("neuropsychiatric testing",)),
        Concept("G40.909", CHRONIC, ("epilepsy", "epilepsy, unspecified"), ("levetiracetam", "lamotrigine"), ("EEG",)),
        Concept("G43.709", CHRONIC, ("chronic migraine without aura", "chronic migraine"), ("topiramate", "sumatriptan"), ()),
        Concept("G43.909", CHRONIC, ("migraine", "migraine without status migrainosus"), ("sumatriptan", "topiramate"), ()),
        Concept("G44.209", ACUTE, ("tension-type headache", "tension headache"), ("acetaminophen", "ibuprofen"), ()),
        Concept("G45.9", ACUTE, ("transient ischemic attack", "TIA"), ("aspirin", "clopidogrel"), ("carotid ultrasound", "MRI brain")),
        Concept("G47.00", CHRONIC, ("insomnia", "insomnia, unspecified"), ("melatonin", "trazodone"), ("sleep study",)),
        Concept("G56.00", CHRONIC, ("carpal tunnel syndrome", "carpal tunnel syndrome, unspecified upper limb"), (), ("nerve conduction study",)),
        Concept("G56.01", CHRONIC, ("carpal tunnel syndrome of right upper limb", "right carpal tunnel syndrome"), (), ("nerve conduction study",)),
        Concept("G56.02", CHRONIC, ("carpal tunnel syndrome of left upper limb", "left carpal tunnel syndrome"), (), ("nerve conduction study",)),
        Concept("G62.9", CHRONIC, ("polyneuropathy", "peripheral neuropathy"), ("gabapentin",), ("nerve conduction study",)),
        Concept("G89.29", CHRONIC, ("chronic pain", "other chronic pain"), ("acetaminophen",), ()),
        # --- dermatology
        Concept("L20.9", CHRONIC, ("atopic dermatitis", "eczema"), ("triamcinolone cream", "dupilumab"), ()),
        Concept("L29.9", ACUTE, ("pruritus", "itchy skin"), ("hydroxyzine",), ()),
        Concept("L30.9", CHRONIC, ("dermatitis", "dermatitis, unspecified"), ("hydrocortisone cream",), ()),
        Concept("L40.0", CHRONIC, ("psoriasis vulgaris", "plaque psoriasis"), ("methotrexate", "ustekinumab"), ()),
        Concept("L50.9", ACUTE, ("urticaria", "hives"), ("cetirizine", "prednisone"), ()),
        Concept("L70.0", CHRONIC, ("acne vulgaris", "acne"), ("tretinoin", "doxycycline"), ()),
        Concept("L02.91", ACUTE, ("cutaneous abscess", "skin abscess"), ("trimethoprim-sulfamethoxazole",), ("soft tissue ultrasound",)),
        Concept("L03.90", ACUTE, ("cellulitis", "cellulitis, unspecified"), ("cephalexin", "clindamycin"), ()),
        Concept("L03.115", ACUTE, ("cellulitis of right lower limb", "right lower extremity cellulitis"), ("cephalexin",), ()),
        Concept("L03.116", ACUTE, ("cellulitis of left lower limb", "left lower extremity cellulitis"), ("cephalexin",), ()),
        Concept("L21.9", CHRONIC, ("seborrheic dermatitis", "dandruff"), ("ketoconazole shampoo",), ()),
        Concept("L23.9", ACUTE, ("allergic contact dermatitis", "contact dermatitis due to allergy"), ("hydrocortisone cream",), ()),
        Concept("L25.9", ACUTE, ("contact dermatitis", "unspecified contact dermatitis"), ("hydrocortisone cream",), ()),
        Concept("L57.0", CHRONIC, ("actinic keratosis", "solar keratosis"), ("fluorouracil cream",), ()),
        Concept("L60.0", ACUTE, ("ingrown nail", "ingrowing nail"), (), ()),
        Concept("L72.0", CHRONIC, ("epidermal cyst", "epidermoid cyst"), (), ("soft tissue ultrasound",)),
        Concept("L82.1", CHRONIC, ("seborrheic keratosis", "seborrheic keratosis, other"), (), ()),
        Concept("L91.0", CHRONIC, ("hypertrophic scar", "keloid scar"), (), ()),
        # --- infectious
        Concept("A04.72", ACUTE, ("Clostridium difficile enterocolitis", "C. difficile colitis", "C diff infection"), ("vancomycin", "fidaxomicin"), ("stool C. difficile toxin assay",)),
        Concept("B00.9", ACUTE, ("herpesviral infection", "herpes simplex infection"), ("acyclovir",), ()),
        Concept("B02.9", ACUTE, ("herpes zoster", "shingles", "zoster without complications"), ("valacyclovir",), ()),
        Concept("B20", CHRONIC, ("HIV disease", "human immunodeficiency virus disease"), ("biktarvy", "dolutegravir"), ("HIV viral load", "CD4 count")),
        Concept("B34.9", ACUTE, ("viral infection", "viral syndrome", "viral infection, unspecified"), (), ()),
        Concept("B35.1", CHRONIC, ("tinea unguium", "onychomycosis", "fungal nail infection"), ("terbinafine",), ("nail culture",)),
        Concept("B35.3", CHRONIC, ("tinea pedis", "athlete's foot"), ("clotrimazole cream",), ()),
        Concept("B35.4", CHRONIC, ("tinea corporis", "ringworm"), ("clotrimazole cream",), ()),
        Concept("B37.0", ACUTE, ("candidal stomatitis", "oral thrush"), ("nystatin suspension", "fluconazole"), ()),
        Concept("B37.9", ACUTE, ("candidiasis", "candidiasis, unspecified"), ("fluconazole",), ()),
        # --- eye and ENT
        Concept("H04.129", CHRONIC, ("dry eye syndrome", "dry eyes"), ("artificial tears", "cyclosporine ophthalmic emulsion"), ("slit lamp exam",)),
        Concept("H10.9", ACUTE, ("conjunctivitis", "pink eye", "unspecified conjunctivitis"), ("erythromycin ophthalmic ointment",), ()),
        Concept("H25.9", CHRONIC, ("age-related cataract", "cataract, unspecified"), (), ("slit lamp exam",)),
        Concept("H52.4", CHRONIC, ("presbyopia",), (), ("vision screening",)),
        Concept("H60.90", ACUTE, ("otitis externa", "swimmer's ear"), ("ciprofloxacin otic drops",), ()),
        Concept("H66.90", ACUTE, ("otitis media", "otitis media, unspecified"), ("amoxicillin",), ()),
        Concept("H66.91", ACUTE, ("otitis media of right ear", "right otitis media"), ("amoxicillin",), ()),
        Concept("H66.92", ACUTE, ("otitis media of left ear", "left otitis media"), ("amoxicillin",), ()),
        Concept("H66.93", ACUTE, ("bilateral otitis media", "otitis media, bilateral"), ("amoxicillin",), ()),
        Concept("H81.10", ACUTE, ("benign paroxysmal vertigo", "BPPV"), ("meclizine",), ("vestibular testing",)),
        Concept("H91.90", CHRONIC, ("hearing loss", "hearing loss, unspecified"), (), ("audiometry",)),
        Concept("H93.19", CHRONIC, ("tinnitus", "tinnitus, unspecified ear"), (), ("audiometry",)),
        # --- renal and genitourinary
        Concept("N17.9", ACUTE, ("acute kidney injury", "acute renal failure", "AKI"), (), ("BMP", "urinalysis")),
        Concept("N18.1", CHRONIC, ("CKD stage 1", "chronic kidney disease stage 1"), (), ("BMP", "urinalysis")),
        Concept("N18.2", CHRONIC, ("CKD stage 2", "chronic kidney disease stage 2", "CKD 2"), (), ("BMP", "urinalysis")),
        Concept("N18.5", CHRONIC, ("CKD stage 5", "chronic kidney disease stage 5", "CKD 5"), (), ("BMP", "renal ultrasound")),
        Concept("N18.6", CHRONIC, ("end stage renal disease", "ESRD"), ("epoetin alfa",), ("dialysis adequacy labs",)),
        Concept("N18.9", CHRONIC, ("chronic kidney disease", "CKD, unspecified"), (), ("BMP", "urinalysis")),
        Concept("N20.0", ACUTE, ("kidney stone", "nephrolithiasis", "calculus of kidney"), ("tamsulosin",), ("CT abdomen", "urinalysis")),
        Concept("N30.00", ACUTE, ("acute cystitis", "acute cystitis without hematuria"), ("nitrofurantoin",), ("urinalysis", "urine culture")),
        Concept("N32.81", CHRONIC, ("overactive bladder", "OAB"), ("mirabegron", "oxybutynin"), ("urinalysis",)),
        Concept("N40.0", CHRONIC, ("benign prostatic hyperplasia without lower urinary tract symptoms", "BPH without LUTS"), ("tamsulosin",), ("PSA",)),
        Concept("N40.1", CHRONIC, ("benign prostatic hyperplasia with lower urinary tract symptoms", "BPH with LUTS"), ("tamsulosin", "finasteride"), ("PSA",)),
        Concept("N52.9", CHRONIC, ("erectile dysfunction", "ED, unspecified"), ("sildenafil", "tadalafil"), ("testosterone level",)),
        Concept("N76.0", ACUTE, ("acute vaginitis", "vaginitis"), ("metronidazole",), ("wet mount",)),
        Concept("N80.9", CHRONIC, ("endometriosis", "endometriosis, unspecified"), ("combined oral contraceptive", "leuprolide"), ("pelvic ultrasound",)),
        Concept("N83.209", CHRONIC, ("ovarian cyst, unspecified side", "unspecified ovarian cyst"), (), ("pelvic ultrasound",)),
        Concept("N91.2", CHRONIC, ("amenorrhea", "amenorrhea, unspecified"), (), ("pregnancy test", "FSH level")),
        Concept("N92.6", CHRONIC, ("irregular menstruation", "irregular periods"), ("combined oral contraceptive",), ("pelvic ultrasound",)),
        Concept("N93.9", CHRONIC, ("abnormal uterine bleeding", "abnormal uterine and vaginal bleeding"), (), ("pelvic ultrasound", "endometrial biopsy")),
        Concept("N95.1", CHRONIC, ("menopausal and female climacteric states", "menopause", "menopausal symptoms"), ("estradiol", "venlafaxine"), ("FSH level",)),
        Concept("D25.9", CHRONIC, ("uterine fibroids", "leiomyoma of uterus"), (), ("pelvic ultrasound",)),
        # --- signs and symptoms
        Concept("R00.0", ACUTE, ("tachycardia", "tachycardia, unspecified"), (), ("ECG",)),
        Concept("R00.1", ACUTE, ("bradycardia", "bradycardia, unspecified"), (), ("ECG",)),
        Concept("R00.2", ACUTE, ("palpitations",), (), ("ECG", "Holter monitor")),
        Concept("R03.0", ACUTE, ("elevated blood pressure reading without hypertension", "elevated BP reading"), (), ()),
        Concept("R06.02", ACUTE, ("shortness of breath", "dyspnea"), (), ("chest x-ray", "pulse oximetry")),
        Concept("R06.2", ACUTE, ("wheezing",), ("albuterol inhaler",), ("pulse oximetry",)),
        Concept("R09.02", ACUTE, ("hypoxemia", "low oxygen saturation"), (), ("pulse oximetry", "ABG")),
        Concept("R09.81", ACUTE, ("nasal congestion",), ("saline nasal spray",), ()),
        Concept("R10.9", ACUTE, ("abdominal pain", "abdominal pain, unspecified"), (), ("abdominal ultrasound",)),
        Concept("R11.2", ACUTE, ("nausea with vomiting", "nausea and vomiting"), ("ondansetron",), ()),
        Concept("R12", ACUTE, ("heartburn",), ("omeprazole",), ()),
        Concept("R19.7", ACUTE, ("diarrhea", "diarrhea, unspecified"), (), ("stool studies",)),
        Concept("R30.0", ACUTE, ("dysuria",), (), ("urinalysis",)),
        Concept("R42", ACUTE, ("dizziness", "dizziness and giddiness"), ("meclizine",), ("orthostatic vitals",)),
        Concept("R50.9", ACUTE, ("fever", "fever, unspecified"), (), ("CBC",)),
        Concept("R53.1", ACUTE, ("weakness", "generalized weakness"), (), ("BMP",)),
        Concept("R53.83", ACUTE, ("fatigue", "other fatigue"), (), ("CBC", "TSH")),
        Concept("R55", ACUTE, ("syncope", "syncope and collapse"), (), ("ECG",)),
        Concept("R60.9", ACUTE, ("edema", "edema, unspecified"), ("furosemide",), ("BMP",)),
        Concept("R63.4", ACUTE, ("abnormal weight loss", "unintentional weight loss"), (), ("CBC", "TSH")),
        Concept("R73.9", CHRONIC, ("hyperglycemia", "hyperglycemia, unspecified"), (), ("A1c",)),
        Concept("R94.31", ACUTE, ("abnormal electrocardiogram", "abnormal ECG"), (), ("echocardiogram",)),
        Concept("R97.20", CHRONIC, ("elevated prostate specific antigen", "elevated PSA"), (), ("PSA",)),
    ]
}

# Concepts that are never an "assessment" line on their own.
STATUS_CONCEPTS = {"Z79.4", "Z79.84", "Z00.00", "Z23"}

ORAL_DIABETES = {"E11.9", "E11.65", "E11.21", "E11.29", "E11.40", "E11.42", "E11.319", "E13.9", "E09.9"}
INSULIN_DIABETES = {"E10.9", "E10.65"}
DIABETES_FAMILY = ORAL_DIABETES | INSULIN_DIABETES | {"R73.03", "R73.9"}

# The label space the neural model predicts.
CONCEPT_LABELS: list[str] = sorted(set(CONCEPTS) | STATUS_CONCEPTS)

SPECIALTIES: dict[str, list[str]] = {
    "Primary care": [
        "E11.9", "E11.65", "E11.21", "E11.29", "E11.40", "E11.42", "E11.319", "E10.9", "R73.03", "E78.5",
        "E78.00", "E78.1", "E78.2", "E78.41", "E66.9", "E66.01", "E66.3", "E03.9", "E04.1", "E04.9",
        "E05.90", "E06.3", "E55.9", "E53.8", "E87.1", "E87.5", "E87.6", "E86.0", "D50.9", "D64.9",
        "D51.9", "D69.6", "I10", "K21.9", "J06.9", "N39.0", "M54.50", "F32.A", "F33.1", "F41.1",
        "F41.0", "F41.9", "F43.20", "F43.10", "F17.210", "R51.9", "N18.31", "N18.32", "N18.30", "N18.1",
        "N18.2", "N18.9", "G47.33", "G47.00", "J30.9", "J31.0", "J32.9", "R05.9", "R10.9", "R11.2",
        "R12", "R19.7", "R30.0", "R42", "R50.9", "R53.1", "R53.83", "R55", "R63.4", "R73.9",
        "L20.9", "L30.9", "L21.9", "L40.0", "L57.0", "L72.0", "L82.1", "L91.0", "B35.1", "B35.3",
        "B35.4", "B37.0", "H04.129", "H25.9", "H52.4", "N32.81", "N40.0", "N40.1", "N52.9", "N95.1",
        "N92.6", "N91.2", "N93.9", "N80.9", "N83.209", "D25.9", "M10.9", "M06.9", "M81.0", "M15.0",
        "M54.2", "M79.10", "G43.909", "G44.209", "G45.9", "G56.00", "G56.01", "G56.02", "G62.9", "F31.9",
        "F31.81", "F40.10", "F42.9", "F45.1", "F10.10", "F10.20", "F11.20", "F12.20", "L29.9", "L23.9",
        "L25.9", "L60.0", "F20.9", "F03.90", "G31.84", "N76.0", "R97.20", "R94.31", "B20", "G20.A1",
        "G25.81", "G40.909", "K22.70", "K25.9", "K27.9", "K29.70", "K50.90", "K51.90", "K57.30",
        "K75.81", "K76.0", "K80.10", "K80.20",
    ],
    "Cardiology": [
        "I10", "I50.9", "I50.22", "I50.32", "I50.42", "I48.91", "I48.0", "I48.11", "I25.10", "I25.2",
        "I25.5", "I20.9", "I20.0", "E78.5", "E78.00", "E78.1", "E78.2", "E78.41", "R07.9", "N18.30",
        "N18.4", "E11.9", "F17.210", "I73.9", "I70.209", "I65.21", "I15.9", "I16.0", "I16.1", "I49.9",
        "I82.401", "I82.402", "I82.409", "I26.99", "I83.90", "I87.2", "R00.0", "R00.1", "R00.2",
        "R94.31", "R06.02", "R42", "R55", "R09.02", "R60.9", "G47.33",
    ],
    "Endocrinology": [
        "E11.9", "E11.65", "E11.21", "E11.29", "E11.40", "E11.42", "E11.319", "E10.9", "E10.65",
        "E13.9", "E09.9", "R73.03", "E03.9", "E04.1", "E04.9", "E05.90", "E06.3", "E66.9", "E66.01",
        "E66.3", "E78.5", "E78.00", "E78.1", "E78.2", "E78.41", "E55.9", "E53.8", "E87.1", "E87.5",
        "E87.6", "E28.2", "E21.0", "E27.40", "N18.31", "N18.32", "N18.4", "N18.5", "N18.6", "I10",
        "R73.9", "R63.4", "R53.83", "D50.9", "D51.9",
    ],
    "Behavioral health": [
        "F32.A", "F33.1", "F41.1", "F41.0", "F41.9", "F40.10", "F42.9", "F45.1", "F43.10", "F43.20",
        "F90.9", "F17.210", "F10.10", "F10.20", "F11.20", "F12.20", "F31.9", "F31.81", "F20.9", "F03.90",
        "G47.33", "G47.00", "G31.84", "G30.9", "G43.709", "G43.909", "G44.209", "G89.29",
    ],
    "Pulmonology": [
        "J45.909", "J45.20", "J45.30", "J45.40", "J45.50", "J45.901", "J44.9", "J44.0", "J44.1", "J42",
        "J43.9", "J40", "J47.9", "J84.10", "G47.33", "R05.9", "F17.210", "E66.9", "E66.01", "K21.9",
        "J30.9", "J31.0", "J32.9", "J00", "J01.00", "J01.90", "J02.9", "J03.90", "J04.0", "J12.9",
        "J18.9", "J20.9", "J22", "J35.01", "R06.02", "R09.02", "R06.2", "R50.9", "R53.1", "R60.9",
    ],
    "Orthopedics": [
        "M17.11", "M17.12", "M17.0", "M17.10", "M25.561", "M25.562", "M54.50", "E66.9",
        "M16.0", "M16.10", "M16.11", "M16.12", "M18.0", "M19.011", "M19.012", "M25.511", "M25.512",
        "M25.519", "M25.531", "M25.532", "M25.551", "M25.552", "M25.571", "M25.572", "M47.816", "M48.061",
        "M51.26", "M54.2", "M54.12", "M54.16", "M75.40", "M75.41", "M75.42", "M75.100", "M75.101",
        "M77.11", "M77.12", "M79.10", "M81.0", "M10.9", "M06.9", "M15.0", "G56.00", "G56.01", "G56.02",
        "G62.9", "G89.29",
    ],
    "Urgent care": [
        "J06.9", "N39.0", "R05.9", "R07.9", "R51.9", "M54.50", "M25.561", "M25.562", "J45.909",
        "J00", "J01.00", "J01.90", "J02.9", "J03.90", "J04.0", "J12.9", "J18.9", "J20.9", "J22", "J40",
        "J44.0", "J44.1", "J45.901", "R00.0", "R00.1", "R00.2", "R03.0", "R06.02", "R06.2", "R09.02",
        "R09.81", "R10.9", "R11.2", "R12", "R19.7", "R30.0", "R42", "R50.9", "R53.1", "R53.83", "R55",
        "R60.9", "R63.4", "R73.9", "R94.31", "R97.20", "L29.9", "L50.9", "L02.91", "L03.90", "L03.115",
        "L03.116", "L60.0", "B00.9", "B02.9", "B34.9", "B37.0", "B37.9", "A04.72", "H10.9", "H60.90",
        "H66.90", "H66.91", "H66.92", "H66.93", "H81.10", "H91.90", "H93.19", "N17.9", "N20.0",
        "N30.00", "N76.0", "M25.511", "M25.512", "M25.519", "M25.531", "M25.532", "M25.551", "M25.552",
        "M25.571", "M25.572", "M54.2", "M54.12", "M54.16", "M79.10", "M10.9", "M77.11", "M77.12",
        "K52.9", "K57.32", "K59.00", "K59.1", "K64.9", "K81.9", "K85.90", "K30", "K58.0", "K58.9",
        "G44.209", "G45.9", "G43.909", "F41.0", "H04.129", "L70.0", "L20.9", "B35.1", "B35.3", "B35.4",
    ],
}
SPECIALTY_WEIGHTS = [0.24, 0.13, 0.13, 0.12, 0.10, 0.12, 0.16]

# Groups where at most one member may be active in the same note.
EXCLUSIVE_GROUPS = [
    {"E11.9", "E11.65", "E11.21", "E11.29", "E11.40", "E11.42", "E11.319", "E10.9", "E10.65", "E13.9",
     "E09.9", "R73.03", "R73.9"},
    {"N18.30", "N18.31", "N18.32", "N18.4", "N18.5", "N18.6", "N18.1", "N18.2", "N18.9", "N17.9"},
    {"M17.11", "M17.12", "M17.0", "M17.10"},
    {"M16.0", "M16.10", "M16.11", "M16.12"},
    {"M19.011", "M19.012"},
    {"M25.511", "M25.512", "M25.519"},
    {"M25.551", "M25.552"},
    {"M75.40", "M75.41", "M75.42"},
    {"M75.100", "M75.101"},
    {"F32.A", "F33.1"},
    {"I10", "I15.9", "I16.0", "I16.1"},
    {"I50.9", "I50.22", "I50.32", "I50.42"},
    {"I48.91", "I48.0", "I48.11"},
    {"E78.5", "E78.00", "E78.1", "E78.2", "E78.41"},
    {"E66.9", "E66.01", "E66.3"},
    {"E03.9", "E05.90", "E06.3", "E04.1", "E04.9"},
    {"I25.10", "I25.2", "I25.5", "I20.9", "I20.0"},
    {"J45.909", "J45.20", "J45.30", "J45.40", "J45.50", "J45.901"},
    {"J44.9", "J44.0", "J44.1", "J42", "J43.9", "J40"},
    {"J00", "J01.00", "J01.90", "J02.9", "J03.90", "J04.0", "J06.9", "J12.9", "J18.9", "J20.9", "J22",
     "J30.9", "J31.0", "J32.9", "J35.01"},
    {"K50.90", "K51.90"},
    {"K80.10", "K80.20", "K81.9"},
    {"K25.9", "K27.9", "K30"},
    {"K58.0", "K58.9"},
    {"K59.00", "K59.1"},
    {"K75.81", "K76.0"},
    {"M10.9", "M06.9", "M15.0"},
    {"F41.1", "F41.0", "F41.9"},
    {"F31.9", "F31.81"},
    {"F10.10", "F10.20"},
    {"F43.10", "F43.20"},
    {"G43.709", "G43.909", "G44.209", "R51.9"},
    {"G56.00", "G56.01", "G56.02"},
    {"D50.9", "D64.9", "D51.9"},
    {"L20.9", "L21.9", "L23.9", "L25.9", "L30.9"},
    {"L03.90", "L03.115", "L03.116"},
    {"H66.90", "H66.91", "H66.92", "H66.93"},
    {"N40.0", "N40.1"},
    {"N39.0", "N30.00"},
    {"F03.90", "G30.9"},
    {"I82.401", "I82.402", "I82.409"},
    {"E87.1", "E87.5", "E87.6", "E86.0"},
    {"F20.9"},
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
    if spec == "Endocrinology" and rng.random() < 0.03 and not (set(conds) & INSULIN_DIABETES):
        conds = [c for c in conds if c not in DIABETES_FAMILY] + ["E11.9", "E10.9"]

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
    has_oral_diabetes = bool(ORAL_DIABETES & concepts)
    if has_oral_diabetes:
        if rng.random() < 0.7:
            meds.append("metformin 1000 mg twice daily")
            concepts.add("Z79.84")
        if rng.random() < 0.35:
            meds.append("insulin glargine 20 units nightly")
            concepts.add("Z79.4")
    if concepts & INSULIN_DIABETES:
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

    # BMI: weight-diagnosis patients get a matching adult BMI band; others are usually
    # lower but sometimes >= 30 without a diagnosis (a trap the BMI rule must not code).
    if "E66.01" in concepts:
        bmi = round(rng.uniform(40.0, 44.9), 1)
    elif "E66.3" in concepts:
        bmi = round(rng.uniform(25.0, 29.9), 1)
    elif "E66.9" in concepts:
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
