"""Self-service checkout kiosk.

Run on the kiosk computer, from the repo root:
    streamlit run app/kiosk.py

1. The student shows their library ID card (QR code) to the camera. The card is required: students
   are registered by library staff, and there is no password sign-in at the kiosk.
2. They place their books under the camera and take one photo.
3. Each book is found, named and borrowed, or sent to staff when the system is unsure.
Returns are on the second tab. Staff use the main app (app/main_app.py) for reviews and fines.
Append ?debug=1 to the URL to view kiosk detector/matcher diagnostics.
"""
import html
import sys
import time
from pathlib import Path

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
from ui_theme import apply_student_theme, status_badge  # noqa: E402

st.set_page_config(page_title="Library Checkout Kiosk", page_icon="📚", layout="wide")
apply_student_theme()
init_db()


def apply_kiosk_polish():
    """Clean, high-contrast kiosk styling scoped to app/kiosk.py (leaves staff app untouched)."""
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 1.4rem !important;
            padding-bottom: 2rem !important;
            max-width: 1180px;
        }
        /* Top kiosk bar */
        .kiosk-header {
            background: linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #1d4ed8 100%);
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-radius: 16px;
            padding: 18px 24px;
            margin-bottom: 18px;
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 14px;
        }
        .kiosk-title {
            color: #ffffff !important;
            font-size: 1.35rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            margin: 0;
        }
        .kiosk-subtitle {
            color: #cbd5e1 !important;
            font-size: 0.9rem;
            margin: 2px 0 0 0;
        }
        /* 2-step pill bar */
        .stepper {
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .step-pill {
            padding: 6px 14px;
            border-radius: 999px;
            font-size: 0.82rem;
            font-weight: 600;
            border: 1px solid rgba(255, 255, 255, 0.22);
            color: #cbd5e1 !important;
            background: rgba(15, 23, 42, 0.45);
        }
        .step-pill.active {
            background: #2563eb;
            border-color: #60a5fa;
            color: #ffffff !important;
        }
        .step-pill.done {
            background: #059669;
            border-color: #34d399;
            color: #ffffff !important;
        }
        .step-arrow {
            color: #94a3b8;
            font-weight: 700;
        }
        /* Guide & surface cards */
        .kiosk-card {
            background: rgba(148, 163, 184, 0.08);
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-radius: 14px;
            padding: 18px 20px;
            margin-bottom: 12px;
        }
        .kiosk-card h3 {
            margin: 0 0 10px 0;
            font-size: 1.05rem;
            font-weight: 700;
        }
        .guide-row {
            display: flex;
            align-items: flex-start;
            gap: 12px;
            margin-bottom: 12px;
        }
        .guide-row:last-child {
            margin-bottom: 0;
        }
        .guide-num {
            min-width: 26px;
            height: 26px;
            border-radius: 999px;
            background: #2563eb;
            color: #ffffff !important;
            font-size: 0.82rem;
            font-weight: 700;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            margin-top: 1px;
        }
        .guide-text {
            font-size: 0.92rem;
            line-height: 1.4;
        }
        /* Student summary strip */
        .student-strip {
            background: rgba(148, 163, 184, 0.09);
            border: 1px solid rgba(148, 163, 184, 0.24);
            border-radius: 14px;
            padding: 14px 18px;
            margin-bottom: 16px;
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
        }
        .student-meta {
            display: flex;
            align-items: center;
            gap: 14px;
        }
        .student-avatar {
            width: 44px;
            height: 44px;
            border-radius: 999px;
            background: linear-gradient(135deg, #2563eb, #4f46e5);
            color: #ffffff !important;
            font-weight: 700;
            font-size: 1rem;
            display: inline-flex;
            align-items: center;
            justify-content: center;
        }
        .student-name {
            font-size: 1.1rem;
            font-weight: 700;
            margin: 0;
        }
        .student-id {
            font-size: 0.84rem;
            opacity: 0.8;
            margin: 0;
        }
        .mini-stats {
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
        }
        .mini-stat {
            background: rgba(148, 163, 184, 0.12);
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-radius: 10px;
            padding: 6px 12px;
            font-size: 0.82rem;
        }
        .mini-stat strong {
            font-size: 0.92rem;
            margin-left: 4px;
        }
        /* Checkout result cards */
        .result-card {
            border-radius: 12px;
            padding: 14px 16px;
            margin-bottom: 10px;
            border: 1px solid rgba(148, 163, 184, 0.26);
            background: rgba(148, 163, 184, 0.08);
            border-left-width: 5px;
        }
        .result-card.borrowed { border-left-color: #10b981; }
        .result-card.flagged  { border-left-color: #f59e0b; }
        .result-card.failed   { border-left-color: #ef4444; }
        .result-top {
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 8px;
            margin-bottom: 4px;
        }
        .result-title {
            font-weight: 700;
            font-size: 0.98rem;
        }
        .result-detail {
            font-size: 0.86rem;
            opacity: 0.86;
            margin: 0;
        }
        .empty-results {
            border: 1.5px dashed rgba(148, 163, 184, 0.35);
            border-radius: 14px;
            padding: 36px 20px;
            text-align: center;
            opacity: 0.82;
            font-size: 0.92rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_kiosk_header(step: int, subtitle: str):
    s1_cls = "active" if step == 1 else "done"
    s2_cls = "active" if step == 2 else ""
    s1_txt = "1. Scan Library ID" if step == 1 else "✓ 1. ID Verified"
    st.markdown(
        f"""
        <div class="kiosk-header">
            <div>
                <div class="kiosk-title">📚 Self-Service Library Checkout</div>
                <div class="kiosk-subtitle">{html.escape(subtitle)}</div>
            </div>
            <div class="stepper">
                <span class="step-pill {s1_cls}">{s1_txt}</span>
                <span class="step-arrow">→</span>
                <span class="step-pill {s2_cls}">2. Scan Books</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


apply_kiosk_polish()


@st.cache_resource(show_spinner="Loading book recognition…")
def recognition():
    import kiosk_pipeline
    detector, detector_note = kiosk_pipeline.load_detector()
    matcher, kind, matcher_note = kiosk_pipeline.load_matcher()
    return kiosk_pipeline, detector, matcher, kind, [detector_note, matcher_note]


def finish():
    for key in ("kiosk_user", "results", "took"):
        st.session_state.pop(key, None)


def set_user(row):
    st.session_state.kiosk_user = row["id"]
    st.session_state.pop("results", None)
    st.session_state.pop("took", None)


st.session_state.setdefault("kiosk_user", None)
show_debug = str(st.query_params.get("debug", "")).lower() in ("1", "true", "yes")

# ---------- step 1: identify the student ----------
if st.session_state.kiosk_user is None:
    render_kiosk_header(1, "Hold your student library card under the camera to start")

    cam_col, info_col = st.columns([1.35, 1], gap="large")
    with cam_col:
        card_photo = st.camera_input("Scan your library card QR code", key="card_cam")
        if card_photo is not None:
            token = read_card(card_photo.getvalue())
            user = db.get_user_by_qr(token) if token else None
            if token is None:
                st.error("No library card found in the photo. Hold the QR code closer, flat and in good light.")
            elif user is None:
                st.error(
                    "This card is not active. It may have been replaced, or the account is not approved yet. "
                    "Please see library staff."
                )
            else:
                set_user(user)
                st.rerun()

    with info_col:
        st.markdown(
            """
            <div class="kiosk-card">
                <h3>How self-checkout works</h3>
                <div class="guide-row">
                    <span class="guide-num">1</span>
                    <div class="guide-text"><strong>Verify your ID:</strong> Hold your library card QR code under the camera. No password needed.</div>
                </div>
                <div class="guide-row">
                    <span class="guide-num">2</span>
                    <div class="guide-text"><strong>Place your books:</strong> Lay one or more books flat under the camera with covers facing up.</div>
                </div>
                <div class="guide-row">
                    <span class="guide-num">3</span>
                    <div class="guide-text"><strong>Collect & go:</strong> Your loan is logged automatically with your due date.</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        with st.expander("Camera not working? Upload a card photo instead"):
            card_file = st.file_uploader("Photo of the card (JPG or PNG)", type=["jpg", "jpeg", "png"], key="card_file")
            if card_file is not None:
                token = read_card(card_file.getvalue())
                user = db.get_user_by_qr(token) if token else None
                if user is None:
                    st.error("That photo does not show an active library card. Please see library staff.")
                else:
                    set_user(user)
                    st.rerun()
        st.caption("No library card yet? Library staff register students and print cards at the desk.")
    st.stop()

# ---------- step 2: books ----------
user = db.get_user(st.session_state.kiosk_user)
if user is None or user["status"] != "approved":
    finish()
    st.rerun()

render_kiosk_header(2, "Place your books under the camera to borrow, or switch to Return books")

on_loan_now = [loan for loan in get_loans_for_user(user["id"]) if loan["status"] == "borrowed"]
owed = sum(f["amount"] for f in loans.get_fines(user_id=user["id"], status="unpaid"))
next_due = min((l["due_date"] for l in on_loan_now), default="—")
initials = "".join(part[0].upper() for part in str(user["full_name"]).split()[:2]) or "ST"

strip_col, finish_col = st.columns([5.2, 1], vertical_alignment="center")
with strip_col:
    st.markdown(
        f"""
        <div class="student-strip">
            <div class="student-meta">
                <div class="student-avatar">{html.escape(initials)}</div>
                <div>
                    <div class="student-name">{html.escape(user['full_name'])}</div>
                    <div class="student-id">Library ID: <strong>{html.escape(user['user_code'])}</strong></div>
                </div>
            </div>
            <div class="mini-stats">
                <div class="mini-stat">On loan<strong>{len(on_loan_now)}</strong></div>
                <div class="mini-stat">Next due<strong>{html.escape(str(next_due))}</strong></div>
                <div class="mini-stat">Fines<strong>NGN {owed:,.0f}</strong></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with finish_col:
    if st.button("Finish", type="primary", use_container_width=True):
        finish()
        st.rerun()

if owed:
    st.warning("You have unpaid fines. Please pay at the library desk.")

borrow_tab, return_tab = st.tabs(["📖 Borrow books", "↩️ Return books"])

if "flash" in st.session_state:
    st.success(st.session_state.pop("flash"))

with borrow_tab:
    try:
        pipeline, detector, matcher, kind, notes = recognition()
    except Exception:  # a broken install must not stop people borrowing by the list
        pipeline = detector = matcher = None
        notes = []

    if matcher is None:
        st.warning("Book recognition is not set up on this kiosk yet. Choose your book from the list below.")
    else:
        left_col, right_col = st.columns([1.2, 1], gap="large")
        with left_col:
            books_photo = st.camera_input(
                "Place books flat under the camera (covers or spines facing up)",
                key="books_cam",
            )
            with st.expander("…or upload a photo of the books"):
                books_file = st.file_uploader(
                    "Upload book photo (JPG or PNG)",
                    type=["jpg", "jpeg", "png"],
                    key="books_file",
                )
            active_photo = books_photo or books_file
            if active_photo is not None:
                if st.button("Check out these books", type="primary", use_container_width=True):
                    with st.spinner("Detecting and matching your books…"):
                        image = Image.open(active_photo).convert("RGB")
                        started = time.monotonic()
                        st.session_state.results = pipeline.checkout_photo(user["id"], image, detector, matcher)
                        st.session_state.took = time.monotonic() - started

        with right_col:
            st.markdown("#### Checkout summary")
            titles = {row["copy_code"]: row["title"] for row in db.get_books()}
            status_meta = {
                "borrowed": ("borrowed", "approved", "✅ Borrowed"),
                "flagged": ("flagged", "pending", "🕒 Sent to staff"),
                "refused": ("failed", "rejected", "⛔ Not borrowed"),
                "no_text": ("failed", "rejected", "❓ Not recognised"),
                "no_books": ("failed", "rejected", "❓ No books found"),
            }
            results = st.session_state.get("results")
            if not results:
                st.markdown(
                    """
                    <div class="empty-results">
                        Take a photo of your book(s) on the left and click
                        <strong>Check out these books</strong>.<br><br>
                        Matched titles and due dates will appear here.
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            else:
                for r in results:
                    code = (r.get("match") or {}).get("copy_code")
                    title = titles.get(code, r["item"]) if r["status"] == "borrowed" else r["item"]
                    card_cls, badge_cls, label = status_meta.get(r["status"], ("failed", "rejected", r["status"]))
                    code_html = f" &nbsp;<code>{html.escape(code)}</code>" if (code and r["status"] == "borrowed") else ""
                    st.markdown(
                        f"""
                        <div class="result-card {card_cls}">
                            <div class="result-top">
                                <span class="result-title">{html.escape(str(title))}{code_html}</span>
                                <span class="badge badge-{badge_cls}">{html.escape(label)}</span>
                            </div>
                            <p class="result-detail">{html.escape(str(r['message']))}</p>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                if st.session_state.get("took") is not None:
                    st.caption(f"Checked {len(results)} book(s) in {st.session_state.took:.1f}s.")
                if any(r["status"] == "flagged" for r in results):
                    st.info("Staff will confirm any book marked 'Sent to staff'. You can still take it with you.")
                if any(r["status"] in ("no_text", "no_books", "refused") for r in results):
                    st.caption("Try better lighting, retake the photo, or pick the book from the list below.")

    with st.expander("Choose a book from the list" if matcher else "Borrow by copy code", expanded=matcher is None):
        available = get_available_copies()
        if available:
            with st.form("manual_borrow"):
                code = st.selectbox(
                    "Copy code on the book's sticker",
                    list(available),
                    format_func=lambda c: available[c],
                )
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
        col_a, col_b = st.columns([4.5, 1], vertical_alignment="center")
        col_a.markdown(
            f"""
            <div class="item-card">
                <strong>{html.escape(loan['book_title'])}</strong> &nbsp;<code>{html.escape(loan['copy_code'])}</code>
                &nbsp; {status_badge('borrowed')}<br>
                <small>Due {html.escape(str(loan['due_date']))}</small>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if col_b.button("Return", key=f"kret_{loan['id']}", use_container_width=True):
            ok, message = return_copy(loan["copy_code"])
            if ok:
                st.session_state.flash = f"Returned {loan['book_title']}. {message}"
                st.rerun()
            st.error(message)
    fines = [f for f in loans.get_fines(user_id=user["id"], status="unpaid")]
    if fines:
        total = sum(f["amount"] for f in fines)
        st.warning(f"You have unpaid fines of NGN {total:,.0f}. Please pay at the library desk.")

if show_debug:
    with st.expander("Kiosk setup (debug)", expanded=True):
        try:
            _, detector, matcher, kind, notes = recognition()
            for note in notes:
                st.write("•", note)
        except Exception as error:
            st.write("Book recognition could not load:", error)
