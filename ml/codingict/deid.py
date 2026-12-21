"""Take patient details out of text before it leaves for a hosted AI model, and put them back into the answer.

What is replaced (HIPAA Safe Harbor identifiers that can be found by their shape, plus India's IDs):

- names after a label ("Patient:", "Name:", "Pt name", "Mr.", "Mrs.", "Ms.", "Dr.", "Father's name", ...)
- dates (2026-12-20, 20/12/2026, 12-20-26, 20 Dec 2026, December 20, 2026); a year on its own is kept
- phone and fax numbers, email addresses, web and IP addresses
- record, member, policy, account and claim numbers after a label, SSN, Aadhaar, PAN, ABHA
- street addresses and PIN or ZIP codes after an address label
- ages over 89 (Safe Harbor groups them as "90 or older")

Each value becomes a placeholder such as [NAME-1] or [DATE-2]; the same value gets the same placeholder throughout
one call. The model's answer is read back through `restore`, so a quote it gives from the note matches the note.

This is pattern matching, not a guarantee: a name written with no label ("seen with John today") is not found. It
lowers what leaves the deployment; it does not make a hosted model safe for real patient data without a business
associate agreement. Clinical words, codes, drug names, doses and ages up to 89 are left as they are, because the
model needs them to judge the coding.

Setting: CODINGICT_LLM_DEIDENTIFY = on | off. Default on for hosted providers (OpenRouter), off for a local
Ollama, where nothing leaves.

Names written without a label ("seen with John Carter today") are found by a small statistical name finder (spaCy's
en_core_web_sm) when it is installed; CODINGICT_LLM_DEIDENTIFY_NAMES = model | patterns (default: model when it can
be loaded). On clinical notes it takes medicines, diseases and eponyms for names ("rosuvastatin", "Barrett",
"Hashimoto thyroiditis"), and replacing those would hurt the coding, so what it finds is kept only when every word is
written like a name and none is a word of any ICD-10-CM title or a short list of clinical eponyms, and a single word
only right after a family or care word ("daughter Priya", "wife Sunita").
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from dataclasses import dataclass, field

_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
# A name word: "Sharma", "O'Neil", or all capitals ("SHARMA") when no label colon follows it ("MRN:" is no name).
_NAME_WORD = r"(?:[A-Z][a-z][a-zA-Z'\-]*|[A-Z]{2,}(?![A-Z]|\s*[:#]))"
_NAME = rf"{_NAME_WORD}(?: (?:[A-Z]\.|{_NAME_WORD})){{0,3}}"

# (kind, pattern, group holding the value). Order matters: longer and labelled shapes first.
_RULES: list[tuple[str, re.Pattern, int]] = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), 0),
    ("URL", re.compile(r"\bhttps?://[^\s\"'<>\\]*[^\s\"'<>\\.,;:)]|\bwww\.[^\s\"'<>\\]*[^\s\"'<>\\.,;:)]", re.I), 0),
    ("IP", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), 0),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), 0),
    ("ABHA", re.compile(r"\b\d{2}-\d{4}-\d{4}-\d{4}\b"), 0),
    ("AADHAAR", re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b"), 0),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), 0),
    ("ID", re.compile(r"(?i)\b(?:mrn|uhid|ip\s*no|op\s*no|medical\s+record(?:\s+(?:no|number))?|record\s*(?:no|number|#)|"
                      r"member(?:\s*id)?|policy(?:\s*(?:no|number|id))?|account(?:\s*(?:no|number))?|acct|claim\s*(?:no|number|id)|"
                      r"insurance\s*id|subscriber\s*id|abha(?:\s*(?:no|number|id))?|aadhaar(?:\s*(?:no|number))?|ssn|npi|"
                      r"health\s*id|card\s*(?:no|number))\s*[:#.]?\s*(?:no\.?\s*)?((?=[A-Z0-9\-/]*\d)[A-Z0-9][A-Z0-9\-/]{3,})"), 1),
    ("PHONE", re.compile(r"(?<![\w.])\+?91[\s-]?\d{5}[\s-]?\d{5}(?!\w|\.\d)|(?<![\w.])(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)\s?|\d{2,5}[\s.-])\d{3,4}[\s.-]?\d{3,4}(?!\w|\.\d)|"
                         r"(?<![\w.])(?:\+91[\s-]?)?[6-9]\d{9}(?!\w|\.\d)"), 0),
    ("DATE", re.compile(rf"(?i)\b(?:\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|"
                        rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\.?,?\s+\d{{2,4}}|{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{2,4}})\b"), 0),
    ("NAME", re.compile(rf"(?:(?i:\b(?:patient(?:'s)?\s+name|pt\.?\s+name|name\s+of\s+(?:the\s+)?patient|patient|name|"
                        rf"father(?:'s)?\s+name|mother(?:'s)?\s+name|husband(?:'s)?\s+name|wife(?:'s)?\s+name|guardian|"
                        rf"spouse|son\s+of|daughter\s+of|wife\s+of|s/o|d/o|w/o|c/o|attending|physician|doctor|provider|"
                        rf"referred\s+by|signed\s+by|dictated\s+by|consultant)\b)\s*[:\-]\s*|"
                        rf"\b(?:Mr|Mrs|Ms|Miss|Dr|Shri|Smt|Kumari)\.?\s+)({_NAME})"), 1),
    ("ADDRESS", re.compile(r"(?i)\b(?:(?:address|addr|residence)\s*[:\-]|(?:resides|lives)\s+at)\s*([^\n\[]{6,120}?)(?=\s{2,}|\s*$|\s*\[)", re.M), 1),
    ("ADDRESS", re.compile(r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}(?:Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Drive|Dr|Boulevard|Blvd|"
                           r"Court|Ct|Way|Place|Pl|Marg|Nagar|Colony|Sector)\b\.?"), 0),
    ("ZIP", re.compile(r"(?i)\b(?:zip(?:\s*code)?|pin(?:\s*code)?|pincode|postal\s*code)\s*[:\-]?\s*(\d{5}(?:-\d{4})?|\d{6})\b"), 1),
    ("AGE", re.compile(r"(?i)\b(9\d|1[0-2]\d)(?=[\s-]*(?:years?|yrs?|y/o|yo\b|-year))"), 1),
]
# Words that follow a label but are not names ("Patient: denies chest pain", "Name: N/A").
_NOT_NAMES = {"Denies", "Reports", "States", "Presents", "Is", "Was", "Has", "Had", "Unknown", "None", "Not", "The",
              "This", "With", "And", "Seen", "Here", "Complains", "History", "Male", "Female", "Doe"}


_RELATION = {"daughter", "son", "wife", "husband", "mother", "father", "brother", "sister", "spouse", "partner",
             "friend", "caregiver", "carer", "grandson", "granddaughter", "niece", "nephew", "aunt", "uncle", "nurse",
             "neighbour", "neighbor", "colleague", "boyfriend", "girlfriend", "fiance", "fiancee", "guardian"}
_EPONYMS = {"holter", "foley", "doppler", "barrett", "hashimoto", "crohn", "parkinson", "alzheimer", "hodgkin",
            "cushing", "addison", "graves", "raynaud", "bell", "tourette", "huntington", "sjogren", "kawasaki", "wilson",
            "paget", "reiter", "marfan", "asperger", "guillain", "barre", "lyme", "epley", "valsalva", "babinski",
            "romberg", "murphy", "mcburney", "glasgow", "apgar", "snellen", "finkelstein", "phalen", "tinel", "lachman",
            "heberden", "bouchard", "baker", "dupuytren", "osgood", "schlatter", "achilles", "colles", "bartholin",
            "meniere", "kaposi", "tietze", "wolff", "parkinson's", "crohn's", "alzheimer's", "down", "turner",
            "klinefelter", "ehlers", "danlos", "stevens", "johnson", "whipple", "zollinger", "ellison", "barlow"}
_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]+")
_NAMEISH = re.compile(r"^(?:[A-Z][a-z]+(?:['\-][A-Z]?[a-z]+)?|[A-Z]{2,})$")
_nlp = None
_vocab: set[str] | None = None


def _clinical_words() -> set[str]:
    """Every word of every ICD-10-CM title (the public-domain order files), and the eponyms above. Loaded once."""
    global _vocab
    if _vocab is None:
        words = set(_EPONYMS)
        base = Path(os.environ.get("CODINGICT_REFDATA") or Path(__file__).resolve().parents[2] / "data" / "reference")
        for f in sorted((base / "icd10cm").glob("*/icd10cm_order_*.txt"))[-1:]:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    words.update(w.lower() for w in _WORD.findall(line[16:]))
        from .codes import ICD10
        for title in ICD10.values():
            words.update(w.lower() for w in _WORD.findall(str(title)))
        _vocab = words
    return _vocab


def _model():
    """spaCy's small English model, or None when it is not installed or names are found by patterns only."""
    global _nlp
    if os.environ.get("CODINGICT_LLM_DEIDENTIFY_NAMES", "model").strip().lower() == "patterns":
        return None
    if _nlp is None:
        try:
            import spacy
            _nlp = spacy.load("en_core_web_sm", disable=["parser", "lemmatizer"])
        except Exception:  # noqa: BLE001 - not installed, or the model is missing: patterns only
            _nlp = False
    return _nlp or None


