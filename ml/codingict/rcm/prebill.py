"""Before a US professional claim is sent: is it complete, and does it still say what the coded encounter says?

A claim's `issues` already list what makes it impossible to send (a missing field, an unknown payer): they are
repeated here as `fix`, so that one list says everything. `look` is what nothing forbids and a person should still
see first. Each finding says what was seen, why it matters and what to do about it.

Rules of this module:

- It changes nothing and stops nothing. No charge, code or line is ever added, and a claim with things to look at
  can still be sent: a person decides. What was open when a claim was sent is kept with the event.
- It is deterministic: the same claim, encounter and note give the same findings in the same order. Nothing is
  learned and no model is asked.
- It says what it did not look at (`not_checked`). This repository holds no procedure code list (CPT is licensed),
  so it cannot tell what a service line is for, whether a modifier is missing, or whether a service needed
  authorisation.

The check for a service the note says was done and the claim does not bill is a short list of plain patterns (a
vaccine given, an ECG done, an injection given, and a few more), tried on synthetic notes only. It asks a person to
look; it names no code. It keeps quiet about what was ordered, declined, planned, done before or done elsewhere,
and it will miss services that are worded in ways it does not know.
"""
from __future__ import annotations

import re

from ..codes import EM_LEVELS
from ..codeset import edition_for
from ..safety import HISTORY_SECTIONS, span_context

SENDABLE = ("incomplete", "ready", "rejected_999", "rejected_277")       # the states in which sending is still ahead
NOT_CHECKED = [
    "modifiers: whether one is missing (no procedure code list); those on the claim are read against the note",
    "prior authorisation: whether a service needed one (no authorisation rules are set up)",
    "medical necessity under coverage policies (LCD and NCD are not loaded)",       # replaced by what was found
]

# A service that was carried out at the visit, in the note's own words: what it was, the words that name it, and the
# words that say it was done. Each service has its own, because "applied" says a splint was put on and says nothing
# about a wound ("laceration cleaned, dressing applied"). Where the third part is None, the naming words say it
# themselves, and must stand together ("sutures placed", not "sutures removed and steri-strips placed").
# "administered" is matched loosely: typed notes get its middle letters wrong more often than any other word here.
_GIVEN = r"a\w{3,7}stered|given"
_RUN = r"performed|done|completed|obtained"
_SERVICES = [(what, re.compile(rf"\b(?:{named})\b", re.I), re.compile(rf"\b(?:{done})\b", re.I) if done else None) for what, named, done in [
    ("a vaccine was given", r"vaccin\w+|immuni[sz]ations?", _GIVEN),
    ("an injection was given", r"injection", _GIVEN + "|performed"),
    ("an ECG was done", r"ecg|ekg|electrocardiogram", _RUN),
    ("a nebuliser treatment was given", r"nebuli[sz]er(?: treatment)?", _GIVEN),
    ("a wound was repaired", r"(?:laceration|wound)(?: was)? (?:repaired|closed|sutured)|sutures?(?: were| was)? placed|"
                             r"laceration repair (?:performed|done|completed)", None),
    ("a splint was applied", r"splint(?: was)? (?:applied|placed)|(?:applied|placed) (?:an? |the )?(?:\w+ ){0,3}splint", None),
    ("ear wax was removed", r"cerumen removal|ear (?:lavage|irrigation)", _RUN),
    ("a test was run at the visit", r"rapid strep(?: test)?|urine dip(?:stick)?|fingerstick glucose|spirometry", _RUN),
]]
# Words that make a sentence about something other than a service carried out here, today. The first kind counts
# only before the word that says it was done ("No ECG performed", "should be administered"): after it, they are about
# the result or the next step ("ECG performed: no acute changes, will repeat in a year"). The second kind counts
# anywhere: another time, another place, or something handed over that is not the service itself.
_BEFORE_DONE = re.compile(
    r"\b(?:order(?:ed)?|will|plan(?:ned)?|schedul\w+|recommend\w*|advis\w+|declin\w+|refus\w+|defer\w+|offer\w+|due|"
    r"discuss\w+|consider\w*|should|to be|if|no|not|never|without)\b", re.I)
