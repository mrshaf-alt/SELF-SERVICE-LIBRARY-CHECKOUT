"""Automated checks for vision/matcher.py (Unified FusionMatcher).

Runs in <1 second with TinyEmbedder and stubbed barcode/OCR functions (no downloads).
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance

WORK_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(WORK_DIR))
import matcher as fm  # noqa: E402


def make_cover(bg, band, y):
    img = Image.new("RGB", (260, 380), bg)
    ImageDraw.Draw(img).rectangle((0, y, 260, y + 70), fill=band)
    return img


def run_tests():
    work = Path(tempfile.mkdtemp(prefix="fusion-test-"))
    try:
        refs = work / "refs"
        crops = work / "crops"
        refs.mkdir()
        crops.mkdir()

        catalogue_csv = WORK_DIR.parent / "data" / "catalogue.csv"
        lookup = fm.CatalogueLookup(fm.load_catalogue_entries(catalogue_csv))
        assert len(lookup.by_copy) == 30, f"Expected 30 catalogue entries, got {len(lookup.by_copy)}"

        COVERS = {
            "BK001-A": ((30, 64, 120), (240, 200, 40), 60),
            "BK004-A": ((150, 20, 30), (250, 250, 250), 200),
            "BK010-A": ((20, 110, 60), (20, 20, 20), 120),
            "BK027-A": ((210, 180, 120), (40, 80, 40), 150),  # Bukar Usman: Gwaidayara
            "BK028-A": ((210, 180, 120), (40, 80, 40), 150),  # Bukar Usman: Dan Agwai Da Kura (identical cover!)
        }

        # 1. Test ALL THREE folder layouts simultaneously:
        make_cover(*COVERS["BK001-A"]).save(refs / "BK001-A_front.jpg")
        make_cover(*COVERS["BK001-A"]).rotate(90, expand=True).save(refs / "BK001-A_spine.jpg")
        make_cover(*COVERS["BK004-A"]).save(refs / "BK004_front_01.jpg")
        (refs / "BK010").mkdir()
        make_cover(*COVERS["BK010-A"]).save(refs / "BK010" / "IMG_9466.jpg")
        (refs / "BK027").mkdir()
        make_cover(*COVERS["BK027-A"]).save(refs / "BK027" / "IMG_9501.jpg")
        (refs / "BK028").mkdir()
        make_cover(*COVERS["BK028-A"]).save(refs / "BK028" / "IMG_9502.jpg")
        Image.new("RGB", (100, 100)).save(refs / "random_note.jpg")
        make_cover(*COVERS["BK004-A"]).save(refs / "BK999-A_front.jpg")

        embedder = fm.TinyEmbedder()
        index_path = work / "index.npz"
        summary = fm.build_index(refs, embedder, out=index_path, lookup=lookup)
        assert summary["photos"] == 6, summary
        assert summary["copies"] == 5, summary
        assert len(summary["problems"]) == 2, summary

        # 2. Stage 1: Barcode hits (copy_code AND ISBN-13)
        m_copy_bc = fm.FusionMatcher(
            lookup, embedder=embedder, index=index_path, barcode_fn=lambda img: ["BK004-A"]
        )
        res = m_copy_bc.match(Image.new("RGB", (100, 100)))
        assert res["copy_code"] == "BK004-A" and res["confidence"] == 1.0 and res["method"] == "barcode", res

        m_isbn_bc = fm.FusionMatcher(
            lookup, embedder=embedder, index=index_path, barcode_fn=lambda img: ["978-978-3741-63-8"]
        )
        res = m_isbn_bc.match(Image.new("RGB", (100, 100)))
        assert res["copy_code"] == "BK027-A" and res["confidence"] == 1.0 and res["method"] == "barcode", res

        # 3. Stage 2: CLIP visual match across 0, 90, 180 (upside-down!), and 270 degrees
        m_clip = fm.FusionMatcher(
            lookup, embedder=embedder, index=index_path, barcode_fn=lambda img: [], ocr_fn=None
        )
        for angle in (0, 90, 180, 270):
            rotated = ImageEnhance.Brightness(make_cover(*COVERS["BK010-A"])).enhance(0.9).rotate(angle, expand=True)
            res = m_clip.match(rotated)
            assert res["copy_code"] == "BK010-A" and res["confidence"] >= 0.80, (angle, res)

        # 4. Out-of-catalogue stranger book is never confident
        stranger = Image.new("RGB", (260, 380), (128, 0, 128))
        ImageDraw.Draw(stranger).ellipse((40, 80, 220, 300), fill=(0, 200, 200))
        res = m_clip.match(stranger)
        assert res["confidence"] <= 0.50 and res["flag_reason"] == "low_similarity", res

        # 5. Look-alike twins (Bukar Usman BK027-A vs BK028-A):
        twin_img = make_cover(*COVERS["BK027-A"])
        res_no_ocr = m_clip.match(twin_img)
        assert res_no_ocr["confidence"] < 0.80, res_no_ocr
        assert {c for c, _ in res_no_ocr["top3"][:2]} == {"BK027-A", "BK028-A"}, res_no_ocr

        m_tie = fm.FusionMatcher(
            lookup,
            embedder=embedder,
            index=index_path,
            barcode_fn=lambda img: [],
            ocr_fn=lambda img: ["gibberish 8 1 2", "Gwaidayara Bukar Usman"],
        )
        res_tie = m_tie.match(twin_img)
        assert res_tie["copy_code"] == "BK027-A" and res_tie["confidence"] >= 0.80, res_tie
        assert res_tie["method"] == "clip+ocr_tiebreak", res_tie

        # 6. OCR conflict safety
        m_conflict = fm.FusionMatcher(
            lookup,
            embedder=embedder,
            index=index_path,
            barcode_fn=lambda img: [],
            ocr_fn=lambda img: ["97 Things Every Programmer Should Know Kevlin Henney"],
        )
        res_conf = m_conflict.match(twin_img)
        assert res_conf["confidence"] < 0.80 and res_conf["flag_reason"] == "ocr_conflict", res_conf

        # 7. Dynamic live `available` override
        res_avail = m_clip.match(twin_img, available={"BK001-A", "BK004-A", "BK010-A", "BK028-A"})
        assert res_avail["copy_code"] == "BK028-A" and res_avail["confidence"] >= 0.80, res_avail

        # 8. OCR-only fallback mode + ISBN extraction from OCR text
        m_ocr_only = fm.FusionMatcher(
            lookup,
            embedder=None,
            index=None,
            barcode_fn=lambda img: [],
            ocr_fn=lambda img: ["ISBN 978-92-2-115430-3 Restructuring"],
        )
        res_isbn_ocr = m_ocr_only.match(Image.new("RGB", (50, 50)))
        assert res_isbn_ocr["copy_code"] == "BK001-A" and res_isbn_ocr["confidence"] >= 0.90, res_isbn_ocr
        assert res_isbn_ocr["method"] == "ocr_isbn", res_isbn_ocr

        # 9. CLI build + match -> JSON matches agreed backend schema
        make_cover(*COVERS["BK001-A"]).save(crops / "book_1.png")
        out_json = work / "matches.json"
        assert fm.main(["build", str(refs), "--index", str(index_path), "--catalogue", str(catalogue_csv)], embedder=embedder) == 0
        assert fm.main(["match", str(crops), "--index", str(index_path), "--catalogue", str(catalogue_csv), "--no-ocr", "--json", str(out_json)], embedder=embedder) == 0
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert len(payload) == 1 and set(payload[0]) >= {"copy_code", "confidence", "top3", "method", "image"}, payload

        print("ALL 9 FUSION MATCHER CHECKS PASSED")
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