def names_found(text: str) -> list[tuple[int, int]]:
    """Spans of names the model finds that pass the filters in the module's notes."""
    nlp = _model()
    if nlp is None or not text:
        return []
    vocab, out = _clinical_words(), []
    doc = nlp(text[:100_000])
    for ent in doc.ents:
        if ent.label_ != "PERSON" or "[" in ent.text or "]" in ent.text:
            continue
        words = ent.text.split()
        if not words or not all(_NAMEISH.match(w.strip(".,")) for w in words):
            continue
        if any(w.strip(".,").lower().removesuffix("'s") in vocab for w in words):
            continue
        if len(words) == 1:
            before = doc[ent.start - 1].text.lower() if ent.start > 0 else ""
            if before not in _RELATION:
                continue
        out.append((ent.start_char, ent.end_char))
    return out


def enabled(provider: str) -> bool:
    v = os.environ.get("CODINGICT_LLM_DEIDENTIFY", "").strip().lower()
    if v in ("on", "1", "true", "yes"):
        return True
    if v in ("off", "0", "false", "no"):
        return False
    return provider in ("openrouter", "bedrock")


@dataclass
class Shield:
    """One call's replacements: value -> placeholder, and back."""
    by_value: dict[str, str] = field(default_factory=dict)       # kind + lower-cased value -> placeholder
    original: dict[str, str] = field(default_factory=dict)       # placeholder -> the value as first written
    counts: dict[str, int] = field(default_factory=dict)

    def _tag(self, kind: str, value: str) -> str:
        key = f"{kind}\x00{value.strip().lower()}"
        if key not in self.by_value:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.by_value[key] = f"[{kind}-{self.counts[kind]}]"
            self.original[self.by_value[key]] = value.strip()
        return self.by_value[key]

    def scrub(self, text: str) -> str:
        if not text:
            return text
        for kind, rx, group in _RULES:
            def repl(m: re.Match, kind=kind, group=group) -> str:
                value = m.group(group)
                if not value or "[" in value:
                    return m.group(0)
                if kind == "NAME":
                    words = value.split()
                    while words and words[-1] in _NOT_NAMES:
                        words.pop()
                    if not words or words[0] in _NOT_NAMES:
                        return m.group(0)
                    label = m.group(0)[:m.start(group) - m.start(0)].lower()
                    if len(words) == 1 and "name" not in label and not re.match(r"\s*(?:mr|mrs|ms|miss|dr|shri|smt|kumari)\b", label):
                        return m.group(0)         # "Patient: Diabetic", "Provider: Cardiology": one word after a role is no name
                    value = " ".join(words)
                start = m.start(group) - m.start(0)
                whole = m.group(0)
                return whole[:start] + self._tag(kind, value) + whole[start + len(value):]
            text = rx.sub(repl, text)
        for start, end in reversed(names_found(text)):
            text = text[:start] + self._tag("NAME", text[start:end]) + text[end:]
        return text

    def restore(self, text: str, json_text: bool = False) -> str:
        """Put the values back. `json_text`: the answer is JSON, so each value is escaped as inside a JSON string."""
        if not text or not self.original:
            return text

        def back(m: re.Match) -> str:
            v = self.original.get(m.group(0))
            if v is None:
                return m.group(0)
            return json.dumps(v)[1:-1] if json_text else v
        return re.sub(r"\[[A-Z]+-\d+\]", back, text)

    def summary(self) -> dict[str, int]:
        """How many distinct values of each kind were held back: counts only, never the values."""
        return dict(self.counts)


def scrub_messages(messages: list[dict], shield: Shield) -> list[dict]:
    """Every message except the system prompt (ours, with no patient in it) goes through the shield."""
    return [m if m.get("role") == "system" else {**m, "content": shield.scrub(str(m.get("content") or ""))}
            for m in messages]
