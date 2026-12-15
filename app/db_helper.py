"""App-side helpers for the Self-Service Library app.

All data lives in the backend database (backend/library.db, tables from backend/schema.sql).
This file does not create tables or hold any rules of its own: it calls the backend functions
and turns their rows into the plain dictionaries the Streamlit pages display.
"""
import csv
import io
import sys
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import database as db  # noqa: E402  (backend/database.py)
import email_helper  # noqa: E402  (app/email_helper.py)
import library_card  # noqa: E402  (app/library_card.py)
import load_catalogue  # noqa: E402  (backend/load_catalogue.py)
import loan_logic as loans  # noqa: E402  (backend/loan_logic.py)


# ---------- start-up ----------
def init_db():
    """Create the tables (safe to repeat) and add demo data the first time only."""
    db.initialize_database()
    if not db.get_users() and db.get_staff(username="STAFF01") is None:
        _seed_demo_data()


def _demo_photo(colour):
    """A plain head-and-shoulders silhouette standing in for a passport photo. DEMO ONLY."""
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (300, 360), colour)
    draw = ImageDraw.Draw(image)
    draw.ellipse((95, 60, 205, 170), fill=(235, 235, 240))
    draw.rounded_rectangle((55, 185, 245, 380), 60, fill=(235, 235, 240))
    buffer = io.BytesIO()
    image.save(buffer, "JPEG")
    return buffer.getvalue()


def _seed_demo_data():
    """DEMO DATA ONLY. Replace with the real catalogue, staff and registrations before the library uses the app."""
    db.add_staff("STAFF01", "staff123", "Demo Staff")
    staff = db.get_staff(username="STAFF01")

    # students are registered by staff at the desk (approved at once, card issued)
    _, _, student = db.register_student(staff["id"], "Demo Student One", "stu001@example.com", "08000000001",
                                        "Demo address, Abuja", _demo_photo((96, 165, 250)))
    db.register_student(staff["id"], "Demo Student Two", "stu002@example.com", "08000000002",
                        "Demo address, Abuja", _demo_photo((251, 191, 36)))

    # the real library catalogue (data/catalogue.csv); the students, loans and flags below are demo only
    rows, errors, _ = load_catalogue.read_catalogue(load_catalogue.DEFAULT_CSV)
    if rows and not errors:
        load_catalogue.load(rows)

    # one late return (so the fine rules create a fine) and one book still on loan
    today = date.today()
    loans.borrow_book(student["user_id"], "BK010-A", today=today - timedelta(days=20))
    loans.return_book("BK010-A", today=today)
    loans.borrow_book(student["user_id"], "BK001-A", today=today - timedelta(days=3))

    # one uncertain vision match waiting for staff review
    loans.flag_checkout(student["user_id"], [["BK027-A", 0.54], ["BK028-A", 0.29], ["BK026-A", 0.11]])


# ---------- sign-in and registration ----------
def _photo(photo_path):
    """Path of the stored passport photo as text (for st.image), or None."""
    path = db.photo_file(photo_path)
    return str(path) if path else None


def _user_session(row):
    return {"role": "user", "id": row["id"], "login": row["username"], "user_code": row["user_code"],
            "full_name": row["full_name"] or row["username"], "approval_status": row["status"],
            "qr_token": row["qr_token"], "photo": _photo(row["photo_path"])}


def _staff_session(row):
    return {"role": "staff", "id": row["id"], "login": row["username"], "user_code": row["username"],
            "full_name": row["full_name"] or row["username"], "approval_status": "approved"}


def authenticate(login, password):
    """Return the signed-in person as a dictionary, or None if the login is wrong."""
    role, row = db.authenticate(login, password)
    if role == "staff":
        return _staff_session(row)
    if role == "user":
        return _user_session(row)
    return None


def refresh_session(session):
    """Reload the signed-in person so status changes made by staff show straight away."""
    if session["role"] == "staff":
        row = db.get_staff(staff_id=session["id"])
        return _staff_session(row) if row else None
    row = db.get_user(session["id"])
    return _user_session(row) if row else None


def register_new_user(full_name, username, password, email, phone, address, photo_bytes):
    """Returns (success, message, user_code). Every detail and the passport photo are required;
    the backend checks them. New users start as 'pending' until staff approve them."""
    ok, message, info = db.register_user(username, password, full_name, email, phone, address, photo_bytes)
    return ok, message, info["user_code"] if ok else None


# ---------- users: books and fines ----------
def get_available_copies():
    """Copies on the shelf, as {copy_code: "BK001-A - Title (Shelf 1)"}."""
    return {row["copy_code"]: f"{row['copy_code']} - {row['title']}"
                              + (f", {row['edition']}" if row["edition"] else "") + f" ({row['shelf']})"
            for row in db.get_books() if row["copy_status"] == "available"}


def borrow_copy(user_id, copy_code):
    ok, message, _ = loans.borrow_book(user_id, copy_code)
    return ok, message