_ELSEWHERE = re.compile(
    r"\b(?:previous\w*|prior|last|ago|yesterday|history|hx|outside|elsewhere|pharmacy|home|self[- ]administ\w+|"
    r"up to date|prescri\w+|referr\w+|information|handout|instructions?|education|teach\w+|training|technique|"
    r"counsel\w+|brochure|"
    r"(?:at|in|from) (?:the |an? |another )?(?:hospital|emergency (?:room|department)|urgent care|er|ed)|"
    # A year, or a day written as a date: the note is giving a history, not what was done at this visit. A bare
    # "n/10" is left alone: in a note that is a pain score far more often than the tenth of a month.
    r"(?:19|20)\d\d|(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])/\d{2,4}|(?:0?[1-9]|1[0-2])/(?!10\b)(?:0?[1-9]|[12]\d|3[01]))\b",
    re.I)
# Sections that list what happened before this visit. (A family history section is handled with the note's context.)
_PAST_SECTIONS = HISTORY_SECTIONS | {"IMMUNIZATION HISTORY", "VACCINATION HISTORY", "SOCIAL HISTORY"}
_SENTENCE = re.compile(r"[^.;\n]+")


def _finding(fid: str, what: str, why: str, do: str, **refs) -> dict:
    return {"id": fid, "what": what, "why": why, "do": do, **({"refs": refs} if refs else {})}


def _codes(lines: list[dict]) -> list[str]:
    return [str(ln.get("code", "")).upper() for ln in lines]


def _editions(day: str, other: str) -> tuple[int, int] | None:
    """The ICD-10-CM editions in force on two days, when they are not the same one."""
    try:
        a, b = edition_for(day), edition_for(other)
    except ValueError:
        return None
    return (a, b) if a != b else None


def _against_the_encounter(c: dict, final: dict, encounter_date: str | None, settings_differ: bool) -> list[dict]:
    out = []
    coded = [d["code"] for d in final.get("icd10") or []]
    on_claim = list(c.get("diagnoses") or [])
    added = [d for d in on_claim if d not in coded]
    if added:
        out.append(_finding(
            "dx_not_coded", f"{_these(added)} on the claim {_is(added)} not among the codes the encounter was finished with.",
            "A diagnosis that the coding and its review never saw has no evidence on record behind it.",
            "Take it off the claim, or have the encounter coded again so that it is reviewed.", codes=added))
    left = [d for d in coded if d not in on_claim]
    if left:
        full = len(on_claim) >= 12
        out.append(_finding(
            "dx_left_out", f"{_these(left)} {_was(left)} coded for the encounter and {_is(left)} not on the claim.",
            "An 837P claim holds 12 diagnoses, and these did not fit." if full else
            "A coded diagnosis that is not billed can leave a service without the diagnosis that supports it.",
            "Check that the ones that matter most for the services billed are among the 12." if full else
            "Add it to the claim, or note why it is left off.", codes=left))
    em = (final.get("em") or {}).get("code")
    billed = _codes(c.get("lines") or [])
    if em and em not in billed:
        other = [b for b in billed if b in EM_LEVELS]
        if other:
            out.append(_finding(
                "visit_level_differs", f"The visit was coded as {em} and the claim bills {other[0]}.",
                "The level billed is not the one the note was coded and reviewed at.",
                f"Bill {em}, or have the encounter coded again if the level is wrong.", coded=em, billed=other[0]))
        else:
            out.append(_finding(
                "visit_not_billed", f"The visit was coded as {em} and no service line bills it.",
                "The visit itself may be going unbilled.",
                f"Add a line for {em} if the visit is billable on this claim.", coded=em))
    then = c.get("audit") or {}
    if then.get("codes") is not None and (list(then.get("codes") or []) != coded or (then.get("em") or None) != (em or None)):
        out.append(_finding(
            "encounter_recoded", "The encounter's final codes have changed since this claim was made from it.",
            "The claim was built from the earlier coding.",
            "Compare the claim with the encounter as it stands now and correct the claim.",
            then={"codes": list(then.get("codes") or []), "em": then.get("em")}, now={"codes": coded, "em": em}))
    day, coded_for = str(c.get("service_date"))[:10], str(encounter_date or "")[:10]
    if coded_for and day != coded_for:
        # Another day is worth a person's time only when something that was applied to the coding is not the same
        # on the two days. (An encounter coded with no date given is coded for the day it was coded on, so the two
        # days differ on most claims, and that alone says nothing.)
        editions = _editions(day, coded_for)
        because = ([f"the ICD-10-CM edition in force is FY{editions[0]} on the claim's date and FY{editions[1]} on the other"]
                   if editions else []) + (["your organisation's settings in force are not the same on the two days"]
                                           if settings_differ else [])
        if because:
            out.append(_finding(
                "date_differs", f"The claim's date of service is {day} and the encounter was coded for {coded_for}: "
                                f"{' and '.join(because)}.",
                "The encounter's codes were checked against what was in force on the day it was coded for.",
                "If the claim's date is right, have the encounter coded for that date; if not, correct the claim.",
                claim=day, encounter=coded_for))
    return out


