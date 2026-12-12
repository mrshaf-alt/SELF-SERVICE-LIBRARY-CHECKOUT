"""Automated checks for vision/evaluate_matcher.py (both held-out and LOO modes)."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance

WORK_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(WORK_DIR))
import evaluate_matcher as ev  # noqa: E402
import matcher as fm  # noqa: E402


def make_cover(bg, band, y):
    img = Image.new("RGB", (260, 380), bg)
    ImageDraw.Draw(img).rectangle((0, y, 260, y + 70), fill=band)
    return img


work = Path(tempfile.mkdtemp(prefix="eval-test-"))
try:
    refs = work / "refs"
    test = work / "test"
    out_held = work / "out_held"
    out_loo = work / "out_loo"
    refs.mkdir()
    test.mkdir()

    catalogue_csv = WORK_DIR.parent / "data" / "catalogue.csv"
    lookup = fm.CatalogueLookup(fm.load_catalogue_entries(catalogue_csv))
    embedder = fm.TinyEmbedder()

    books = {
        "BK001": ((30, 64, 120), (240, 200, 40), 60),
        "BK004": ((150, 20, 30), (250, 250, 250), 200),
        "BK010": ((20, 110, 60), (20, 20, 20), 120),
    }
    for bid, spec in books.items():
        (refs / bid).mkdir()
        (test / bid).mkdir()
        img = make_cover(*spec)
        img.save(refs / bid / "front_1.jpg")
        ImageEnhance.Brightness(img).enhance(0.92).save(refs / bid / "front_2.jpg")
        # Held-out test: rotated 180° (upside-down) and slightly darker
        ImageEnhance.Brightness(img).enhance(0.88).rotate(180, expand=True).save(test / bid / "test_1.jpg")

    index_path = work / "index.npz"
    fm.build_index(refs, embedder, out=index_path, lookup=lookup)

    # 1. Held-out mode
    rc1 = ev.main(
        ["--test", str(test), "--index", str(index_path), "--catalogue", str(catalogue_csv), "--no-ocr", "--out-dir", str(out_held)],
        embedder=embedder,
    )
    assert rc1 == 0
    s1 = json.loads((out_held / "eval_summary.json").read_text(encoding="utf-8"))
    assert s1["total"] == 3 and s1["top1_accuracy"] == 1.0 and s1["false_accept_count"] == 0, s1
    assert (out_held / "eval_predictions.csv").is_file()
    assert (out_held / "eval_failures.csv").is_file()
    assert (out_held / "confusion_pairs.csv").is_file()

    # 2. Leave-one-out mode
    rc2 = ev.main(
        ["--loo", str(refs), "--catalogue", str(catalogue_csv), "--out-dir", str(out_loo)],
        embedder=embedder,
    )
    assert rc2 == 0
    s2 = json.loads((out_loo / "eval_summary.json").read_text(encoding="utf-8"))
    assert s2["total"] == 6 and s2["top1_accuracy"] == 1.0 and s2["false_accept_count"] == 0, s2

    print("ALL EVALUATOR CHECKS PASSED")
finally:
    shutil.rmtree(work, ignore_errors=True)