def return_copy(copy_code):
    ok, message, _ = loans.return_book(copy_code)
    return ok, message


def renew_loan(loan_id):
    ok, message, _ = loans.renew_loan(loan_id)
    return ok, message


def get_loans_for_user(user_id):
    return [{"id": row["id"], "copy_code": row["copy_code"], "book_title": row["title"],
             "borrowed_date": row["loan_date"], "due_date": row["due_date"],
             "returned_date": row["return_date"],
             "status": "returned" if row["return_date"] else "borrowed"}
            for row in loans.get_user_loans(user_id)]


def _fine_dict(row):
    note = {"unpaid": "Overdue return", "paid": "Paid"}.get(row["status"], f"Waived: {row['waive_reason']}")
    return {"id": row["id"], "user_code": row["user_code"], "book_title": row["title"],
            "copy_code": row["copy_code"], "days_overdue": row["days_overdue"],
            "amount_ngn": row["amount"], "status": row["status"], "note": note}


def get_fines_for_user(user_id):
    return [_fine_dict(row) for row in loans.get_fines(user_id=user_id)]


def pay_fine(fine_id):
    return loans.record_fine_payment(fine_id)


# ---------- staff ----------
def get_pending_users():
    return [{"id": row["id"], "user_code": row["user_code"], "username": row["username"],
             "full_name": row["full_name"], "email": row["email"], "phone": row["phone"],
             "address": row["address"], "photo": _photo(row["photo_path"]), "approval_status": row["status"],
             "registered_at": row["created_at"]} for row in db.get_pending_users()]


def update_user_approval(staff_id, user_id, new_status):
    """new_status is 'approved' or 'deactivated'."""
    return db.set_user_status(staff_id, user_id, new_status)


def get_flagged_checkouts():
    flags = []
    for row in loans.get_flagged_checkouts():
        guesses = [(row[f"guess_{n}"], row[f"title_{n}"], row[f"conf_{n}"]) for n in (1, 2, 3)
                   if row[f"guess_{n}"]]
        crop = db.CROP_DIR / Path(row["image_path"]).name if row["image_path"] else None
        flags.append({"id": row["id"], "user_code": row["user_code"], "full_name": row["full_name"],
                      "created_at": row["created_at"], "guesses": guesses,
                      "image": str(crop) if crop and crop.exists() else None})
    return flags


def confirm_flagged_checkout(staff_id, flag_id, copy_code):
    return loans.confirm_flagged_checkout(staff_id, flag_id, copy_code)


def reject_flagged_checkout(staff_id, flag_id, reason):
    return loans.reject_flagged_checkout(staff_id, flag_id, reason)


def get_unpaid_fines():
    return [_fine_dict(row) for row in loans.get_fines(status="unpaid")]


def waive_fine(staff_id, fine_id, reason):
    return loans.waive_fine(staff_id, fine_id, reason)


def get_all_users():
    return [{"user_code": row["user_code"], "username": row["username"], "full_name": row["full_name"],
             "email": row["email"], "phone": row["phone"], "address": row["address"],
             "status": row["status"], "registered_at": row["created_at"]} for row in db.get_users()]


def get_all_loans():
    return [{"id": row["id"], "user_code": row["user_code"], "book_title": row["title"],
             "copy_code": row["copy_code"], "borrowed_date": row["loan_date"], "due_date": row["due_date"],
             "returned_date": row["return_date"], "renewals": row["renewals"],
             "status": "returned" if row["return_date"] else "borrowed"} for row in loans.get_all_loans()]


def get_all_fines():
    return [_fine_dict(row) for row in loans.get_fines()]


def get_audit_logs():
    return [dict(row) for row in db.get_audit_log()]


# ---------- library cards ----------
def get_card_png(user_id):
    """The user's printable library card as PNG bytes, or None if the user does not exist."""
    row = db.get_user(user_id)
    if row is None:
        return None
    return library_card.make_card(row["full_name"] or row["username"], row["user_code"], row["qr_token"],
                                  db.photo_file(row["photo_path"]))


def get_approved_users():
    return [{"id": row["id"], "user_code": row["user_code"], "full_name": row["full_name"] or row["username"]}
            for row in db.get_users() if row["status"] == "approved"]


def reissue_card(staff_id, user_id):
    ok, message, _ = db.reissue_qr_token(staff_id, user_id)
    return ok, message


# ---------- email reminders ----------
def email_configured():
    return email_helper.is_email_configured()


def get_reminder_targets(overdue_only=True):
    return [{"loan_id": r["loan_id"], "user_code": r["user_code"], "student": r["full_name"],
             "email": r["email"] or "", "book_title": r["title"], "copy_code": r["copy_code"],
             "due_date": r["due_date"], "days_overdue": r["days_overdue"], "fine_so_far_ngn": r["fine_so_far"]}
            for r in loans.get_loans_for_reminders(overdue_only=overdue_only)]