def _within_the_claim(c: dict) -> list[dict]:
    out = []
    dx, lines = list(c.get("diagnoses") or []), list(c.get("lines") or [])
    pointed = {p for ln in lines for p in (ln.get("pointers") or [1]) if isinstance(p, int)}
    loose = [d for i, d in enumerate(dx, 1) if i not in pointed]
    if loose and lines:
        out.append(_finding(
            "dx_no_line", f"No service line points at {_these(loose)}.",
            "A diagnosis that supports no service on the claim does nothing for it, and a line may be missing its reason.",
            "Point the line it belongs to at it, or leave it if it is only there for the record.", codes=loose))
    seen: dict[tuple, int] = {}
    for i, ln in enumerate(lines, 1):
        key = (str(ln.get("code", "")).upper(), tuple(sorted(str(m).upper() for m in ln.get("modifiers") or [])))
        if key in seen:
            out.append(_finding(
                "line_repeated", f"Lines {seen[key]} and {i} bill {key[0]} with the same modifiers.",
                "The same service on two lines is denied as a duplicate unless a modifier or the units say why.",
                "Remove one line, or bill the units on one line.", code=key[0], lines=[seen[key], i]))
        else:
            seen[key] = i
    return out


def _duplicates(c: dict, others: list[dict]) -> list[dict]:
    member, npi, day = _member(c), _npi(c), str(c.get("service_date"))[:10]
    mine = set(_codes(c.get("lines") or []))
    if not (member and npi and mine):
        return []
    for o in sorted(others, key=lambda o: str(o.get("id"))):
        if o.get("id") == c.get("id") or str(o.get("frequency", "1")) == "8" or o.get("state") == "corrected":
            continue                      # itself, a void, or a claim that a corrected claim has replaced
        if o.get("replaces") == c.get("id") or c.get("replaces") == o.get("id"):
            continue                      # one replaces the other
        shared = sorted(mine & set(_codes(o.get("lines") or [])))
        if (_member(o), _npi(o), str(o.get("service_date"))[:10]) == (member, npi, day) and shared:
            return [_finding(
                "possible_duplicate",
                f"Claim {o.get('patient_control_number') or o.get('id')} ({o.get('state')}) bills {_these(shared)} for the same "
                "patient, provider and day.",
                "A second claim for the same service is denied as a duplicate, and sending one can look like double billing.",
                "Send only one. If this one corrects the other, send it as a corrected claim from that claim's page.",
                claim=o.get("id"), codes=shared)]
    return []


