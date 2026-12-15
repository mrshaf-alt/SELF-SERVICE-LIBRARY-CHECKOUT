"""Self-service checkout kiosk.

Run on the kiosk computer, from the repo root:
    streamlit run app/kiosk.py

1. The student shows their library ID card (QR code) to the camera. The card is required: students
   are registered by library staff, and there is no password sign-in at the kiosk.
2. They place their books under the camera and take one photo.
3. Each book is found, named and borrowed, or sent to staff when the system is unsure.
Returns are on the second tab. Staff use the main app (app/main_app.py) for reviews and fines.
"""
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st
from PIL import Image

APP_DIR = Path(__file__).resolve().parent
VISION_DIR = APP_DIR.parent / "vision"
for folder in (APP_DIR, VISION_DIR):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from db_helper import (  # noqa: E402
    borrow_copy, db, get_available_copies, get_loans_for_user, init_db, loans, return_copy,
)
from library_card import read_card  # noqa: E402
from ui_theme import apply_student_theme, hero_header, status_badge  # noqa: E402

st.set_page_config(page_title="Library Checkout Kiosk", page_icon="📚", layout="wide")
apply_student_theme()
init_db()


@st.cache_resource(show_spinner="Loading book recognition…")
def recognition():
    import kiosk_pipeline
    detector, detector_note = kiosk_pipeline.load_detector()
    matcher, kind, matcher_note = kiosk_pipeline.load_matcher()
    return kiosk_pipeline, detector, matcher, kind, [detector_note, matcher_note]


def finish():
    for key in ("kiosk_user", "results"):
        st.session_state.pop(key, None)


def set_user(row):
    st.session_state.kiosk_user = row["id"]
    st.session_state.pop("results", None)


st.session_state.setdefault("kiosk_user", None)

# ---------- step 1: identify the student ----------
if st.session_state.kiosk_user is None:
    hero_header("📚 Self-Service Checkout", "Step 1 of 2 — hold your library card up to the camera")
    card_photo = st.camera_input("Show the QR code on your library card", key="card_cam")
    if card_photo is not None:
        token = read_card(card_photo.getvalue())
        user = db.get_user_by_qr(token) if token else None
        if token is None:
            st.error("No library card found in the photo. Hold the QR code closer, flat and in good light.")
        elif user is None:
            st.error("This card is not active. It may have been replaced, or the account is not approved yet. "
                     "Please see library staff.")
        else:
            set_user(user)
            st.rerun()

    with st.expander("Camera not working? Upload a photo of your library card instead"):
        card_file = st.file_uploader("Photo of the card (JPG or PNG)", type=["jpg", "jpeg", "png"], key="card_file")
        if card_file is not None:
            token = read_card(card_file.getvalue())
            user = db.get_user_by_qr(token) if token else None
            if user is None:
                st.error("That photo does not show an active library card. Please see library staff.")
            else:
                set_user(user)
                st.rerun()
    st.caption("No library card? Library staff register students and print cards at the desk.")
    st.stop()

# ---------- step 2: books ----------
user = db.get_user(st.session_state.kiosk_user)
if user is None or user["status"] != "approved":
    finish()
    st.rerun()

top_left, top_right = st.columns([5, 1])
with top_left:
    hero_header(f"👋 {user['full_name']}", f"Library ID {user['user_code']} — Step 2 of 2: borrow or return books")
with top_right:
    photo = db.photo_file(user["photo_path"])
    if photo:
        st.image(str(photo), width=120)
    if st.button("Finish", type="primary", width="stretch"):
        finish()
        st.rerun()

on_loan_now = [loan for loan in get_loans_for_user(user["id"]) if loan["status"] == "borrowed"]
owed = sum(f["amount"] for f in loans.get_fines(user_id=user["id"], status="unpaid"))
s1, s2, s3 = st.columns(3)
s1.metric("Books on loan", len(on_loan_now))
s2.metric("Next due date", min((l["due_date"] for l in on_loan_now), default="—"))
s3.metric("Unpaid fines", f"NGN {owed:,.0f}")
if owed:
    st.warning("You have unpaid fines. Please pay at the library desk.")

borrow_tab, return_tab = st.tabs(["Borrow books", "Return books"])

