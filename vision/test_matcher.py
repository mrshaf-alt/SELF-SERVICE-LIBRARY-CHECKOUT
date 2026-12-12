"""Checks for image_matcher.py. Run from the repo root: python vision/test_matcher.py
Uses drawn book covers and a crude stand-in embedder, so no CLIP download is needed.
This checks the matching logic; CLIP's real accuracy must be measured on library photos."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_matcher as im  # noqa: E402

work = Path(tempfile.mkdtemp())
refs, crops = work / "refs", work / "crops"
refs.mkdir()
crops.mkdir()

# distinct covers: background colour + a band in a second colour at a different height
COVERS = {"BK001-A": ((30, 64, 120), (240, 200, 40), 60), "BK004-A": ((150, 20, 30), (250, 250, 250), 200),
          "BK010-A": ((20, 110, 60), (20, 20, 20), 120), "BK016-A": ((240, 240, 230), (200, 60, 20), 260)}


def cover(colours):
    background, band, y = colours
    image = Image.new("RGB", (260, 380), background)
    ImageDraw.Draw(image).rectangle((0, y, 260, y + 70), fill=band)
    return image


for code, colours in COVERS.items():
    cover(colours).save(refs / f"{code}_front.jpg")
cover(COVERS["BK001-A"]).rotate(90, expand=True).save(refs / "BK001-A_spine.jpg")
Image.new("RGB", (100, 100)).save(refs / "random_photo.jpg")           # badly named: skipped
cover(COVERS["BK004-A"]).save(refs / "BK999-A_front.jpg")              # not in the catalogue: skipped

known = {"BK001-A", "BK004-A", "BK010-A", "BK016-A", "BK030-A"}
embedder = im.TinyEmbedder()
index = work / "index.npz"
summary = im.build_index(refs, embedder, index, known)
assert summary["photos"] == 5 and summary["copies"] == 4, summary
assert summary["missing"] == ["BK030-A"], "copies without photos are listed"
assert len(summary["problems"]) == 2

matcher = im.ImageMatcher(embedder, index)

# a slightly darker, slightly cropped photo of BK010 is named confidently
photo = ImageEnhance.Brightness(cover(COVERS["BK010-A"])).enhance(0.85).crop((8, 8, 252, 372))
result = matcher.match(photo)
assert result["copy_code"] == "BK010-A" and result["confidence"] >= 0.8, result
assert len(result["top3"]) == 3 and abs(sum(c for _, c in result["top3"]) - result["confidence"]) < 0.2

# a sideways crop (spine-style) is still found, thanks to the rotations
result = matcher.match(cover(COVERS["BK004-A"]).rotate(270, expand=True))
assert result["copy_code"] == "BK004-A", result

# a book that is not in the catalogue is never confident
stranger = Image.new("RGB", (260, 380), (128, 0, 128))
ImageDraw.Draw(stranger).ellipse((40, 80, 220, 300), fill=(0, 200, 200))
assert matcher.match(stranger)["confidence"] <= 0.5

# look-alike books (same design, two reference entries) split the confidence -> staff decide
cover(COVERS["BK010-A"]).save(refs / "BK030-A_front.jpg")
im.build_index(refs, embedder, index, known)
twins = im.ImageMatcher(embedder, index)
result = twins.match(cover(COVERS["BK010-A"]))
assert result["confidence"] < 0.8 and {c for c, _ in result["top3"][:2]} == {"BK010-A", "BK030-A"}, result

# copies on loan are left out of the guesses
on_shelf = im.ImageMatcher(embedder, index, available={"BK001-A", "BK004-A", "BK016-A", "BK030-A"})
assert on_shelf.match(cover(COVERS["BK010-A"]))["copy_code"] == "BK030-A"

# command line: build, then match a folder into JSON in the agreed format
photo.save(crops / "book_1.png")
assert im.main(["build", str(refs), "--index", str(index)], embedder=embedder) == 0
out = work / "matches.json"
assert im.main(["match", str(crops), "--index", str(index), "--json", str(out)], embedder=embedder) == 0
data = json.loads(out.read_text())
assert set(data[0]) >= {"copy_code", "confidence", "top3", "image"}

# an index built with another model is refused
class OtherEmbedder(im.TinyEmbedder):
    name = "other"
try:
    im.ImageMatcher(OtherEmbedder(), index)
    raise AssertionError("mismatched model must be refused")
except SystemExit:
    pass

shutil.rmtree(work)
print("All matcher checks passed")