def _coverage(c: dict) -> list[dict]:
    e, day = c.get("eligibility") or None, str(c.get("service_date"))[:10]
    if not e:
        return [_finding("eligibility_not_checked", "The payer has not been asked whether this patient was covered.",
                         "A claim for a patient who was not covered on the day is denied.",
                         "Check eligibility from this page before sending.")]
    if e.get("status") == "inactive":
        return [_finding("eligibility_inactive", f"The payer answered that coverage was not active on {e.get('on') or day}.",
                         "The claim will be denied as it stands.",
                         "Confirm the member ID and the payer with the patient, or bill the patient.")]
    if e.get("status") != "active":
        return [_finding("eligibility_unknown", "The payer's answer did not confirm coverage (member not found, or no clear answer).",
                         "Coverage on the day is not established.", "Check the member ID and ask again.")]
    if e.get("on") and str(e["on"])[:10] != day:
        return [_finding("eligibility_other_date", f"Coverage was confirmed for {str(e['on'])[:10]}, not for the date of service ({day}).",
                         "Coverage can start or end between the two days.", "Check eligibility again for the date of service.",
                         checked_for=str(e["on"])[:10])]
    return []


def _medicare(c: dict) -> bool:
    import os
    if os.environ.get("CODINGICT_COVERAGE_PAYERS", "").strip().lower() == "all":
        return True
    payer = c.get("payer") or {}
    return "medicare" in f"{payer.get('name') or ''} {payer.get('id') or ''}".lower()


def _medical_necessity(c: dict) -> tuple[list[dict], str | None]:
    """Service lines with none of the covered diagnoses a Medicare coverage policy lists for them (coverage.py).
    Returns the findings, and what was not checked and why (None when it was checked)."""
    from .. import coverage
    rels = coverage.releases()
    if not rels:
        return [], "medical necessity under coverage policies (no LCD or NCD tables are loaded)"
    if not _medicare(c):
        return [], "medical necessity under coverage policies (they are Medicare's; this claim's payer is not Medicare)"
    dx = [str(d).upper() for d in c.get("diagnoses") or []]
    day = str(c.get("service_date") or "")[:10]
    out = []
    for i, ln in enumerate(c.get("lines") or [], 1):
        if "GA" in {str(m).upper() for m in ln.get("modifiers") or []}:
            continue                                  # the patient signed an ABN: the line says so
        pointed = [dx[p - 1] for p in (ln.get("pointers") or [1]) if isinstance(p, int) and 0 < p <= len(dx)]
        for rel in rels:
            for g in coverage.gaps(rel, [(str(ln.get("code", "")), pointed)], day):
                out.append(_finding(
                    "not_covered_dx", f"Line {i} ({g['procedure']}) points at no diagnosis that {g['policy']} "
                                      f"({g['title']}) lists as covering it.",
                    "Medicare denies a service its coverage policy does not support as reasonable and necessary.",
                    "Point the line at a covered diagnosis the note supports, or get an Advance Beneficiary Notice "
                    "signed and add modifier GA. Never add a diagnosis the note does not support.",
                    code=g["procedure"], policy=g["policy"], line=i, release=g["release"]))
    return out, None


def services_done(note: str) -> list[dict]:
    """Services the note says were carried out at this visit: [{what, note}] with the note's own words, at most one
    for each kind. A sentence counts when it names the service and says it was done, says nothing that puts it
    elsewhere or at another time (a year or a date included), is not negated, historical, uncertain or about the
    family, and does not sit in a section that lists what happened before the visit.

    It errs towards saying nothing: a sentence that also mentions an earlier time ("ECG performed, unchanged from
    prior") is left out although the service was done."""
    found, kinds = [], set()
    for m in _SENTENCE.finditer(note or ""):
        sentence = m.group(0)
        if _ELSEWHERE.search(sentence):
            continue
        for what, named, done in _SERVICES:
            hit = named.search(sentence)
            if not hit or what in kinds:
                continue
            said = list(done.finditer(sentence)) if done else [hit]
            if not said or _BEFORE_DONE.search(sentence[:said[-1].start()]):
                continue
            start = m.start() + hit.start()
            context = span_context(note, start, start + len(hit.group(0)))
            if context["status"] != "affirmed" or context["section"].upper() in _PAST_SECTIONS:
                continue
            kinds.add(what)
            found.append({"what": what, "note": " ".join(sentence.split()).lstrip("0123456789. )")[:80]})
    return found


