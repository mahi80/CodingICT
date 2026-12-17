import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import refresh_seed  # noqa: E402


def _model(root: Path, name: str, report: dict, marker: str) -> Path:
    d = root / name
    (d / "model").mkdir(parents=True)
    (d / "model" / "marker.txt").write_text(marker)
    (d / "report.json").write_text(json.dumps(report))
    return d


def test_missing_model_is_seeded_and_marked(tmp_path):
    seed, art = tmp_path / "seed", tmp_path / "art"
    _model(seed, "demo", {"v": 2}, "new")
    refresh_seed.main(seed, art)
    d = art / "models" / "demo"
    assert (d / "model" / "marker.txt").read_text() == "new" and (d / ".seed_id").exists()


def test_copy_from_an_older_image_is_replaced_and_backed_up(tmp_path):
    seed, art = tmp_path / "seed", tmp_path / "art"
    _model(seed, "demo", {"v": 2}, "new")
    _model(art / "models", "demo", {"v": 1}, "old")          # seeded by the old entrypoint: no .seed_id
    refresh_seed.main(seed, art)
    assert (art / "models" / "demo" / "model" / "marker.txt").read_text() == "new"
    baks = list((art / "models_backup").iterdir())
    assert len(baks) == 1 and (baks[0] / "model" / "marker.txt").read_text() == "old"


def test_same_image_twice_and_other_models_change_nothing(tmp_path):
    seed, art = tmp_path / "seed", tmp_path / "art"
    _model(seed, "demo", {"v": 2}, "new")
    _model(art / "models", "mine", {"v": 9}, "mine")
    refresh_seed.main(seed, art)
    refresh_seed.main(seed, art)
    assert not (art / "models_backup").exists()
    assert (art / "models" / "mine" / "model" / "marker.txt").read_text() == "mine"


def test_next_image_with_a_new_model_replaces_again(tmp_path):
    seed, art = tmp_path / "seed", tmp_path / "art"
    _model(seed, "demo", {"v": 2}, "two")
    refresh_seed.main(seed, art)
    import shutil
    shutil.rmtree(seed)
    _model(seed, "demo", {"v": 3}, "three")
    refresh_seed.main(seed, art)
    assert (art / "models" / "demo" / "model" / "marker.txt").read_text() == "three"
    assert len(list((art / "models_backup").iterdir())) == 1


def test_a_new_file_in_the_shipped_model_refreshes_the_disk_copy(tmp_path):
    seed, art = tmp_path / "seed", tmp_path / "art"
    d = _model(seed, "demo", {"v": 2}, "two")
    refresh_seed.main(seed, art)
    (d / "model" / "artifact.json").write_text("{}")          # e.g. a signature added later, report unchanged
    refresh_seed.main(seed, art)
    assert (art / "models" / "demo" / "model" / "artifact.json").exists()
