# SELF-SERVICE-LIBRARY-CHECKOUT
GROUP 5 SELF-SERVICE LIBRARY CHECKOUT: ID CARD AND BOOK RECOGNITION AUTOMATIC LOAN AND FINES

Library staff register each student (with a passport photo) and issue a QR library ID card. Students show the card at the checkout kiosk, which recognises their books with a camera and records the loan. Every borrow, return, renewal and fine is kept in the student's record. Loans and fines follow the library's settings. Staff also confirm books the camera is unsure about, waive fines, send reminders and set the library's rules.

## What is where

| Folder | Contents |
|---|---|
| `app/` | Streamlit app for students and staff (`main_app.py`, which also shows the kiosk as its second page), the checkout kiosk (`kiosk.py`), library cards, email reminders |
| `backend/` | Database, loan and fine rules, catalogue loader, tests |
| `vision/` | Book detection (YOLO), OCR and image matching, the checkout bridge, Colab training notebook |
| `data/` | `catalogue.csv` (the library's books) and links to the team's Drive folders |
| `weights/` | Trained book detector (`book_detector_v2_best.pt`) |

## Set up (Windows, once)

Install Python 3.11 or newer, then in a terminal opened in the repo folder:

```powershell
pip install -r app/requirements.txt
```

For the camera and book recognition as well:

```powershell
pip install -r vision/requirements-vision.txt
```

## Run

```powershell
python -m streamlit run app/main_app.py   # one app, two pages in the top menu: Staff Dashboard and Self-Service Kiosk
```

The first run creates `backend/library.db`, loads the catalogue and adds a demo staff account, `STAFF01` / `staff123`, and two demo students (print their cards from the **Students** tab to try the kiosk). These are demo data only: change the staff password and remove the demo students before real use.

### How it works day to day

1. **Register:** a student comes to the desk. Staff open **Register Student**, enter the details and passport photo, and print the library ID card.
2. **Borrow:** at the kiosk the student shows the card's QR code, then photographs the books. Each book is read and matched with the catalogue; confident matches are lent at once, uncertain ones go to staff.
3. **Return:** on the kiosk's **Return books** tab the student photographs the books they are bringing back. Each one on loan to them is returned (with any late fine); if the camera is unsure, the student confirms which of their books it is. A book that belongs to someone else is refused and handed to staff.
4. **Records:** in the **Students** tab staff search for a student and open their record: books on loan, returns, fines, and an activity history showing every borrow, return, renewal and fine, and who did it (the kiosk or a named staff member). Staff can also return, renew, lend, take payment or waive a fine from the record.

## Email reminders

Staff can email students whose books are overdue (staff page, **Reminders** tab). The email account's settings live on the computer that runs the app, never in the code, so the password is never uploaded.

1. Sign in to the library's Gmail account and go to https://myaccount.google.com. Search for **App passwords** (2-Step Verification must be on).
2. Give the app a name such as `Library App`. Google shows a 16-letter password: copy it.
3. In the terminal you will run the app from, paste these lines, putting in the real Gmail address and the app password:

```powershell
$env:SMTP_HOST="smtp.gmail.com"
$env:SMTP_PORT="465"
$env:SMTP_SENDER="library.account@gmail.com"
$env:SMTP_APP_PASSWORD="abcdefghijklmnop"
```

4. Run `streamlit run app/main_app.py` from that same terminal.

These settings last until the terminal is closed. To keep them, use `setx SMTP_APP_PASSWORD "..."` (and the same for the other three) and open a new terminal. Never put the app password in a file in this repo, a screenshot or the group chat; if it leaks, delete it at myaccount.google.com and make a new one.

## Update the catalogue

Edit the library sheet, download it as CSV, save it over `data/catalogue.csv`, then:

```powershell
python backend/load_catalogue.py --dry-run    # check the file
python backend/load_catalogue.py              # load it
```

## Book recognition

See `vision/README.md`: live detection, the image matcher (needs a front and spine photo of each book, named like `BK001-A_front.jpg`) and training the detector in Colab (`vision/train_yolo_colab.ipynb`).

## Tests

```powershell
python backend/test_loan.py
python backend/test_catalogue.py
python app/test_cards.py
python app/test_reminders.py
python vision/test_bridge.py
python vision/test_matcher.py
python vision/test_return_photo.py
```

Each prints a line ending in "passed".

## Personal data

Passport photos (`backend/photos/`), the database (`*.db`) and camera crops (`backend/crops/`) stay on the library computer and are listed in `.gitignore`. Never upload them, or real students' details, to GitHub.