# Modifiers on the claim, read against the note. Nothing here adds or suggests a modifier: that could raise what is paid
# without support. It only asks a person to look where a modifier on the claim says what the note does not.
_SIDES = {"LT": "left", "RT": "right", "50": "bilateral"}
_SIDE_WORDS = {"left": re.compile(r"\b(?:left|lt\.?|l\.)(?=\s|$|[,;:])", re.I),
               "right": re.compile(r"\b(?:right|rt\.?|r\.)(?=\s|$|[,;:])", re.I),
               "bilateral": re.compile(r"\b(?:bilateral(?:ly)?|both (?:knees|eyes|ears|hands|feet|sides|legs|arms|shoulders|hips))\b", re.I)}
_DISTINCT = re.compile(r"\b(?:separate|different|distinct|another|second|other)\s+(?:\w+\s+){0,2}(?:site|incision|lesion|"
                       r"organ|structure|session|encounter|visit|anatomic|location|area)s?\b|\bnot (?:part of|related to)\b", re.I)
_ABN = re.compile(r"\b(?:ABN|advance beneficiary notice|waiver of liability)\b", re.I)
_DISTINCT_MODS = {"59", "XS", "XE", "XP", "XU"}


def _modifiers(c: dict, note: str | None) -> list[dict]:
    lines = list(c.get("lines") or [])
    out = []
    others = [ln for ln in lines if str(ln.get("code", "")).upper() not in EM_LEVELS]
    for i, ln in enumerate(lines, 1):
        code = str(ln.get("code", "")).upper()
        mods = {str(m).upper() for m in ln.get("modifiers") or []}
        if "25" in mods and code in EM_LEVELS and not others:
            out.append(_finding("mod25_alone", f"Line {i} ({code}) carries modifier 25, and the claim bills no other service.",
                                "Modifier 25 says the visit was separate from a procedure done the same day; with no "
                                "procedure on the claim it says something the claim does not show.",
                                "Remove modifier 25, or add the procedure line it was for if the note supports it.",
                                code=code, line=i))
        if not note:
            continue
        for mod, side in _SIDES.items():
            if mod not in mods:
                continue
            said = {k for k, rx in _SIDE_WORDS.items() if rx.search(note)}
            if side not in said and not (side == "bilateral" and {"left", "right"} <= said):
                other = sorted(said - {side})
                out.append(_finding(
                    "mod_side_not_in_note", f"Line {i} ({code}) is billed with {mod} ({side}), and the note "
                                           + (f"says only {', '.join(other)}." if other else "names no side."),
                    "A side on the claim that the note does not state is denied on review, or bills the wrong side.",
                    "Check the side in the note; correct the modifier, or ask the provider to document the side.",
                    code=code, line=i, modifier=mod))
        if mods & _DISTINCT_MODS and not _DISTINCT.search(note):
            mod = sorted(mods & _DISTINCT_MODS)[0]
            out.append(_finding(
                "mod_distinct_not_in_note", f"Line {i} ({code}) is billed with {mod} (a distinct service), and the note "
                                           "does not describe a separate site, session or encounter.",
                "Payers audit 59 and the X modifiers often; one the note does not support is a common reason for a "
                "refund demand.", "Check that the note documents why this service was separate; if it does not, "
                "remove the modifier or ask the provider.", code=code, line=i, modifier=mod))
        if "GA" in mods and not _ABN.search(note):
            out.append(_finding(
                "mod_ga_no_abn", f"Line {i} ({code}) carries GA (a signed waiver is on file), and the note does not "
                                 "mention an Advance Beneficiary Notice.",
                "GA without a signed ABN on file leaves the patient not liable, and the provider unpaid.",
                "Make sure the signed ABN is on file, or remove GA.", code=code, line=i))
    return out