if "kiosk_flash" in st.session_state:
    st.success(st.session_state.pop("kiosk_flash"))

with borrow_tab:
    try:
        pipeline, detector, matcher, kind, notes = recognition()
    except Exception as error:      # a broken install must not stop people borrowing by the list
        pipeline = detector = matcher = None
        notes = [f"Book recognition could not start: {error}"]
    if matcher is None:
        st.warning("Book recognition is not set up on this kiosk yet. Choose your book from the list instead.")
        with st.expander("Why? (for library staff)"):
            st.write(" ".join(n for n in notes if n))
    else:
        st.write("Place your books flat under the camera, covers or spines facing up, not overlapping. "
                 "Then take one photo.")
        books_photo = st.camera_input("Photo of your books", key="books_cam")
        books_file = st.file_uploader("…or upload a photo of the books", type=["jpg", "jpeg", "png"],
                                      key="books_file")
        books_photo = books_photo or books_file
        if books_photo is not None and st.button("Check out these books", type="primary"):
            with st.spinner("Finding and reading each book…"):
                image = Image.open(books_photo).convert("RGB")
                started = time.monotonic()
                st.session_state.results = pipeline.checkout_photo(user["id"], image, detector, matcher)
                st.session_state.took = time.monotonic() - started

        titles = {row["copy_code"]: row["title"] for row in db.get_books()}
        labels = {"borrowed": "✅ Borrowed", "flagged": "🕒 Sent to staff to confirm",
                  "refused": "⛔ Not borrowed", "no_text": "❓ Not recognised", "no_books": "❓ No books found"}
        results = st.session_state.get("results")
        if results:
            rows = []
            for r in results:
                code = (r.get("match") or {}).get("copy_code")
                rows.append({"Book": r["item"],
                             "Title": titles.get(code, "—") if r["status"] == "borrowed" else "—",
                             "Result": labels.get(r["status"], r["status"]),
                             "Details": r["message"]})
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            if st.session_state.get("took") is not None:
                st.caption(f"Checked {len(results)} book(s) in {st.session_state.took:.0f} seconds.")
            if any(r["status"] == "flagged" for r in results):
                st.info("Staff will confirm the books marked 'Sent to staff'. You can take them with you.")
            if any(r["status"] in ("no_text", "no_books", "refused") for r in results):
                st.caption("For books that were not borrowed, retake the photo or use the list below.")

    with st.expander("Choose a book from the list" if matcher else "Borrow by copy code", expanded=matcher is None):
        available = get_available_copies()
        if available:
            with st.form("manual_borrow"):
                code = st.selectbox("Copy code on the book’s sticker", list(available),
                                    format_func=lambda c: available[c])
                if st.form_submit_button("Borrow this book"):
                    ok, message = borrow_copy(user["id"], code)
                    (st.success if ok else st.error)(message)
        else:
            st.info("No copies are on the shelf right now.")

with return_tab:
    on_loan = [loan for loan in get_loans_for_user(user["id"]) if loan["status"] == "borrowed"]
    if not on_loan:
        st.info("You have no books to return.")
    for loan in on_loan:
        col_a, col_b = st.columns([4, 1])
        col_a.markdown(f"**{loan['book_title']}** <code>{loan['copy_code']}</code> &nbsp; {status_badge('borrowed')}"
                       f"<br><small>Due {loan['due_date']}</small>", unsafe_allow_html=True)
        if col_b.button("Return", key=f"kret_{loan['id']}"):
            ok, message = return_copy(loan["copy_code"])
            if ok:
                st.session_state.kiosk_flash = f"Returned {loan['book_title']}. {message}"
                st.rerun()
            st.error(message)
    fines = [f for f in loans.get_fines(user_id=user["id"], status="unpaid")]
    if fines:
        total = sum(f["amount"] for f in fines)
        st.warning(f"You have unpaid fines of NGN {total:,.0f}. Please pay at the library desk.")

with st.expander("Kiosk setup (for staff)"):
    try:
        _, detector, matcher, kind, notes = recognition()
        for note in notes:
            st.write("•", note)
    except Exception as error:      # show setup problems instead of breaking the kiosk
        st.write("Book recognition could not load:", error)
