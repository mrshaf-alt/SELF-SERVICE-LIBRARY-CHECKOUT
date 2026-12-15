"""End-to-end checks for kiosk_pipeline.py + checkout_bridge.py + FusionMatcher.

Verifies:
1. FusionMatcher wired into checkout_photo() resolves look-alike twins via OCR tie-breaker -> loan logged.
2. Live availability refresh: borrowing BK027-A immediately excludes it on the next checkout_photo()
   call using the SAME cached matcher instance (proving the stale @st.cache_resource bug is fixed).
3. Unrecognised books are flagged for staff with their crop saved to backend/crops.
"""
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

work = Path(tempfile.mkdtemp(prefix="kiosk-e2e-"))
os.environ["LIBRARY_DB"] = str(work / "test.db")
os.environ["LIBRARY_PHOTOS"] = str(work / "photos")
os.environ["LIBRARY_CROPS"] = str(work / "crops")

WORK_DIR = Path(__file__).resolve().parent
BACKEND_DIR = WORK_DIR.parent / "backend"
sys.path.insert(0, str(WORK_DIR))
sys.path.insert(0, str(BACKEND_DIR))

import checkout_bridge as bridge  # noqa: E402
import kiosk_pipeline as kp  # noqa: E402
import matcher as fm  # noqa: E402
from checkout_bridge import db, loans  # noqa: E402


def make_cover(bg, band, y):
    img = Image.new("RGB", (260, 380), bg)
    ImageDraw.Draw(img).rectangle((0, y, 260, y + 70), fill=band)
    return img


def image_bytes(fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (300, 360), (150, 120, 90)).save(buf, fmt)
    return buf.getvalue()


try:
    db.initialize_database()
    db.add_staff("staff1", "pw")
    db.add_book("BK027", "Gwaidayara", "Bukar Usman", "9789783741638", "Shelf 4", "BK027-A")
    db.add_book("BK028", "Dan Agwai Da Kura", "Bukar Usman", "9789783741621", "Shelf 4", "BK028-A")
    db.add_book("BK010", "Childhood and Child Labour", "Jane Humphries", "9780521847568", "Shelf 2", "BK010-A")
    _, _, user = db.register_user(
        "ada", "pw", "Ada Test", "ada@example.com", "08012345678", "12 Library Road, Abuja", image_bytes()
    )
    db.set_user_status(1, user["user_id"], "approved")

    # Build a small reference index with visually identical twins (BK027-A & BK028-A)
    refs = work / "refs"
    refs.mkdir()
    twin_cover = make_cover((210, 180, 120), (40, 80, 40), 150)
    (refs / "BK027").mkdir()
    twin_cover.save(refs / "BK027" / "IMG_1.jpg")
    (refs / "BK028").mkdir()
    twin_cover.save(refs / "BK028" / "IMG_2.jpg")
    (refs / "BK010").mkdir()
    make_cover((20, 110, 60), (20, 20, 20), 120).save(refs / "BK010" / "IMG_3.jpg")

    catalogue = bridge.load_catalogue()
    lookup = fm.CatalogueLookup(catalogue)
    embedder = fm.TinyEmbedder()
    index_path = work / "index.npz"
    fm.build_index(refs, embedder, out=index_path, lookup=lookup)

    # Single cached matcher instance (simulates @st.cache_resource in app/kiosk.py)
    cached_matcher = fm.FusionMatcher(
        lookup,
        embedder=embedder,
        index=index_path,
        available=None,
        barcode_fn=lambda img: [],
        ocr_fn=lambda img: ["Gwaidayara Bukar Usman"],
    )

    # 1. First checkout: twins resolved via OCR tie-breaker -> BK027-A borrowed
    res1 = kp.checkout_photo(user["user_id"], twin_cover, detector=None, matcher=cached_matcher)
    assert res1[0]["status"] == "borrowed", res1
    assert res1[0]["match"]["copy_code"] == "BK027-A", res1

    # 2. Re-scanning the already-borrowed BK027-A -> refused directly (never silently borrows BK028-A)
    res2 = kp.checkout_photo(user["user_id"], twin_cover, detector=None, matcher=cached_matcher)
    assert res2[0]["status"] == "refused", res2
    assert "already borrowed" in res2[0]["message"].lower(), res2

    # 3. Visually identical twins with NO OCR tie-breaker -> flagged for staff (ambiguous top-2 tie)
    cached_matcher.ocr_fn = None
    res3 = kp.checkout_photo(user["user_id"], twin_cover, detector=None, matcher=cached_matcher)
    assert res3[0]["status"] == "flagged", res3

    # 4. Stranger book -> flagged for staff with crop stored in backend/crops
    stranger = Image.new("RGB", (260, 380), (128, 0, 128))
    ImageDraw.Draw(stranger).ellipse((40, 80, 220, 300), fill=(0, 200, 200))
    res4 = kp.checkout_photo(user["user_id"], stranger, detector=None, matcher=cached_matcher)
    assert res4[0]["status"] == "flagged", res4
    flags = loans.get_flagged_checkouts()
    assert len(flags) == 2 and all((db.CROP_DIR / f["image_path"]).exists() for f in flags), flags

    print("ALL KIOSK PIPELINE E2E CHECKS PASSED")
finally:
    shutil.rmtree(work, ignore_errors=True)
