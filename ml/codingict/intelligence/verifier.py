"""Independent verification of the LLM second opinion's objections.

The LLM must not be the only check on its own answer. Each objection it raises ("X is unsupported", "add Y") is put
to explicit, cited rules over the note and the official code set. A rule may confirm the objection, reject it with the
reason, or leave it unresolved. Unresolved means a person decides; the verifier never guesses.

Rules (each one narrow, with its source):
  V1 code set     A suggested code that is not a valid, billable code on the date of service is rejected.
                  Source: the ICD-10-CM edition for that date (codeset.check).
  V2 uncertain    A suggested diagnosis the note mentions only with an uncertainty word (probable, possible,
                  suspected, rule out, likely, questionable, ...) is rejected for outpatient coding.
                  Source: ICD-10-CM Official Guidelines, Section IV.H.
  V3 insulin      An objection to Z79.4 is rejected when the note lists insulin among current medications and a
                  type 2 diabetes code (E11) is on the claim; it is confirmed when only type 1 (E10) is coded.
                  Source: Official Guidelines I.C.4.a.3 (Z79.4 with type 2 on insulin; not with type 1).
  V4 as written   A suggestion to replace a proposed code with a sibling in the same category is rejected when the
                  note states the proposed code's own description word for word ("other diabetic kidney
                  complication" for E11.29). Source: code to the documented condition; the coder may not infer more.
  V5 not documented  A suggestion to add a code whose required condition (heart failure for I11/I13/I50,
                  hypertension for I10/I12, CKD for N18, ...) the note never mentions in any form is rejected.
                  Source: codes describe documented conditions; a condition absent from the record cannot be coded.
  V6 as written    An objection that a proposed code is unsupported is rejected when the note states that code's
                  own description word for word (the whole title without "unspecified", or the distinctive part of
                  a combination code), in a statement that is not denied, uncertain, history or about the family.
                  The title is read by the code set's own conventions: words it prints in square brackets
                  (synonyms) or in parentheses (words that may be present or absent) need not be written.
                  Source: Official Guidelines I.A.7. A partial match stays with a coder.
Anything else is unresolved. E/M disagreements are always unresolved. V2 is an outpatient rule; the coding flow
is outpatient professional coding, and inpatient coding would need its own rule (Guidelines II.H).
"""
from __future__ import annotations

import re

from ..codes import ICD10
from ..safety import span_context

UNCERTAIN = r"(probable|probably|possible|possibly|suspected|suspect|rule out|r/o|likely|questionable|query|consistent with|compatible with|concern for|cannot exclude)"
_SYNONYMS = {  # plain-language forms a note uses for a few catalogue terms
    "hypertension": ["hypertension", "high blood pressure", "elevated blood pressure", "htn"],
    "hyperlipidemia": ["hyperlipidemia", "high cholesterol", "dyslipidemia"],
    "hypercholesterolemia": ["hypercholesterolemia", "high cholesterol"],
    "obesity": ["obesity", "obese"],
    "anemia": ["anemia", "anaemia"],
    "depression": ["depression", "depressive"],
}
_STOP = {"type", "with", "without", "other", "unspecified", "and", "of", "the", "due", "to", "in", "or", "mellitus",
         "primary", "essential", "current", "long", "term", "use", "chronic", "acute", "disease", "disorder", "stage"}


def _terms(code: str) -> list[str]:
    """Words a note would use for this code's condition, from its catalogue title."""
    t = ICD10.get(code)
    if not t:
        return []
    words = [w for w in re.findall(r"[a-z]+", t.title.lower()) if w not in _STOP and len(w) > 3]
    out = []
    for w in words:
        out += _SYNONYMS.get(w, [w])
    return out


def _mentions(note: str, term: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(r"\b" + re.escape(term) + r"\b", note, re.I)]


def _uncertain_only(note: str, terms: list[str]) -> tuple[bool, str]:
    """True when every mention of the condition carries an uncertainty word in the same clause."""
    hits = [(t, s) for t in terms for s in _mentions(note, t)]
    if not hits:
        return False, ""
    for t, (a, b) in hits:
        start = max(note.rfind(".", 0, a), note.rfind("\n", 0, a), note.rfind(";", 0, a)) + 1
        clause = note[start:b + 40]
        if not re.search(r"\b" + UNCERTAIN + r"\b", clause[: (a - start) + len(t) + 20], re.I):
            return False, ""
    t, (a, b) = hits[0]
    return True, note[max(0, a - 40):b + 10].strip()


def _medication_section(note: str) -> str:
    m = re.search(r"(medications?|current meds?|rx)\s*:\s*(.+?)(\n[A-Z][A-Z /]{3,}:|\Z)", note, re.I | re.S)
    return m.group(2) if m else ""


