"""Run at container start. Put the demo models shipped in the image onto the artifacts disk.

A model that is missing is copied. A model that was seeded from an older image (no .seed_id yet, or a different one) is
replaced by the shipped copy, and the old copy is moved to <artifacts>/models_backup/ first, never deleted. Models with other
names, trained on the server, are never touched. Running again with the same image changes nothing.
"""
import hashlib
import shutil
import sys
import time
from pathlib import Path

MARK = ".seed_id"


def seed_id(model_dir: Path) -> str:
    """Fingerprint of every file in the shipped model, so any change (a retrain, a new signature file) refreshes it."""
    h = hashlib.sha256()
    for p in sorted(x for x in model_dir.rglob("*") if x.is_file() and x.name != MARK):
        h.update(str(p.relative_to(model_dir)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def main(seed: Path, art: Path) -> None:
    (art / "models").mkdir(parents=True, exist_ok=True)
    for src in sorted(p for p in seed.glob("*") if p.is_dir()):
        dst, sid = art / "models" / src.name, seed_id(src)
        if dst.exists():
            mark = dst / MARK
            if mark.exists() and mark.read_text().strip() == sid:
                continue
            bak = art / "models_backup" / f"{src.name}-{int(time.time())}"
            bak.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(bak))
            print(f"replaced model {src.name}; the previous copy is in {bak}")
        else:
            print(f"seeded model {src.name}")
        shutil.copytree(src, dst)
        (dst / MARK).write_text(sid)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
