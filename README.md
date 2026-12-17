# Self-Service Library Checkout System (Group 5)

A computer-vision-powered self-service library checkout system built with **Python**, **Streamlit**, **SQLite**, **Ultralytics YOLO11n**, **OpenCLIP**, **EasyOCR**, and **RapidFuzz**. Students scan their library ID card and place one or more books under a camera to borrow them automatically, while library staff manage students, catalogue inventory, loans, fines, and low-confidence review flags from an integrated Staff Portal.

---

## Quick Start (Fresh Clone)

Requires **Python 3.11+**.

```powershell
git clone https://github.com/mrshaf-alt/SELF-SERVICE-LIBRARY-CHECKOUT.git
cd SELF-SERVICE-LIBRARY-CHECKOUT
pip install -r requirements.txt
streamlit run app/main_app.py
```

### What happens on first run
- Creates `backend/library.db` from `backend/schema.sql` and seeds the 30-title catalogue from `data/catalogue.csv`.
- Creates a default demo staff account (`STAFF01` / `staff123`) and two demo students whose scannable library ID cards can be viewed/printed from the **Students** tab.
- Launches both the **Self-Service Kiosk** and the **Staff Portal** in one unified Streamlit app (`app/main_app.py`). You can also launch the kiosk standalone with `streamlit run app/kiosk.py`.
- The first time book recognition runs on a new machine, OpenCLIP (`ViT-B-32`) and EasyOCR automatically download and cache their open-source pretrained weights locally.
- Before real-world deployment, change the default staff password and run `python app/remove_demo_data.py` to remove demo students.

---

## System Architecture

```text
Student ID Card (QR / Code128)
        │
        ▼
[1. Kiosk Auth & Preload] ──► Loads YOLO11n v6 + Matcher in background while scanning ID
        │
        ▼
[2. Book Camera Capture]  ──► Browser camera (st.camera_input) or OpenCV/DroidCam (live_book_detector.py)
        │
        ▼
[3. Custom YOLO11n v6]    ──► Detects individual book bounding boxes (weights/book_detector_v6_best.pt)
        │
        ▼
[4. Multi-Signal Matcher] ──► Barcode (zxing-cpp / pyzbar) → CLIP Cover Similarity + EasyOCR / RapidFuzz
        │
        ├── Confidence ≥ 0.70 & unambiguous & copy available ──► Auto-Checkout (SQLite loan created)
        ├── Copy already on loan (cover scan)                ──► Auto-fallback to available sibling copy (-B), or refuse
        └── Low confidence / top-2 tie / OCR conflict        ──► Routed to Staff Review queue (live sync to kiosk)
```

---

## Repository Structure & Section Breakdown

### 1. `app/` — Streamlit User Interfaces (Kiosk & Staff Portal)
| File | Purpose |
| --- | --- |
| `main_app.py` | Unified entry point launching both the **Self-Service Kiosk** and **Staff Portal**. |
| `kiosk.py` | Two-step student checkout kiosk: ID card scan (with background model warm-up), live book scan, live availability browsing, instant checkout, and real-time status sync when staff approve/reject flagged scans. |
| `staff_dashboard.py` | Authenticated staff portal for student registration & printable ID cards, catalogue management (Add Book with live CLIP indexing + Remove Copy with one-click Return Loan & Remove), active loans/returns, fine management, **Staff Review** queue, audit logs, and **Settings & Fresh Reset**. |
| `db_helper.py` | Thin bridge connecting Streamlit UI screens to `backend/database.py` and `backend/loan_logic.py`. |
| `library_card.py` | Generates printable student library ID cards containing both QR and Code128 identifiers. |
| `ui_theme.py` | Shared visual styling, cards, badges, and layout helpers for both portals. |
| `email_helper.py` | Optional SMTP helper for overdue loan reminder emails (configurable in `.streamlit/secrets.toml`). |
| `remove_demo_data.py` | Utility script to strip seeded demo accounts before production use. |
| `test_cards.py`, `test_students.py`, `test_reminders.py` | Automated unit tests for ID card generation, student registration, and reminder formatting. |

### 2. `backend/` — SQLite Schema & Borrowing Logic
| File | Purpose |
| --- | --- |
| `schema.sql` | Normalized SQLite schema (`users`, `books`, `book_copies`, `loans`, `fines`, `flagged_checkouts`, `audit_logs`, `system_settings`). Distinguishes book titles (`BK001`) from physical copies (`BK001-A`, `BK001-B`). |
| `database.py` | Connection handling, schema initialization, CRUD queries, and settings persistence (default `match_threshold = 0.70`). |
| `loan_logic.py` | Core checkout, return, renewal, fine calculation, multi-copy sibling fallback, already-borrowed refusal, and ambiguity-guard routing to Staff Review. |
| `load_catalogue.py` | Seeds `books` and `book_copies` tables from `data/catalogue.csv`. |
| `test_catalogue.py`, `test_loan.py` | Automated backend tests for catalogue loading, borrowing rules, returns, and fine computation. |

