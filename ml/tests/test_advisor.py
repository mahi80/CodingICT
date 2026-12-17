from codingict.advisor import advise

VIEW = {"status": "pending_review", "pending": {"proposed_codes": ["E11.9"], "proposed_em": "99213"},
        "result": {"codes": [{"code": "E11.9", "title": "T2DM", "confidence": 0.4, "evidence": []}],
                   "candidates": [{"code": "I10", "title": "Hypertension", "confidence": 0.5}],
                   "assertions": [{"code": "E11.9", "status": "negated"}],
                   "em": {"code": "99213"}}}


def test_guidance_covers_path_output_and_edits():
    a = advise(VIEW)
    assert [s["state"] for s in a["journey"]["stages"]] == ["done", "done", "done", "now", "next"]
    assert "1 diagnosis code" in a["journey"]["output"]["summary"]
    titles = [r["title"] for r in a["recommendations"]]
    assert "Consider adding I10" in titles and "Verify E11.9" in titles
    assert any("may not be a current diagnosis" in t for t in titles)
    # live: coder swapped codes; advice follows the selection, not the proposal
    b = advise(VIEW, codes=["I10"], em="99214")
    t2 = [r["title"] for r in b["recommendations"]]
    assert "I10 is your addition" in t2 and "E/M differs from the proposal" in t2
    assert advise(VIEW, codes=[])["recommendations"][0]["title"] == "No diagnosis code selected"


def test_nuclei_gives_advice_for_an_encounter():
    from codingict import assistant

    class WS:
        def view(self, eid):
            return VIEW

    out = assistant.reply(WS(), "what should I check before approving enc-abc?")
    assert out["intent"] == "advise" and "What I'd check" in out["text"] and "Consider adding I10" in out["text"]