def send_reminders(staff_id, targets):
    """Email each borrower in targets. Returns (sent, problems). Every run is written to the audit log."""
    sent, problems = 0, []
    for row in targets:
        if not row["email"]:
            problems.append(f"{row['user_code']}: no email address on file")
            continue
        subject, body = email_helper.build_loan_reminder_message(
            row["student"], row["book_title"], row["copy_code"], str(row["due_date"])[:10],
            int(row["days_overdue"]), float(row["fine_so_far_ngn"]))
        ok, info = email_helper.send_email(row["email"], subject, body)
        if ok:
            sent += 1
        else:
            problems.append(info)
    connection = db.get_connection()
    db.write_audit(connection, staff_id, "send_reminders", f"loans:{len(targets)}", f"sent {sent} of {len(targets)}")
    connection.commit()
    connection.close()
    return sent, problems


# ---------- staff accounts ----------
def create_staff_account(creator_id, username, password, full_name, email="", department=""):
    return db.create_staff_account(creator_id, username, password, full_name, email, department)


def get_staff_list():
    return [dict(row) for row in db.get_staff_list()]


# ---------- library settings ----------
def get_settings():
    """[(key, label, value, whole number?, min, max)] in the order staff see them."""
    values = db.get_settings()
    return [(key, rule["label"], values.get(key), rule["whole"], rule["min"], rule["max"])
            for key, rule in db.SETTINGS.items()]


def save_settings(staff_id, new_values):
    """Save only the settings that changed. Returns (changed count, problems)."""
    current, changed, problems = db.get_settings(), 0, []
    for key, value in new_values.items():
        if current.get(key) == value:
            continue
        ok, message = db.set_setting(staff_id, key, value)
        if ok:
            changed += 1
        else:
            problems.append(message)
    return changed, problems


# ---------- students: registered and served by staff ----------
def register_student(staff_id, full_name, email, phone, address, photo_bytes):
    """Returns (success, message, user_id)."""
    ok, message, info = db.register_student(staff_id, full_name, email, phone, address, photo_bytes)
    return ok, message, info["user_id"] if ok else None


def find_students(query=""):
    """Students for the records list, with how many books they hold and what they owe."""
    unpaid = {}
    for fine in loans.get_fines(status="unpaid"):
        unpaid[fine["user_id"]] = unpaid.get(fine["user_id"], 0) + fine["amount"]
    holding = {}
    for loan in loans.get_all_loans():
        if not loan["return_date"]:
            holding[loan["user_code"]] = holding.get(loan["user_code"], 0) + 1
    return [{"id": row["id"], "library_id": row["user_code"], "name": row["full_name"] or row["username"],
             "email": row["email"] or "", "phone": row["phone"] or "", "status": row["status"],
             "books_on_loan": holding.get(row["user_code"], 0), "unpaid_fines_ngn": unpaid.get(row["id"], 0)}
            for row in db.search_students(query)]


def get_student_record(user_id):
    """Everything about one student for the record page, or None if not found."""
    row = db.get_user(user_id)
    if row is None:
        return None
    all_loans = get_loans_for_user(user_id)
    return {
        "id": row["id"], "library_id": row["user_code"], "name": row["full_name"] or row["username"],
        "email": row["email"] or "", "phone": row["phone"] or "", "address": row["address"] or "",
        "status": row["status"], "registered": row["created_at"], "photo": _photo(row["photo_path"]),
        "on_loan": [l for l in all_loans if l["status"] == "borrowed"],
        "returned": [l for l in all_loans if l["status"] == "returned"],
        "fines": get_fines_for_user(user_id),
        "history": [dict(h) for h in db.get_user_history(user_id)],
    }


def desk_borrow(staff_id, user_id, copy_code):
    ok, message, _ = loans.borrow_book(user_id, copy_code, confirmed_by=staff_id)
    return ok, message


def desk_return(staff_id, copy_code):
    ok, message, _ = loans.return_book(copy_code, staff_id=staff_id)
    return ok, message


def desk_renew(staff_id, loan_id):
    ok, message, _ = loans.renew_loan(loan_id, staff_id=staff_id)
    return ok, message


def desk_fine_paid(staff_id, fine_id):
    return loans.record_fine_payment(fine_id, staff_id=staff_id)



def verify_card(image_bytes):
    """Staff scan a library card at the desk. Returns (result, user_row):
    'no_card' (no QR code in the photo), 'not_registered' (no student has this card, or it was replaced),
    'inactive' (the student is deactivated) or 'ok'."""
    token = library_card.read_card(image_bytes)
    if token is None:
        return "no_card", None
    connection = db.get_connection()
    try:
        row = connection.execute("SELECT * FROM users WHERE qr_token = ?", (token,)).fetchone()
    finally:
        connection.close()
    if row is None:
        return "not_registered", None
    return ("ok" if row["status"] == "approved" else "inactive"), row