def _verdict(objection: str, code: str, outcome: str, rule: str | None, reason: str, quote: str = "") -> dict:
    return {"objection": objection, "code": code, "outcome": outcome, "rule": rule, "reason": reason, "quote": quote}




_CODE_RE = r"[A-TV-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,4})?"
_HEDGE = r"\b(NOT|NO|INSTEAD|RATHER|REMOVE|REPLACE|CONSIDER|SHOULD|THAN|BUT|OR|UNNECESSARY|NEEDED|ALLOWED)\b"


def _one_code(item: str) -> str | None:
    """The single ICD-10-CM code an objection names. Accepted: the bare code, or the code followed by its title
    ("I10: ESSENTIAL (PRIMARY) HYPERTENSION"). Refused (None): free text with no code, several codes, or wording that
    may change its meaning ("instead", "consider", "not", "should", ...). A refused item is never decided by a rule."""
    text = str(item or "").strip().upper()
    if re.fullmatch(_CODE_RE, text):
        return text
    m = re.fullmatch(r"(" + _CODE_RE + r")\s*[:\-\u2013(]\s*(.+?)\)?", text)
    if m and len(re.findall(r"\b" + _CODE_RE + r"\b", text)) == 1 and not re.search(_HEDGE, m.group(2)):
        return m.group(1)
    return None


# V5: a suggested code that requires a condition the note never mentions in any form. Narrow and explicit: each
# family lists the words a note must contain for the code to be possible at all.
_HF = ("heart failure", ["heart failure", "hf", "chf", "hfref", "hfpef", "cardiac failure"])
_HTN = ("hypertension", ["hypertension", "htn", "high blood pressure", "elevated blood pressure"])
REQUIRES_ALL = {"I11": [_HTN, _HF], "I13": [_HTN, _HF]}  # each listed condition must be mentioned
REQUIRES = {
    "I11": _HF,
    "I13": _HF,
    "I50": ("heart failure", ["heart failure", "hf", "chf", "hfref", "hfpef", "cardiac failure"]),
    "I10": ("hypertension", ["hypertension", "htn", "high blood pressure", "elevated blood pressure"]),
    "I12": ("hypertension", ["hypertension", "htn", "high blood pressure", "elevated blood pressure"]),
    "N18": ("chronic kidney disease", ["chronic kidney", "ckd", "renal failure", "kidney disease", "esrd"]),
    "I48": ("atrial fibrillation", ["atrial fibrillation", "afib", "a-fib", "a fib", "af "]),
    "J44": ("COPD", ["copd", "chronic obstructive", "emphysema", "chronic bronchitis"]),
}


def _never_mentioned(note: str, code: str) -> str | None:
    low = " " + note.lower() + " "
    for name, words in REQUIRES_ALL.get(code[:3]) or ([REQUIRES[code[:3]]] if code[:3] in REQUIRES else []):
        if not any(re.search(r"\b" + re.escape(w.strip()) + r"\b", low) for w in words):
            return name
    return None


# The code set's own conventions for a title (ICD-10-CM Official Guidelines, Section I.A.7): square brackets enclose
# synonyms and alternative wording, and parentheses enclose words that may be present or absent in the statement of
# a disease without affecting the code (nonessential modifiers). So a note that says "chronic systolic heart
# failure" states "Chronic systolic (congestive) heart failure" as written, and "abnormal electrocardiogram" states
# "Abnormal electrocardiogram [ECG] [EKG]". Only a group that stands as words of its own is optional. Where the
# parentheses are part of a word ("Lipoprotein(a)", "(osteo)arthritis") the title must be met as it is printed.
_OPTIONAL_WORDS = re.compile(r"(?<=\s)[\[(]([^\])]+)[\])](?=[\s,]|$)")


def _title_pattern(title: str) -> tuple[str, int]:
    """A pattern that meets `title` with each optional group of words present or absent, and the number of words
    that must be there in any case."""
    pattern, needed, at = "", "", 0
    for m in _OPTIONAL_WORDS.finditer(title):
        before = title[at:m.start()].rstrip()
        pattern += re.escape(before) + r"(?:\s+[\[(]?" + re.escape(m.group(1)) + r"[\])]?)?"
        needed += before
        at = m.end()
    pattern += re.escape(title[at:])
    needed += title[at:]
    return pattern.replace(r"\ ", r"\s+"), len(needed.split())


def _documented_as_written(note: str, code: str) -> str:
    """The note states this code's own description word for word: the whole title (without "unspecified", and with
    the title's bracketed or parenthesised words present or absent), or the distinctive part after "with" of a
    combination code. Returns the matched text, or "" when it does not."""
    if code not in ICD10:
        return ""
    title = ICD10[code].title.lower()
    whole = re.sub(r",?\s*unspecified\b", "", title).strip(" ,")
    pattern, needed = _title_pattern(whole)
    if needed >= 2:
        said = _stated(note, r"(?<!\w)" + pattern + r"(?!\w)")
        if said:
            return said
    tail = _distinctive(code)
    return _stated(note, re.escape(tail)) if tail else ""


