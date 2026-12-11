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
- OCR was tested manually on saved crops. Catalogue matching and checkout integration are pending.

From the repo root, with OBS Virtual Camera running and the model checkpoint
saved locally at `weights/book_detector_v2_best.pt`, run:

```powershell
python .\vision\live_book_detector.py --camera 1
```