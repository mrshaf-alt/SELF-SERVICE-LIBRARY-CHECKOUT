# Vision (Vision sub-group: Benjamin Yahaya, Umar Shehu)

Three parts that work together:

1. **Detector (`live_book_detector.py`, `kiosk_pipeline.py`):** finds every book in a stack photo using YOLO (one class: `book`). Train in Google Colab with `train_yolo_colab.ipynb`.
2. **Unified Fusion Matcher (`matcher.py`):** identifies each cropped book in three fast stages:
   - **Stage 1 â Barcode / QR / ISBN:** scans copy-code stickers (`BK001-A`) or ISBN-13 barcodes via `pyzbar` / OpenCV QR for an instant `1.0` match.
   - **Stage 2 â CLIP Visual Embeddings (4 rotations):** compares the crop at `0Â°, 90Â°, 180Â°, 270Â°` against the indexed reference photos, grouped by distinct `copy_code`.
   - **Stage 3 â Rotated OCR Tie-Breaker:** runs only when CLIP is uncertain or top-2 copies are visually close (e.g., the two Bukar Usman titles `BK027-A` / `BK028-A`), checking ISBNs and cover/spine text across all 4 orientations â and flagging conflicts for staff instead of silently mis-lending.
3. **Checkout Bridge & Kiosk Pipeline (`checkout_bridge.py`, `kiosk_pipeline.py`):** refreshes live `available` copies from SQLite on every checkout (so cached models never use stale inventory), logs confident matches via `loan_logic.checkout_from_match()`, and routes low-confidence crops to `flagged_checkouts` for staff review.

## Output format (agreed with backend & app teams)

For each detected book, return:

```json
{"copy_code": "BK001-A", "confidence": 0.93, "top3": [["BK001-A", 0.93], ["BK014-A", 0.04], ["BK022-A", 0.02]], "method": "clip"}
```

- Confidence `>= match_threshold` (default `0.80`): loan is logged automatically.
- Below threshold: crop is saved to `backend/crops/` and written to `flagged_checkouts` for 1-click staff confirmation.

## Setup

Install vision packages from the repo root:

```bash
pip install -r vision/requirements-vision.txt
```

*(On Linux/Colab, `pyzbar` also needs `sudo apt-get install -y libzbar0` for 1D ISBN barcode scanning; OpenCV QR fallback works without it.)*

## Reference Photos & Building the Index

`vision/matcher.py build` supports all three naming conventions (plus `.jpg`, `.png`, `.webp`, and iPhone `.heic`):

1. Flat copy-code filenames: `BK001-A_front.jpg`, `BK001-A_spine.jpg`
2. Flat book-ID filenames: `BK001_front_01.jpg` (mapped via `data/catalogue.csv`)
3. Data team's Drive subfolder layout: `BK001/IMG_9464.jpg` or `BK001-A/front.jpg`

### Build & Match (Local or Colab)

```bash
# 1. Build the CLIP reference index (creates vision/matcher_index.npz)
python vision/matcher.py build /path/to/reference-photos

# 2. Match a folder of cropped book photos
python vision/matcher.py match /path/to/book-crops --json matches.json

# 3. Run through checkout_bridge (dry run first, then real)
python vision/checkout_bridge.py --user LIB1A2B3C --matcher fusion --dry-run /path/to/book-crops
python vision/checkout_bridge.py --user LIB1A2B3C --matcher fusion /path/to/book-crops
```

### Google Colab Quick Commands (30-Book Drive Folder)

```bash
# In a Colab cell (after mounting Google Drive and cloning/pulling vision-team):
!apt-get -qq install -y libzbar0
!pip -q install -r vision/requirements-vision.txt

# Quick leave-one-photo-out accuracy check on the 30-book reference folder:
!python vision/evaluate_matcher.py --loo "/content/drive/MyDrive/PATH_TO_30_BOOKS" --out-dir eval_loo

# Build the production index, then evaluate on a held-out test set of stack crops:
!python vision/matcher.py build "/content/drive/MyDrive/PATH_TO_30_BOOKS"
!python vision/evaluate_matcher.py --index vision/matcher_index.npz --test "/content/drive/MyDrive/PATH_TO_HELD_OUT_CROPS" --gpu --out-dir eval_held_out
```

`evaluate_matcher.py` writes four report-ready files into `--out-dir`:
- `eval_summary.json` â Top-1/Top-3 accuracy, auto-accept precision, **false-accept count**, latency (mean/median/p95 ms), and a `0.70â0.90` threshold sweep.
- `eval_predictions.csv` â per-photo predictions and top-3 scores.
- `eval_failures.csv` â every wrong or flagged photo (for the report's failure list).
- `confusion_pairs.csv` â true vs. predicted confusion counts (watch `BK027-A` / `BK028-A` and the UNESCO books).

## Training the Detector

Open `vision/train_yolo_colab.ipynb` in Google Colab, select a T4 GPU, set the Roboflow dataset `VERSION` in cell 3, and run all cells. Copy the resulting `book_detector_v6_best.pt` into `weights/`.

## Live Detector & Kiosk

```powershell
# Manual live detector (OBS Virtual Camera / DroidCam; press S to save crops, Q to quit)
python .\vision\live_book_detector.py --camera 1

# Full self-service kiosk (QR card + camera stack photo + automatic loans)
streamlit run .\app\kiosk.py
```

## Automated Tests

Run all vision checks from the repo root (no GPU or model downloads required):

```bash
python vision/test_fusion_matcher.py
python vision/test_kiosk_pipeline.py
python vision/test_evaluate_matcher.py
python vision/test_bridge.py
python vision/test_matcher.py
```

## Evaluation (for the report)

Use test photos the detector was not trained on (Roboflow's test split works).

```powershell
python .\vision\evaluate.py template C:\path\to\test-photos          # makes answers.csv
# open answers.csv and type the copy codes in each photo, e.g.  BK004-A BK010-A
python .\vision\evaluate.py run C:\path\to\test-photos --answers answers.csv
```

It reports books found, top-1 and top-3 accuracy, how many books would be lent automatically, sent to staff, or **lent as the wrong book**, and lists every failure. Results go to `vision/evaluation/<date-time>/` (`summary.md` is the table for the report). Add `--matcher ocr` to compare OCR with the image matcher, and `--one-book-per-photo` to test matching alone on single-book photos. Nothing is borrowed during an evaluation. Tests: `python vision/test_evaluate.py`.

## Speed on an ordinary laptop

- **OCR** (`fast_ocr.py`, used by the kiosk, the checkout bridge and the fusion matcher) reads the most likely direction first (sideways for a standing spine, upright for a cover) and stops once a reading is clear, instead of four full passes per book. Large crops are shrunk first, and no new direction is started after 8 seconds on one book. The kiosk shows how long each checkout took.
- **Live detector**: runs the detector on every 3rd frame at 480 px and keeps drawing the last boxes in between; it uses the newest detector in `weights/`. On a slow laptop: `python vision/live_book_detector.py --camera 1 --every 4 --imgsz 416`.
- Put `book_detector_v6_best.pt` in `weights/` to use the newest detector everywhere.