def _stated(note: str, pattern: str) -> str:
    """The first place the note says this as a statement of its own: not denied, not uncertain, not history and not
    about the family. "" when every place it is written is one of those ("Denies shortness of breath" does not
    state shortness of breath)."""
    for m in re.finditer(pattern, note, re.I):
        if span_context(note, m.start(), m.end(), own_words=False)["status"] == "affirmed":
            return re.sub(r"\s+", " ", m.group(0))
    return ""


def verify(note: str, proposed: list[str], llm: dict, date_of_service: str | None = None) -> dict:
    """Check each objection in an LLM verdict. Returns per-objection outcomes and whether any objection still stands."""
    proposed = [c.upper() for c in proposed]
    out: list[dict] = []
    for kind in ("unsupported_codes", "missing_codes"):
        clean = []
        for item in llm.get(kind) or []:
            code = _one_code(item)
            if code:
                clean.append(code)
            else:
                out.append(_verdict("unsupported" if kind == "unsupported_codes" else "missing", str(item)[:120],
                                    "unresolved", None, "the second opinion did not name one code; a coder reads it"))
        llm = {**llm, kind: clean}
    for code in llm.get("unsupported_codes") or []:
        if code == "Z79.4":
            meds = _medication_section(note)
            if re.search(r"\binsulin\b", meds, re.I) and any(c.startswith("E11") for c in proposed):
                q = re.search(r"[^;\n]*\binsulin\b[^;\n]*", meds, re.I).group(0).strip()
                out.append(_verdict("unsupported", code, "rejected", "V3",
                                    "Insulin is a current medication and type 2 diabetes is coded (Guidelines I.C.4.a.3)", q))
                continue
            if any(c.startswith("E10") for c in proposed) and not any(c.startswith("E11") for c in proposed):
                out.append(_verdict("unsupported", code, "confirmed", "V3", "Z79.4 is not coded with type 1 diabetes"))
                continue
        written = _documented_as_written(note, code) if code in proposed else ""
        if written:
            out.append(_verdict("unsupported", code, "rejected", "V6",
                                f"The note states {code}'s description as written ({ICD10[code].title.lower()})",
                                written))
            continue
        out.append(_verdict("unsupported", code, "unresolved", None, "no rule decides this objection; a coder will"))
    for code in llm.get("missing_codes") or []:
        if date_of_service:
            from ..codeset import check
            v = check(code, date_of_service)
            if v.get("valid") is False:
                out.append(_verdict("missing", code, "rejected", "V1",
                                    f"{code} is not a valid billable code on {date_of_service} ({v.get('edition')})"))
                continue
        terms = _terms(code)
        unc, quote = _uncertain_only(note, terms) if terms else (False, "")
        if unc:
            out.append(_verdict("missing", code, "rejected", "V2",
                                "The note states this condition only as uncertain; outpatient coding does not code "
                                "uncertain diagnoses (Guidelines IV.H)", quote))
            continue
        missing_condition = _never_mentioned(note, code)
        if missing_condition:
            out.append(_verdict("missing", code, "rejected", "V5",
                                f"{code} requires {missing_condition}, which the note does not mention anywhere"))
            continue
        siblings = [p for p in proposed if p[:3] == code[:3] and p != code]
        written = [p for p in siblings if ICD10.get(p) and _as_written(note, p)]
        if written:
            p = written[0]
            out.append(_verdict("missing", code, "rejected", "V4",
                                f"The note documents {p} as written ({ICD10[p].title.lower()}); another code in the "
                                f"same category would need documentation the note does not have", _as_written(note, p)))
            continue
        out.append(_verdict("missing", code, "unresolved", None, "no rule decides this suggestion; a coder will"))
    if llm.get("em_agree") is False:
        out.append(_verdict("em", str(llm.get("suggested_em") or ""), "unresolved", None,
                            "E/M level disagreements always go to a person"))
    standing = [o for o in out if o["outcome"] != "rejected"]
    return {"objections": out, "all_rejected": bool(out) and not standing,
            "standing": [f"{o['objection']} {o['code']}".strip() for o in standing]}


def _distinctive(code: str) -> str:
    """The part of the code's description after "with", when it is distinctive enough (>= 3 words); else ""."""
    title = ICD10[code].title.lower()
    tail = re.sub(r"^(type [12] diabetes mellitus with|.*? with) ", "", title)
    return tail if len(tail.split()) >= 3 else ""


def _as_written(note: str, code: str) -> str:
    """The phrase of the code's description that the note states, when it is distinctive enough (>= 3 words)."""
    tail = _distinctive(code)
    m = re.search(re.escape(tail), note, re.I) if tail else None
    return note[m.start():m.end()] if m else ""