def _unbilled(c: dict, note: str | None) -> list[dict]:
    lines = c.get("lines") or []
    if not note or any(code not in EM_LEVELS for code in _codes(lines)):
        return []                         # another line is on the claim: this check cannot tell what it is for
    out = []
    for s in services_done(note):
        out.append(_finding(
            "service_not_billed", f"The note says {s['what']} at this visit, and the claim bills the visit only.",
            "A service that was carried out and documented may be going unbilled.",
            "Look at the note. Add a line only if the service was done here and is billable; this check does not add one.",
            note=s["note"]))
    return out


def check(claim: dict, *, final: dict | None = None, note: str | None = None, encounter_date: str | None = None,
          settings_differ: bool = False, others: list[dict] | None = None, others_complete: bool = True) -> dict:
    """The pre-bill report for one claim. `final` is the coded encounter's final claim (codes and visit level),
    `note` its text, `encounter_date` the day it was coded for (`settings_differ`: whether the organisation's
    settings in force on that day and on the claim's date of service are not the same), `others` the workspace's
    other claims (`others_complete`: whether those are all of them). All optional: what cannot be looked at is named
    in `not_checked`."""
    fix = _to_fix(claim)
    look, not_checked = [], list(NOT_CHECKED)
    if final:
        look += _against_the_encounter(claim, final, encounter_date, settings_differ)
    elif claim.get("encounter_id"):
        not_checked.append("whether the claim says what the coding says (the encounter it was made from has no final codes to read)")
    else:
        not_checked.append("whether the claim says what the coding says (no coded encounter is linked to this claim)")
    look += _within_the_claim(claim)
    look += _duplicates(claim, list(others or []))
    if others is None:
        not_checked.append("whether the same visit is on another claim (the other claims were not looked at)")
    elif not others_complete:
        not_checked.append("whether the same visit is on an older claim (only the newest claims were looked through)")
    look += _coverage(claim)
    necessity, why_not = _medical_necessity(claim)
    look += necessity
    if why_not:
        not_checked = [x for x in not_checked if not x.startswith("medical necessity")] + [why_not]
    else:
        not_checked = [x for x in not_checked if not x.startswith("medical necessity")]
    if not note:
        not_checked.append("services the note says were done (the note's text is not available)")
    elif any(code not in EM_LEVELS for code in _codes(claim.get("lines") or [])):
        not_checked.append("whether the other service lines are the services the note says were done (no procedure code list)")
    look += _modifiers(claim, note)
    look += _unbilled(claim, note)
    return {"fix": fix, "look": look, "not_checked": not_checked, "summary": _summary(len(fix), len(look))}


def unavailable(claim: dict) -> dict:
    """The report when the check itself could not be run: it says so, and still lists what stops the claim."""
    fix = _to_fix(claim)
    return {"fix": fix, "look": [], "failed": True, "summary": "The check could not be run on this claim.",
            "not_checked": ["anything beyond the claim's own missing fields: the check could not be run on this claim"]}


def _to_fix(claim: dict) -> list[dict]:
    return [{"id": "issue", "what": str(i)} for i in claim.get("issues") or []]


def _summary(fix: int, look: int) -> str:
    if not fix and not look:
        return "Nothing to fix and nothing to look at before sending."
    first = f"{fix} {_things(fix)} to fix before this claim can be sent." if fix else "Nothing to fix."
    return first + (f" {look} {_things(look)} to look at before sending." if look else "")


def _things(n: int) -> str:
    return "thing" if n == 1 else "things"


def _these(codes: list[str]) -> str:
    return codes[0] if len(codes) == 1 else ", ".join(codes[:-1]) + " and " + codes[-1]


def _is(codes: list[str]) -> str:
    return "is" if len(codes) == 1 else "are"


def _was(codes: list[str]) -> str:
    return "was" if len(codes) == 1 else "were"


def _member(c: dict) -> str:
    return str((c.get("subscriber") or {}).get("member_id") or "").strip().upper()


def _npi(c: dict) -> str:
    return str((c.get("billing_provider") or {}).get("npi") or "").strip()