### 3. `vision/` — Computer Vision Pipeline, Training & Evaluation
| File | Purpose |
| --- | --- |
| `kiosk_pipeline.py` | End-to-end inference orchestration: loads YOLO11n v6 + matcher, crops detected books, refreshes live copy availability, and executes checkout/review decisions. |
| `matcher.py` | Multi-signal book identifier combining barcode decoding (`zxing-cpp` / `pyzbar`), OpenCLIP visual cover embeddings, and EasyOCR + RapidFuzz text tie-breaking (`min_similarity = 0.65`, `min_margin = 0.03`). |
| `image_matcher.py` | Builds and queries the OpenCLIP cover embedding index (`vision/matcher_index.npz`) and supports incremental indexing when staff add new books. |
| `spine_ocr.py`, `fast_ocr.py` | OCR text extraction and fuzzy title/author matching against the library catalogue (also serves as automatic fallback when no `.npz` cover index is present). |
| `checkout_bridge.py` | Connects vision predictions to `backend/loan_logic.py` and logs match diagnostics. |
| `live_book_detector.py` | Standalone OpenCV/DroidCam live detector (`--backend msmf` / `dshow` auto-fallback) for webcam and overhead-camera testing. |
| `evaluate.py`, `evaluate_matcher.py` | Offline evaluation scripts for detector accuracy and matcher precision/recall. |
| `train_yolo_colab.ipynb` | Google Colab training notebook for the custom YOLO11n book detector (`v6`) using arrangement-grouped splits. |
| `baseline_vs_v6_benchmark.ipynb` | Head-to-head Colab benchmark comparing custom YOLO11n v6 against pretrained COCO YOLO11n and Roboflow (`book-detection-e1luo/1`) on the same held-out test set. |
| `evaluate_matcher_colab.ipynb`, `ocr_catalogue_matching.ipynb` | Colab notebooks for matcher and OCR evaluation experiments. |
| `book_detector_v6_test_results.json`, `baseline_vs_v6_metrics.json`, `book_matches.csv` | Machine-readable evaluation results from the held-out test split and matcher runs. |
| `eval_visuals/` | Training curves, dataset EDA, PR/F1 curves, confusion matrix, threshold ablation, and baseline-vs-v6 comparison charts. |
| `test_*.py` | Comprehensive automated test suite (`test_kiosk_pipeline.py`, `test_fusion_matcher.py`, `test_matcher.py`, `test_bridge.py`, `test_evaluate.py`, `test_evaluate_matcher.py`, `test_fast_ocr.py`, `test_return_photo.py`). |

### 4. `weights/` — Trained Detector Weights
- `book_detector_v6_best.pt` (5.5 MB) — Final production custom YOLO11n book detector trained on arrangement-grouped library desk photos (selected by best validation epoch).
- `book_detector_v2_best.pt`, `book_detector_v3_best.pt` — Earlier iteration checkpoints preserved for comparison.

### 5. `data/` — Library Catalogue Data
- `catalogue.csv` — 30-book library catalogue (titles, authors, ISBNs, copy codes, categories) seeded into SQLite on first run.
- `Library data.md` — Notes on catalogue structure and fields.

### 6. `docs/` — Project Report & Presentation Slides
- `Group5-Self-Service-Library-Checkout-Research-Paper.pdf` — Final Group 5 academic research paper.
- `Group5-Self-Service-Library-Checkout.pdf` — Final presentation slide deck.
- `Group_5_Self_Service_Library_Checkout_Mock_Presentation.pdf` — Mock presentation slides.

---

## Model Evaluation Summary

### Custom YOLO11n v6 — Held-Out Test Split (`vision/book_detector_v6_test_results.json`)
Evaluated on **6 held-out test images containing 15 ground-truth books** (arrangement-grouped split so no desk layout leaked across train/val/test):

| Metric | Custom YOLO11n v6 |
| --- | --- |
| **Precision** | 0.7918 |
| **Recall** | 0.8667 |
| **mAP@50** | 0.9156 |
| **mAP@50–95** | 0.6532 |
| **GPU Inference Speed** | 6.42 ms / image |

### Head-to-Head Baseline Comparison (`vision/baseline_vs_v6_metrics.json`, IoU = 0.50)

| Model | TP | FP | FN | Precision | Recall | F1 @ IoU 0.50 | Avg Latency (ms) |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Pretrained COCO YOLO11n | 5 | 0 | 10 | 1.0000 | 0.3333 | 0.5000 | 484.8 |
| Roboflow Pretrained (`book-detection-e1luo/1`) | 7 | 6 | 8 | 0.5385 | 0.4667 | 0.5000 | 1223.2 |
| **Custom `book_detector_v6` (Ours)** | **13** | **2** | **2** | **0.8667** | **0.8667** | **0.8667** | **101.2** |

Key evaluation charts are stored in `vision/eval_visuals/` (dataset EDA, learning curves, PR/F1 curves, confusion matrix, threshold ablation, and baseline comparison plots).

---

## Running the Automated Test Suite

All unit and integration tests can be run directly after `pip install -r requirements.txt`:

```powershell
python backend/test_catalogue.py
python backend/test_loan.py
python app/test_cards.py
python app/test_students.py
python app/test_reminders.py
python vision/test_kiosk_pipeline.py
python vision/test_fusion_matcher.py
python vision/test_bridge.py
python vision/test_evaluate.py
python vision/test_evaluate_matcher.py
python vision/test_fast_ocr.py
python vision/test_return_photo.py
```

---

## Known Limitations & Future Work

- **Dataset scale:** The detector was trained and evaluated on a 37-image arrangement-grouped dataset (6 held-out test images, 15 books). Larger multi-lighting, multi-angle desk datasets will further reduce false positives on reflective covers and stacked spines.
- **CLIP cover index:** On a fresh clone without `vision/matcher_index.npz`, the kiosk runs automatically via YOLO v6 + barcode + EasyOCR + RapidFuzz; staff can build or extend the CLIP cover index by adding book cover photos through the Staff Portal or running `python vision/image_matcher.py build --photos <folder>`.
- **Multi-book live checkout:** While YOLO v6 detects multiple books in a single frame, dense overlapping stacks still benefit from laying books flat side-by-side or routing ambiguous matches to Staff Review.
- **Email notifications:** SMTP overdue reminders (`app/email_helper.py`) are optional and require valid app-password credentials in `.streamlit/secrets.toml`.
