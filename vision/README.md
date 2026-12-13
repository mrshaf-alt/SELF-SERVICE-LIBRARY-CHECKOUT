# Vision (Vision sub-group: Benjamin Yahaya, Umar Shehu)

Three parts that work together:

1. **Detector:** finds every book in a stack photo. Label the stack photos in Roboflow with one class only, `book`. Train YOLO on Google Colab (laptops are too slow).
2. **Matcher:** takes each cropped book and names it. Compute image embeddings (CLIP or ResNet) of every front and spine photo, store them against the copy code, and match by cosine similarity. Return the top 3 copy codes with a confidence score.
3. **Spine OCR (`spine_ocr.py`):** reads title text from a spine as a second check. Spine text is sideways, so try both 90 degree rotations. Do not hard-code the Tesseract path.

## Output format (agree this with the backend and app teams)

For each detected book, return:

`{"copy_code": "BK001-A", "confidence": 0.93, "top3": [["BK001-A", 0.93], ["BK014-A", 0.04], ["BK022-A", 0.02]]}`

- Confidence at or above the agreed threshold: the loan can be logged.
- Below the threshold: write a row to the `flagged_checkouts` table (see `backend/schema.sql`) for staff review. Never log it silently.
- Both cases are handled by one backend call: `loan_logic.checkout_from_match(user_id, match)`. It reads the threshold from the `match_threshold` setting (placeholder 0.80) and either logs the loan or flags it.

## Evaluation

Keep a held-out test set. Report book detection accuracy, top-1 and top-3 matching accuracy, and a list of failures with causes. Test the similar-looking books first (the UNESCO-style books and the two Bukar Usman books).

Install extra packages: `pip install -r requirements-vision.txt`

## Current status

- Live YOLO detection works with DroidCam through OBS Virtual Camera. Press `S` to save one crop per detection and `Q` to quit.
- Heavy overlap can produce merged or extra boxes. For the demo, place books cover-up with a small gap.
- OCR was tested manually on saved crops.
- `checkout_bridge.py` connects vision to the backend: it matches each crop and then logs the loan or flags it for staff (with the photo). Its OCR matcher refuses to be confident when two books score close together, such as the two Bukar Usman books. Replayed on the 50 OCR readings in `book_matches.csv`, only 1 was confident enough to lend automatically; the rest would go to staff. `image_matcher.py` (CLIP) is written and tested with drawn covers; it needs the reference photos before it can be run on real books.
- `train_yolo_colab.ipynb` trains, tests and saves the detector in Colab; it needs the labelled stack photos.

From the repo root, with OBS Virtual Camera running and the model checkpoint
saved locally at `weights/book_detector_v2_best.pt`, run:

```powershell
python .\vision\live_book_detector.py --camera 1
```

## Checkout bridge

Turn saved crops (press `S` in the live detector) into loans or staff-review flags. Run from the repo root:

```powershell
# preview the decisions without logging anything
python .\vision\checkout_bridge.py --user LIB1A2B3C --dry-run C:\path\to\book-crops-folder

# log them for real
python .\vision\checkout_bridge.py --user LIB1A2B3C C:\path\to\book-crops-folder

# use matches from the image matcher instead of OCR (JSON in the format above)
python .\vision\checkout_bridge.py --user LIB1A2B3C --matches matches.json
```

`--qr <token>` can be used instead of `--user` once card scanning exists. Tests: `python vision/test_bridge.py`.

## Image matcher

1. Photograph every copy: the front cover and the spine, plain background, good light. Name each file by its copy code: `BK001-A_front.jpg`, `BK001-A_spine.jpg` (more photos per copy are fine: `BK001-A_front2.jpg`). Keep the photos in Drive.
2. Build the index (downloads the CLIP model the first time):

```powershell
python .\vision\image_matcher.py build C:\path\to\reference-photos
```

It lists any catalogue copies that still have no photos.

3. Name crops, or check out straight away:

```powershell
python .\vision\image_matcher.py match C:\path\to\book-crops-folder
python .\vision\checkout_bridge.py --user LIB1A2B3C --matcher image C:\path\to\book-crops-folder
```

`MIN_SIMILARITY` (0.75) and `TEMPERATURE` (100) at the top of `image_matcher.py` are starting values; tune them with the evaluation results. Tests: `python vision/test_matcher.py`.

## Training the detector

Open `vision/train_yolo_colab.ipynb` in Google Colab (File > Upload notebook), choose a T4 GPU, set the Roboflow dataset `VERSION` in cell 3 and run all cells. It saves `book_detector_v3_best.pt`, the training log and the test results to Drive.

## Checkout kiosk

`app/kiosk.py` joins everything up on one screen: the student shows the QR code on their library card, photographs their books, and each book is found (`kiosk_pipeline.py` with YOLO), named (image matcher, or OCR if its index is not built) and borrowed or sent to staff. Without detector weights or a matcher it still works by the manual copy list. Staff print cards from the **Library Cards** tab of the main app.

```powershell
streamlit run .\app\kiosk.py
```

Put the detector weights in `weights/` (`book_detector_v3_best.pt`, or v2) and build the matcher index before a camera demo. The kiosk's "Kiosk setup" panel shows what it found. Tests: `python app/test_cards.py`.

## Evaluation (for the report)

Use test photos the detector was not trained on (Roboflow's test split works).

```powershell
python .\vision\evaluate.py template C:\path\to\test-photos          # makes answers.csv
# open answers.csv and type the copy codes in each photo, e.g.  BK004-A BK010-A
python .\vision\evaluate.py run C:\path\to\test-photos --answers answers.csv
```

It reports books found, top-1 and top-3 accuracy, how many books would be lent automatically, sent to staff, or **lent as the wrong book**, and lists every failure. Results go to `vision/evaluation/<date-time>/` (`summary.md` is the table for the report). Add `--matcher ocr` to compare OCR with the image matcher, and `--one-book-per-photo` to test matching alone on single-book photos. Nothing is borrowed during an evaluation. Tests: `python vision/test_evaluate.py`.

