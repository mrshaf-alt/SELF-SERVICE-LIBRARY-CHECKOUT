import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st
from PIL import Image
from db_helper import (
    confirm_flagged_checkout,
    desk_borrow,
    desk_fine_paid,
    desk_renew,
    desk_return,
    find_students,
    get_available_copies,
    get_student_record,
    register_student,
    create_staff_account,
    email_configured,
    get_all_fines,
    get_all_loans,
    get_all_users,
    get_approved_users,
    get_audit_logs,
    get_card_png,
    get_flagged_checkouts,
    get_pending_users,
    get_reminder_targets,
    get_settings,
    get_staff_list,
    get_unpaid_fines,
    reissue_card,
    save_settings,
    send_reminders,
    reject_flagged_checkout,
    update_user_approval,
    verify_card,
    waive_fine,
)
from ui_theme import hero_header, stat_card, status_badge


def _act(result):
    """Show the backend's message; refresh the page when the action worked."""
    ok, message = result
    if ok:
        st.session_state.flash = message
        st.rerun()
    else:
        st.error(message)


def render_staff_dashboard(staff_user: dict):
    staff_id = staff_user["id"]
    hero_header(
        "📚 Library Staff Control Center",
        f"Welcome back, {staff_user['full_name']} ({staff_user['user_code']}) — Register students, issue cards, "
        "manage loans, fines & records",
    )

    students = find_students()
    flagged = get_flagged_checkouts()
    unpaid_fines = get_unpaid_fines()
    all_loans = get_all_loans()
    active_borrows = [l for l in all_loans if l["status"] == "borrowed"]

    m1, m2, m3, m4 = st.columns(4)
    with m1:
        stat_card("Registered Students", str(len(students)), "amber")
    with m2:
        stat_card("Flagged Checkouts", str(len(flagged)), "purple")
    with m3:
        stat_card("Unpaid Fines", str(len(unpaid_fines)), "pink")
    with m4:
        stat_card("Active Borrowed Books", str(len(active_borrows)), "green")

    tabD, tab1, tab0, tab2, tab3, tab7, tab6, tab8, tab9, tab4, tab5 = st.tabs(
        ["Desk Checkout", "Students", "Register Student", "Low-Confidence Review", "Fine Waivers", "Reminders", "Library Cards",
         "Staff Accounts", "Library Settings", "All System Records", "Audit Log"]
    )

    with tabD:
        render_desk_checkout(staff_id)

    with tab1:
        render_student_records(staff_id)

    with tab0:
        render_register_student(staff_id)

    with tab2:
        st.subheader("Low-Confidence Book Match Review")
        st.write("The camera was not sure which book this was. Pick the right copy to log the loan, or reject it.")
        if not flagged:
            st.success("No low-confidence checkouts waiting for review.")
        else:
            for item in flagged:
                guesses = "<br>".join(
                    f"{rank}. {code} {title or '(not in catalogue)'} (<b>{conf * 100:.1f}%</b>)"
                    for rank, (code, title, conf) in enumerate(item["guesses"], start=1)
                )
                photo_col, details_col = st.columns([1, 5])
                with photo_col:
                    if item["image"]:
                        st.image(item["image"], caption="Camera photo", width=130)
                    else:
                        st.caption("No photo saved")
                details_col.markdown(
                    f"""
                    <div class="item-card">
                        <strong>Checkout #{item['id']}</strong> — {item['full_name']} <code>{item['user_code']}</code><br>
                        <small style="color:#4b5563;">Best guesses:<br>{guesses}</small>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                options = {code: f"{code} - {title or '(not in catalogue)'}" for code, title, _ in item["guesses"]}
                choice = st.selectbox("Select the actual book:", options=list(options),
                                      format_func=lambda code, o=options: o[code], key=f"book_select_{item['id']}")
                reason = st.text_input("Reason if rejecting:", key=f"reject_reason_{item['id']}",
                                       placeholder="e.g., Book not in the photo")
                col1, col2, _ = st.columns([1, 1, 4])
                with col1:
                    if st.button("Confirm Book", key=f"confirm_{item['id']}"):
                        _act(confirm_flagged_checkout(staff_id, item["id"], choice))
                with col2:
                    if st.button("Reject", key=f"reject_{item['id']}"):
                        _act(reject_flagged_checkout(staff_id, item["id"], reason))
                st.divider()

    with tab3:
        st.subheader("Unpaid Fines & Waivers")
        if not unpaid_fines:
            st.success("No unpaid fines right now.")
        else:
            for f in unpaid_fines:
                st.markdown(
                    f"""
                    <div class="item-card">
                        <strong>Fine #{f['id']}</strong> — Student: <code>{f['user_code']}</code> &nbsp;
                        {status_badge(f['status'])}<br>
                        Book: <em>{f['book_title']}</em> • Overdue: <b>{f['days_overdue']} day(s)</b> •
                        Amount: <b style="color:#dc2626;">NGN {f['amount_ngn']:,.2f}</b>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                reason = st.text_input(
                    "Reason for waiving fine (required):",
                    key=f"reason_{f['id']}",
                    placeholder="e.g., First-time late return or system delay",
                )
                if st.button("Waive Fine", key=f"waive_{f['id']}"):
                    _act(waive_fine(staff_id, f["id"], reason))

    with tab4:
        st.subheader("All Library System Records")

        st.markdown("#### 1. Registered Users & Approval Status")
        users = get_all_users()
        if users:
            st.dataframe(pd.DataFrame(users), width="stretch")
        else:
            st.info("No registered users yet.")

        st.markdown("#### 2. Borrowed & Returned Books")
        if all_loans:
            st.dataframe(pd.DataFrame(all_loans), width="stretch")
        else:
            st.info("No loan records yet.")

        st.markdown("#### 3. All Fines (Unpaid, Paid & Waived)")
        all_fines = get_all_fines()
        if all_fines:
            st.dataframe(pd.DataFrame(all_fines), width="stretch")
        else:
            st.info("No fine records yet.")

    with tab6:
        st.subheader("Library Cards")
        st.write("Print a card for each approved student. The QR code on it signs them in at the checkout kiosk.")
        approved = get_approved_users()
        if not approved:
            st.info("No approved students yet. Approve a registration first.")
        else:
            people = {u["id"]: f"{u['full_name']} ({u['user_code']})" for u in approved}
            chosen = st.selectbox("Student", list(people), format_func=lambda i: people[i], key="card_user")
            card = get_card_png(chosen)
            st.image(card, caption="Card preview", width=480)
            code = next(u["user_code"] for u in approved if u["id"] == chosen)
            st.download_button("Download card (PNG, print at 85.6 x 54 mm)", card,
                               file_name=f"library-card-{code}.png", mime="image/png", key=f"dl_{chosen}")
            with st.expander("Card lost or stolen?"):
                st.write("Issuing a new card cancels the old one straight away. Print and give the new card.")
                sure = st.checkbox("Yes, cancel the old card", key=f"sure_{chosen}")
                if st.button("Issue new card", key=f"reissue_{chosen}", disabled=not sure):
                    _act(reissue_card(staff_id, chosen))

    with tab7:
        st.subheader("Return and Overdue Reminders")
        st.write("Email students whose books are overdue, or remind everyone with a book out.")
        if not email_configured():
            st.info("Email is not set up on this computer yet, so nothing can be sent. "
                    "See “Email reminders” in README.md (SMTP_HOST, SMTP_PORT, SMTP_SENDER, SMTP_APP_PASSWORD).")
        overdue_only = st.checkbox("Only books that are overdue", value=True, key="reminder_overdue_only")
        targets = get_reminder_targets(overdue_only)
        if not targets:
            st.success("No overdue books right now." if overdue_only else "No books are out right now.")
        else:
            st.dataframe(pd.DataFrame(targets), width="stretch", hide_index=True)
            missing = sum(1 for t in targets if not t["email"])
            if missing:
                st.caption(f"{missing} borrower(s) have no email address on file and will be skipped.")
            if st.button(f"Send {len(targets)} reminder email(s)", key="send_reminders_btn",
                         disabled=not email_configured()):
                with st.spinner("Sending…"):
                    sent, problems = send_reminders(staff_id, targets)
                (st.success if sent else st.warning)(f"Sent {sent} of {len(targets)} reminder email(s).")
                for problem in problems:
                    st.warning(problem)

    with tab8:
        st.subheader("Staff Accounts")
        staff_rows = get_staff_list()
        st.dataframe(pd.DataFrame(staff_rows).drop(columns=["id"]), width="stretch", hide_index=True)
        st.markdown("#### Add a staff member")
        st.caption("Only signed-in staff can add staff. The new person signs in with the username and password set here.")
        with st.form("add_staff_form", clear_on_submit=True):
            new_name = st.text_input("Full name")
            new_username = st.text_input("Staff username", placeholder="e.g. STAFF02")
            new_email = st.text_input("Email address (optional)", placeholder="name@example.com")
            new_dept = st.text_input("Department or role (optional)", placeholder="e.g. Circulation desk")
            new_password = st.text_input("Password (at least 8 characters)", type="password")
            if st.form_submit_button("Create staff account"):
                ok, message = create_staff_account(staff_id, new_username, new_password, new_name, new_email, new_dept)
                if ok:
                    st.session_state.flash = message
                    st.rerun()
                st.error(message)

    with tab9:
        st.subheader("Library Settings")
        st.write("The library’s borrowing rules. Changes apply to new loans and returns from now on; "
                 "loans already made keep their due dates.")
        st.caption("The starting values are placeholders. Replace them with the library’s official rules.")
        with st.form("settings_form"):
            entered = {}
            for key, label, value, whole, low, high in get_settings():
                if whole:
                    entered[key] = st.number_input(label, min_value=int(low), max_value=int(high),
                                                   value=int(value), step=1, key=f"set_{key}")
                else:
                    step = 0.01 if high <= 1 else 50.0
                    entered[key] = st.number_input(label, min_value=float(low), max_value=float(high),
                                                   value=float(value), step=step, key=f"set_{key}")
            if st.form_submit_button("Save settings"):
                changed, problems = save_settings(staff_id, entered)
                for problem in problems:
                    st.error(problem)
                if not problems:
                    st.session_state.flash = (f"Saved {changed} change(s). Each is recorded in the audit log."
                                              if changed else "Nothing changed.")
                    st.rerun()

    with tab5:
        st.subheader("System Audit Log")
        logs = get_audit_logs()
        if not logs:
            st.info("No actions recorded yet.")
        else:
            st.dataframe(pd.DataFrame(logs), width="stretch")


# ---------- register a student (staff only) ----------
def render_register_student(staff_id):
    st.subheader("Register a Student")
    st.write("Students are registered here by library staff. The account is approved straight away and a "
             "library ID card with a QR code is issued. The student uses the card at the kiosk to borrow books.")
    with st.form("register_student_form", clear_on_submit=False):
        full_name = st.text_input("Full name")
        email = st.text_input("Email address", placeholder="name@example.com")
        phone = st.text_input("Phone number", placeholder="08012345678")
        address = st.text_area("Home address", placeholder="House number, street, area, city")
        uploaded = st.file_uploader("Passport photo (JPG or PNG, max 5 MB)", type=["jpg", "jpeg", "png"],
                                    key="reg_staff_upload")
        submitted = st.form_submit_button("Register student and issue card", type="primary")

    st.session_state.setdefault("reg_staff_camera", False)
    label = "🔴 Turn camera off" if st.session_state.reg_staff_camera else "📷 Take the photo with the camera instead"
    if st.button(label, key="reg_staff_camera_toggle"):
        st.session_state.reg_staff_camera = not st.session_state.reg_staff_camera
        st.rerun()
    snapshot = st.camera_input("Passport photo", key="reg_staff_cam") if st.session_state.reg_staff_camera else None

    if submitted:
        photo = snapshot or uploaded
        ok, message, user_id = register_student(staff_id, full_name, email, phone, address,
                                                photo.getvalue() if photo is not None else None)
        if ok:
            st.session_state.last_registered = user_id
            st.session_state.reg_staff_camera = False
            st.success(message)
        else:
            st.error(message)

    new_id = st.session_state.get("last_registered")
    if new_id:
        record = get_student_record(new_id)
        if record:
            st.markdown(f"#### Library ID card for {record['name']}")
            card = get_card_png(new_id)
            st.image(card, width=460)
            st.download_button("Download card to print (PNG, 85.6 x 54 mm)", card,
                               file_name=f"library-card-{record['library_id']}.png", mime="image/png",
                               key=f"dl_new_{new_id}")
            if st.button("Register another student", key="reg_another"):
                st.session_state.pop("last_registered", None)
                st.rerun()


# ---------- student records ----------
def render_student_records(staff_id):
    st.subheader("Student Records")
    query = st.text_input("Search by name, Library ID, email or phone", key="student_search")
    found = find_students(query)
    if not found:
        st.info("No students found." if query else "No students yet. Register one in the Register Student tab.")
        return
    table = pd.DataFrame(found).drop(columns=["id"])
    st.dataframe(table, width="stretch", hide_index=True)

    people = {s["id"]: f"{s['name']} ({s['library_id']})" for s in found}
    chosen = st.selectbox("Open a student’s record", list(people), format_func=lambda i: people[i],
                          key="student_open")
    record = get_student_record(chosen)
    if record is None:
        return
    st.divider()

    photo_col, info_col, card_col = st.columns([1, 3, 2])
    with photo_col:
        if record["photo"]:
            st.image(record["photo"], width=130)
    with info_col:
        st.markdown(f"### {record['name']}")
        st.markdown(f"**Library ID:** `{record['library_id']}` &nbsp; {status_badge(record['status'])}",
                    unsafe_allow_html=True)
        st.write(f"**Email:** {record['email']}  \n**Phone:** {record['phone']}  \n"
                 f"**Address:** {record['address']}  \n**Registered:** {record['registered']}")
    with card_col:
        st.download_button("Download library card", get_card_png(record["id"]),
                           file_name=f"library-card-{record['library_id']}.png", mime="image/png",
                           key=f"dl_card_{record['id']}")
        if record["status"] == "approved":
            if st.button("Deactivate this student", key=f"deact_{record['id']}"):
                _act(update_user_approval(staff_id, record["id"], "deactivated"))
        else:
            if st.button("Reactivate this student", key=f"react_{record['id']}"):
                _act(update_user_approval(staff_id, record["id"], "approved"))

    unpaid = [f for f in record["fines"] if f["status"] == "unpaid"]
    c1, c2, c3 = st.columns(3)
    with c1:
        stat_card("Books on loan", str(len(record["on_loan"])), "blue")
    with c2:
        stat_card("Books returned", str(len(record["returned"])), "purple")
    with c3:
        owed = sum(f["amount_ngn"] for f in unpaid)
        stat_card("Unpaid fines", f"NGN {owed:,.0f}", "pink" if owed else "green")

    st.markdown("#### Books on loan")
    if not record["on_loan"]:
        st.write("None right now.")
    for loan in record["on_loan"]:
        a, b, c = st.columns([4, 1, 1])
        a.markdown(f"**{loan['book_title']}** `{loan['copy_code']}` — borrowed {loan['borrowed_date']}, "
                   f"due **{loan['due_date']}**")
        if b.button("Return", key=f"rec_ret_{loan['id']}"):
            _act(desk_return(staff_id, loan["copy_code"]))
        if c.button("Renew", key=f"rec_ren_{loan['id']}"):
            _act(desk_renew(staff_id, loan["id"]))

    if record["status"] == "approved":
        with st.expander("Borrow a book for this student at the desk"):
            available = get_available_copies()
            if available:
                code = st.selectbox("Book copy", list(available), format_func=lambda c: available[c],
                                    key=f"rec_pick_{record['id']}")
                if st.button("Lend this book", key=f"rec_lend_{record['id']}"):
                    _act(desk_borrow(staff_id, record["id"], code))
            else:
                st.info("No copies are on the shelf right now.")

    st.markdown("#### Fines")
    if not record["fines"]:
        st.write("No fines.")
    for fine in record["fines"]:
        a, b, c = st.columns([4, 1, 2])
        a.markdown(f"**{fine['book_title']}** — {fine['days_overdue']} day(s) late, NGN {fine['amount_ngn']:,.0f} "
                   f"&nbsp; {status_badge(fine['status'])}", unsafe_allow_html=True)
        if fine["status"] == "unpaid":
            if b.button("Mark paid", key=f"rec_paid_{fine['id']}"):
                _act(desk_fine_paid(staff_id, fine["id"]))
            reason = c.text_input("Waive reason", key=f"rec_wr_{fine['id']}", label_visibility="collapsed",
                                  placeholder="Reason to waive")
            if c.button("Waive", key=f"rec_waive_{fine['id']}"):
                _act(waive_fine(staff_id, fine["id"], reason))

    st.markdown("#### Returned books")
    if record["returned"]:
        st.dataframe(pd.DataFrame(record["returned"])[["book_title", "copy_code", "borrowed_date", "due_date",
                                                       "returned_date"]], width="stretch", hide_index=True)
    else:
        st.write("No returns yet.")

    st.markdown("#### Activity history")
    st.caption("Every registration, card, borrow, return, renewal and fine for this student, and who did it.")
    if record["history"]:
        st.dataframe(pd.DataFrame(record["history"]), width="stretch", hide_index=True)



# ---------- desk checkout: scan the card, then photograph the books ----------
VISION_DIR = Path(__file__).resolve().parent.parent / "vision"


@st.cache_resource(show_spinner="Loading book recognition…")
def _recognition():
    if str(VISION_DIR) not in sys.path:
        sys.path.insert(0, str(VISION_DIR))
    import kiosk_pipeline
    detector, detector_note = kiosk_pipeline.load_detector()
    matcher, _kind, matcher_note = kiosk_pipeline.load_matcher()
    return kiosk_pipeline, detector, matcher, [detector_note, matcher_note]


def _desk_clear():
    for key in ("desk_user", "desk_results", "desk_took"):
        st.session_state.pop(key, None)


def render_desk_checkout(staff_id):
    st.subheader("Desk Checkout")
    st.write("Ask the student for their library ID card and scan it. A registered student can then borrow: "
             "photograph their books and each one is matched with the catalogue and lent to them.")
    st.session_state.setdefault("desk_user", None)

    # ---- step 1: verify the card ----
    if st.session_state.desk_user is None:
        st.markdown("#### Step 1 — Scan the library ID card")
        use_camera = st.toggle("Use the camera", key="desk_card_camera")
        card = (st.camera_input("Hold the QR code on the card up to the camera", key="desk_card_cam")
                if use_camera else
                st.file_uploader("…or upload a photo of the card (JPG or PNG)", type=["jpg", "jpeg", "png"],
                                 key="desk_card_file"))
        if card is not None:
            result, row = verify_card(card.getvalue())
            if result == "ok":
                st.session_state.desk_user = row["id"]
                st.session_state.pop("desk_results", None)
                st.rerun()
            elif result == "no_card":
                st.error("No library card found in the photo. Hold the QR code closer, flat and in good light.")
            elif result == "inactive":
                st.error(f"This card belongs to {row['full_name']} ({row['user_code']}), but the student is "
                         "deactivated. Reactivate them in the Students tab before lending.")
            else:
                st.error("This card is not registered. It may be an old card that was replaced.")
                st.info("Not registered yet? Open the **Register Student** tab to register the student and "
                        "print their card. If they lost their card, find them in the **Students** tab and "
                        "reprint it.")
        st.caption("No card? Search for the student by name in the Students tab, or register them.")
        return

    # ---- step 2: the student's details ----
    record = get_student_record(st.session_state.desk_user)
    if record is None or record["status"] != "approved":
        _desk_clear()
        st.rerun()
    st.success("Card verified — registered student.")
    photo_col, info_col, done_col = st.columns([1, 4, 1])
    with photo_col:
        if record["photo"]:
            st.image(record["photo"], width=120)
    with info_col:
        st.markdown(f"### {record['name']}")
        st.markdown(f"**Library ID:** `{record['library_id']}` &nbsp; {status_badge(record['status'])}",
                    unsafe_allow_html=True)
        owed = sum(f["amount_ngn"] for f in record["fines"] if f["status"] == "unpaid")
        due = min((l["due_date"] for l in record["on_loan"]), default=None)
        st.write(f"**Books on loan:** {len(record['on_loan'])}  \n**Next due date:** {due or '—'}  \n"
                 f"**Unpaid fines:** NGN {owed:,.0f}")
        if owed:
            st.warning("This student has unpaid fines. Take payment in the Students tab if needed.")
    with done_col:
        if st.button("Next student", type="primary", key="desk_done"):
            _desk_clear()
            st.rerun()

    # ---- step 3: photograph the books ----
    st.markdown("#### Step 2 — Photograph the books")
    try:
        pipeline, detector, matcher, notes = _recognition()
    except Exception as error:      # show why, and keep the desk working from the list
        pipeline = detector = matcher = None
        notes = [f"Book recognition could not start: {error}"]
    if matcher is None:
        st.warning("Book recognition is not available on this computer. Lend from the list below. "
                   + " ".join(n for n in notes if n))
    else:
        st.caption("Recognition: " + " · ".join(n for n in notes if n))
        st.write("Lay the books flat, covers or spines up, not overlapping, then take one photo.")
        use_book_camera = st.toggle("Use the camera", key="desk_book_camera")
        books = (st.camera_input("Photo of the books", key="desk_books_cam") if use_book_camera else
                 st.file_uploader("…or upload a photo of the books", type=["jpg", "jpeg", "png"],
                                  key="desk_books_file"))
        if books is not None and st.button("Match and lend these books", type="primary", key="desk_go"):
            with st.spinner("Finding and reading each book…"):
                image = Image.open(books).convert("RGB")
                started = time.monotonic()
                st.session_state.desk_results = pipeline.checkout_photo(record["id"], image, detector, matcher,
                                                                        staff_id=staff_id)
                st.session_state.desk_took = time.monotonic() - started

    results = st.session_state.get("desk_results")
    if results:
        labels = {"borrowed": "✅ Lent", "flagged": "🕒 Sent to Low-Confidence Review",
                  "refused": "⛔ Not lent", "no_text": "❓ Not recognised", "no_books": "❓ No books found"}
        rows = []
        for r in results:
            code = (r.get("match") or {}).get("copy_code")
            rows.append({"Book": r["item"], "Copy": code or "—", "Result": labels.get(r["status"], r["status"]),
                         "Details": r["message"]})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if st.session_state.get("desk_took") is not None:
            st.caption(f"Checked {len(results)} book(s) in {st.session_state.desk_took:.0f} seconds.")
        if any(r["status"] == "flagged" for r in results):
            st.info("Confirm the unsure books in the Low-Confidence Review tab.")

    with st.expander("Lend from the list instead", expanded=matcher is None):
        available = get_available_copies()
        if available:
            code = st.selectbox("Book", list(available), format_func=lambda c: available[c], key="desk_list")
            if st.button("Lend this book", key="desk_list_go"):
                _act(desk_borrow(staff_id, record["id"], code))
        else:
            st.info("No copies are on the shelf right now.")
