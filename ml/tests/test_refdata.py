from codingict import refdata

ORDER = (
    "00001 A00     0 Cholera                                                      Cholera\n"
    "00002 A000    1 Cholera due to Vibrio cholerae 01, biovar cholerae           Cholera due to Vibrio cholerae 01, biovar cholerae\n"
    "00003 E1165   1 Type 2 diabetes mellitus with hyperglycemia                  Type 2 diabetes mellitus with hyperglycemia\n"
    "garbage line\n"
)


def test_parse_and_load(tmp_path, monkeypatch):
    d = tmp_path / "icd10cm" / "2027"
    d.mkdir(parents=True)
    (d / "icd10cm_order_2027.txt").write_text(ORDER)
    monkeypatch.setattr(refdata, "ROOT", tmp_path)
    refdata.icd10cm.cache_clear()
    y, c = refdata.icd10cm()
    assert y == "2027" and set(c) == {"A00", "A00.0", "E11.65"}
    assert c["A00"]["billable"] is False and c["E11.65"]["billable"] is True
    assert refdata.is_valid("E11.65") and not refdata.is_valid("A00") and not refdata.is_valid("Z99.99")
    assert refdata.search("diabetes hyperglycemia")[0]["code"] == "E11.65"
    assert refdata.search("e11")[0]["code"] == "E11.65"
    assert refdata.status()["icd10cm"]["codes"] == 3
    refdata.icd10cm.cache_clear()


def test_nothing_fetched_yet(tmp_path, monkeypatch):
    monkeypatch.setattr(refdata, "ROOT", tmp_path)
    refdata.icd10cm.cache_clear()
    assert refdata.icd10cm() == ("", {}) and refdata.is_valid("E11.65") is None and refdata.search("x") == []
    refdata.icd10cm.cache_clear()
