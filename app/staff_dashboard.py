import csv
import html
import re
import sys
from pathlib import Path
import pandas as pd
import streamlit as st
import db_helper
from db_helper import (
    confirm_flagged_checkout,
    create_staff_account,
    db,
    email_configured,
    get_all_fines,
    get_all_loans,
    get_all_users,
    get_approved_users,
    get_audit_logs,
    get_available_copies,
    get_card_png,
    get_flagged_checkouts,
    get_pending_users,
    get_reminder_targets,
    get_settings,
    get_staff_list,
    get_unpaid_fines,
    pay_fine,
    reissue_card,
    reject_flagged_checkout,
    renew_loan,
    return_copy,
    save_settings,
    send_reminders,
    update_user_approval,
    waive_fine,
)
from ui_theme import stat_card, status_badge

# Optional helpers added in newer main commits (gracefully supported if present)
_find_students = getattr(db_helper, "find_students", None)
_get_student_record = getattr(db_helper, "get_student_record", None)
_register_student = getattr(db_helper, "register_student", None)
_desk_borrow = getattr(db_helper, "desk_borrow", None)
_desk_return = getattr(db_helper, "desk_return", None)
_desk_renew = getattr(db_helper, "desk_renew", None)
_desk_fine_paid = getattr(db_helper, "desk_fine_paid", None)


def _do_return(staff_id: int, copy_code: str):
    if _desk_return is not None:
        return _desk_return(staff_id, copy_code)
    return return_copy(copy_code)


def _do_renew(staff_id: int, loan_id: int):
    if _desk_renew is not None:
        return _desk_renew(staff_id, loan_id)
    return renew_loan(loan_id)


def _do_fine_paid(staff_id: int, fine_id: int):
    if _desk_fine_paid is not None:
        return _desk_fine_paid(staff_id, fine_id)
    return pay_fine(fine_id)


def _act(result):
    """Show the backend's message; refresh the page when the action worked."""
    ok, message = result
    if ok:
        st.session_state.flash = message
        st.rerun()
    else:
        st.error(message)


def _apply_staff_polish():
    """Clean, consistent styling matching the upgraded kiosk (leaves backend/student views untouched)."""
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 2.6rem !important;
            padding-bottom: 2rem !important;
            max-width: 1220px;
        }
        .staff-header {
            background: linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #1d4ed8 100%);
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-radius: 16px;
            padding: 18px 24px;
            margin-bottom: 18px;
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
        }
        .staff-title {
            color: #ffffff !important;
            font-size: 1.35rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            margin: 0;
        }
        .staff-sub {
            color: #cbd5e1 !important;
            font-size: 0.88rem;
            margin: 3px 0 0 0;
        }
        .staff-pill {
            padding: 6px 14px;
            border-radius: 999px;
            font-size: 0.82rem;
            font-weight: 600;
            background: rgba(15, 23, 42, 0.55);
            border: 1px solid rgba(255, 255, 255, 0.22);
            color: #e2e8f0 !important;
        }
        .loan-card {
            border-radius: 12px;
            padding: 13px 16px;
            margin-bottom: 8px;
            border: 1px solid rgba(148, 163, 184, 0.24);
            background: rgba(148, 163, 184, 0.08);
            border-left: 4px solid #2563eb;
        }
        .loan-card.review { border-left-color: #f59e0b; }
        .loan-card.fine   { border-left-color: #ef4444; }
        .loan-title {
            font-weight: 700;
            font-size: 0.98rem;
        }
        .loan-meta {
            font-size: 0.84rem;
            opacity: 0.84;
            margin-top: 3px;
        }
        .danger-box {
            border: 1px solid rgba(239, 68, 68, 0.45);
            background: rgba(239, 68, 68, 0.08);
            border-radius: 12px;
            padding: 16px 18px;
            margin-top: 8px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _reset_activity_data(staff_id: int, remove_demo_students: bool = False):
    """Clear loans, fines, flagged checkouts, and audit logs; set all copies back to available.
    Keeps staff accounts, the 30-book catalogue, settings, and registered students intact."""
    with db.get_connection() as conn:
        conn.execute("DELETE FROM fines")
        conn.execute("DELETE FROM loans")
        conn.execute("DELETE FROM flagged_checkouts")
        conn.execute("DELETE FROM audit_log")
        conn.execute("UPDATE copies SET status = 'available'")
        if remove_demo_students:
            conn.execute(
                "DELETE FROM users WHERE email IN ('stu001@example.com', 'stu002@example.com')"
            )
    return True, "Activity cleared: all loans, fines, and reviews were reset and all copies are now available."


def render_staff_dashboard(staff_user: dict):
    _apply_staff_polish()
    staff_id = staff_user["id"]

    all_users = get_all_users()
    pending_users = get_pending_users()
    flagged = get_flagged_checkouts()
    unpaid_fines = get_unpaid_fines()
    all_loans = get_all_loans()
    all_books = db.get_books()
    active_borrows = [l for l in all_loans if l["status"] == "borrowed"]
    names_by_code = {u.get("user_code"): u.get("full_name") for u in all_users if u.get("user_code")}

    st.markdown(
        f"""
        <div class="staff-header">
            <div>
                <div class="staff-title">📚 Library Staff Control Center</div>
                <div class="staff-sub">Manage active loans, kiosk reviews, student accounts, cards, and library rules</div>
            </div>
            <div class="staff-pill">{html.escape(staff_user['full_name'])} • {html.escape(staff_user['user_code'])}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    m1, m2, m3, m4 = st.columns(4)
    with m1:
        stat_card("Active Loans", str(len(active_borrows)), "green")
    with m2:
        stat_card("Pending Reviews", str(len(flagged)), "purple")
    with m3:
        stat_card("Unpaid Fines", str(len(unpaid_fines)), "pink")
    with m4:
        stat_card("Registered Students", str(len(all_users)), "amber")

    nav_items = [
        ("active_loans", f"📖 Active Loans ({len(active_borrows)})"),
        ("reviews", f"🕒 Low-Confidence Review ({len(flagged)})"),
        ("catalogue", f"📚 Catalogue & Add Book ({len(all_books)})"),
    ]
    if _find_students is not None and _get_student_record is not None:
        nav_items.append(("students", f"🎓 Students ({len(all_users)})"))
    else:
        nav_items.append(("approvals", f"✅ User Approvals ({len(pending_users)})"))
    if _register_student is not None:
        nav_items.append(("register", "➕ Register Student"))
    nav_items.extend(
        [
            ("cards", "🪪 Library Cards"),
            ("fines", f"💳 Fines & Waivers ({len(unpaid_fines)})"),
            ("reminders", "✉️ Reminders"),
            ("records", "🗂️ Records & Audit Log"),
            ("staff", "👥 Staff Accounts"),
            ("settings", "⚙️ Settings & Fresh Reset"),
        ]
    )
    nav_keys = [k for k, _ in nav_items]
    nav_labels = dict(nav_items)

    with st.sidebar:
        st.markdown("### Staff Navigation")
        section = st.radio(
            "Go to",
            nav_keys,
            format_func=lambda k: nav_labels[k],
            label_visibility="collapsed",
            key="staff_nav_section",
        )
        st.divider()
        st.caption(f"Signed in as **{staff_user['full_name']}**")

    if section == "active_loans":
        _render_active_loans(staff_id, active_borrows, names_by_code)
    elif section == "reviews":
        _render_flagged_reviews(staff_id, flagged)
    elif section == "catalogue":
        _render_catalogue_manager(staff_id, all_books)
    elif section == "students":
        render_student_records(staff_id)
    elif section == "approvals":
        _render_user_approvals(staff_id, pending_users)
    elif section == "register":
        render_register_student(staff_id)
    elif section == "cards":
        _render_library_cards(staff_id)
    elif section == "fines":
        _render_fines(staff_id, unpaid_fines)
    elif section == "reminders":
        _render_reminders(staff_id)
    elif section == "records":
        _render_records_and_audit(all_users, all_loans)
    elif section == "staff":
        _render_staff_accounts(staff_id)
    elif section == "settings":
        _render_settings_and_reset(staff_id)


# ---------- active loans (with direct return / renew) ----------
def _render_active_loans(staff_id: int, active_borrows: list, names_by_code: dict):
    st.subheader("Active Borrowed Books")
    st.caption("See every copy currently out, who borrowed it, and return or renew it directly without hunting through accounts.")

    if not active_borrows:
        st.success("All copies are currently on the shelf — no active loans.")
        return

    query = st.text_input(
        "Filter by book title, copy code, student name, or Library ID",
        placeholder="e.g. Public Relations, BK001, Demo Student…",
        key="active_loans_search",
    ).strip().lower()

    shown = []
    for loan in active_borrows:
        user_code = loan.get("user_code") or "—"
        borrower = names_by_code.get(user_code, loan.get("full_name") or "Unknown student")
        hay = " ".join(
            str(x or "") for x in (loan.get("book_title"), loan.get("copy_code"), borrower, user_code)
        ).lower()
        if not query or query in hay:
            shown.append((loan, borrower, user_code))

    if not shown:
        st.info("No active loans match your filter.")
        return

    for loan, borrower, user_code in shown:
        c_info, c_ret, c_ren = st.columns([4.4, 1, 1], vertical_alignment="center")
        c_info.markdown(
            f"""
            <div class="loan-card">
                <div class="loan-title">{html.escape(str(loan['book_title']))} &nbsp;<code>{html.escape(str(loan['copy_code']))}</code></div>
                <div class="loan-meta">
                    Borrowed by <strong>{html.escape(str(borrower))}</strong> (<code>{html.escape(str(user_code))}</code>)
                    &nbsp;•&nbsp; Out: {html.escape(str(loan.get('borrowed_date', '—')))}
                    &nbsp;•&nbsp; Due: <strong>{html.escape(str(loan.get('due_date', '—')))}</strong>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if c_ret.button("Return", key=f"act_ret_{loan['id']}", type="primary", use_container_width=True):
            _act(_do_return(staff_id, loan["copy_code"]))
        if c_ren.button("Renew", key=f"act_ren_{loan['id']}", use_container_width=True):
            _act(_do_renew(staff_id, loan["id"]))


# ---------- pending user approvals (fallback when branch uses self-registration) ----------
def _render_user_approvals(staff_id: int, pending_users: list):
    st.subheader("Pending Student Approvals")
    if not pending_users:
        st.success("No pending student registrations right now.")
        return

    for u in pending_users:
        photo_col, info_col = st.columns([1, 4.5])
        with photo_col:
            if u.get("photo"):
                st.image(u["photo"], width=110)
            else:
                st.caption("No photo")
        with info_col:
            st.markdown(
                f"""
                <div class="loan-card">
                    <div class="loan-title">{html.escape(str(u['full_name']))} &nbsp;<code>{html.escape(str(u['user_code']))}</code></div>
                    <div class="loan-meta">
                        Email: {html.escape(str(u.get('email') or '—'))} • Phone: {html.escape(str(u.get('phone') or '—'))}<br>
                        Address: {html.escape(str(u.get('address') or '—'))}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            c1, c2, _ = st.columns([1, 1, 3])
            if c1.button("Approve", key=f"appr_{u['id']}", type="primary", use_container_width=True):
                _act(update_user_approval(staff_id, u["id"], "approved"))
            if c2.button("Reject", key=f"rej_u_{u['id']}", use_container_width=True):
                _act(update_user_approval(staff_id, u["id"], "rejected"))
        st.divider()


# ---------- low-confidence reviews ----------
def _render_flagged_reviews(staff_id: int, flagged: list):
    st.subheader("Low-Confidence Book Match Review")
    st.write("The camera was unsure which book this was. Pick the right copy (from top guesses or the full available catalogue) to log the loan, or reject it.")
    if not flagged:
        st.success("No low-confidence checkouts waiting for review.")
        return

    available_all = get_available_copies()
    for item in flagged:
        guesses_html = "<br>".join(
            f"{rank}. <code>{html.escape(str(code))}</code> {html.escape(str(title or '(not in catalogue)'))} (<b>{conf * 100:.1f}%</b>)"
            for rank, (code, title, conf) in enumerate(item["guesses"], start=1)
        )
        photo_col, details_col = st.columns([1, 4.5])
        with photo_col:
            if item["image"]:
                st.image(item["image"], caption="Camera crop", width=140)
            else:
                st.caption("No photo saved")
        with details_col:
            st.markdown(
                f"""
                <div class="loan-card review">
                    <div class="loan-title">Checkout #{item['id']} — {html.escape(str(item['full_name']))} <code>{html.escape(str(item['user_code']))}</code></div>
                    <div class="loan-meta"><strong>Top guesses:</strong><br>{guesses_html}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        # Combine top guesses first, then any other available copy in case OCR missed the right book
        options = {}
        for code, title, conf in item["guesses"]:
            options[code] = f"★ Guess ({conf * 100:.0f}%): {code} — {title or '(not in catalogue)'}"
        for code, label in available_all.items():
            if code not in options:
                options[code] = f"Catalogue: {label}"

        choice = st.selectbox(
            "Select the actual book copy:",
            options=list(options),
            format_func=lambda code, o=options: o[code],
            key=f"book_select_{item['id']}",
        )
        reason = st.text_input(
            "Reason if rejecting:",
            key=f"reject_reason_{item['id']}",
            placeholder="e.g., Book not in the photo or duplicate scan",
        )
        col1, col2, _ = st.columns([1.2, 1, 3.8])
        with col1:
            if st.button("Confirm Book", key=f"confirm_{item['id']}", type="primary", use_container_width=True):
                _act(confirm_flagged_checkout(staff_id, item["id"], choice))
        with col2:
            if st.button("Reject", key=f"reject_{item['id']}", use_container_width=True):
                _act(reject_flagged_checkout(staff_id, item["id"], reason))
        st.divider()


# ---------- fines ----------
def _render_fines(staff_id: int, unpaid_fines: list):
    st.subheader("Unpaid Fines & Waivers")
    if not unpaid_fines:
        st.success("No unpaid fines right now.")
        return

    for f in unpaid_fines:
        st.markdown(
            f"""
            <div class="loan-card fine">
                <div class="loan-title">Fine #{f['id']} — Student: <code>{html.escape(str(f['user_code']))}</code> &nbsp; {status_badge(f['status'])}</div>
                <div class="loan-meta">
                    Book: <em>{html.escape(str(f['book_title']))}</em> • Overdue: <b>{f['days_overdue']} day(s)</b> •
                    Amount: <b style="color:#ef4444;">NGN {f['amount_ngn']:,.2f}</b>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        c1, c2, c3 = st.columns([3, 1, 1], vertical_alignment="bottom")
        reason = c1.text_input(
            "Reason for waiving fine (required to waive):",
            key=f"reason_{f['id']}",
            placeholder="e.g., First-time late return or system delay",
        )
        if c2.button("Mark Paid", key=f"paid_{f['id']}", type="primary", use_container_width=True):
            _act(_do_fine_paid(staff_id, f["id"]))
        if c3.button("Waive Fine", key=f"waive_{f['id']}", use_container_width=True):
            _act(waive_fine(staff_id, f["id"], reason))


# ---------- library cards ----------
def _render_library_cards(staff_id: int):
    st.subheader("Library Cards")
    st.write("Print a card for each approved student. The QR code on it signs them in at the checkout kiosk.")
    approved = get_approved_users()
    if not approved:
        st.info("No approved students yet. Approve a registration first.")
        return
    people = {u["id"]: f"{u['full_name']} ({u['user_code']})" for u in approved}
    chosen = st.selectbox("Student", list(people), format_func=lambda i: people[i], key="card_user")
    card = get_card_png(chosen)
    st.image(card, caption="Card preview", width=480)
    code = next(u["user_code"] for u in approved if u["id"] == chosen)
    st.download_button(
        "Download card (PNG, print at 85.6 x 54 mm)",
        card,
        file_name=f"library-card-{code}.png",
        mime="image/png",
        key=f"dl_{chosen}",
    )
    with st.expander("Card lost or stolen?"):
        st.write("Issuing a new card cancels the old one straight away. Print and give the new card.")
        sure = st.checkbox("Yes, cancel the old card", key=f"sure_{chosen}")
        if st.button("Issue new card", key=f"reissue_{chosen}", disabled=not sure):
            _act(reissue_card(staff_id, chosen))


# ---------- reminders ----------
def _render_reminders(staff_id: int):
    st.subheader("Return and Overdue Reminders")
    st.write("Email students whose books are overdue, or remind everyone with a book out.")
    if not email_configured():
        st.info(
            "Email is not set up on this computer yet, so nothing can be sent. "
            'See "Email reminders" in README.md (SMTP_HOST, SMTP_PORT, SMTP_SENDER, SMTP_APP_PASSWORD).'
        )
    overdue_only = st.checkbox("Only books that are overdue", value=True, key="reminder_overdue_only")
    targets = get_reminder_targets(overdue_only)
    if not targets:
        st.success("No overdue books right now." if overdue_only else "No books are out right now.")
        return
    st.dataframe(pd.DataFrame(targets), width="stretch", hide_index=True)
    missing = sum(1 for t in targets if not t["email"])
    if missing:
        st.caption(f"{missing} borrower(s) have no email address on file and will be skipped.")
    if st.button(
        f"Send {len(targets)} reminder email(s)",
        key="send_reminders_btn",
        disabled=not email_configured(),
    ):
        with st.spinner("Sending…"):
            sent, problems = send_reminders(staff_id, targets)
        (st.success if sent else st.warning)(f"Sent {sent} of {len(targets)} reminder email(s).")
        for problem in problems:
            st.warning(problem)


# ---------- records & audit log ----------
def _render_records_and_audit(all_users: list, all_loans: list):
    st.subheader("Records & Audit Log")
    t_users, t_loans, t_fines, t_audit = st.tabs(["Users", "Loans", "Fines", "Audit Log"])
    with t_users:
        st.dataframe(pd.DataFrame(all_users), width="stretch") if all_users else st.info("No registered users yet.")
    with t_loans:
        st.dataframe(pd.DataFrame(all_loans), width="stretch") if all_loans else st.info("No loan records yet.")
    with t_fines:
        all_fines = get_all_fines()
        st.dataframe(pd.DataFrame(all_fines), width="stretch") if all_fines else st.info("No fine records yet.")
    with t_audit:
        logs = get_audit_logs()
        st.dataframe(pd.DataFrame(logs), width="stretch") if logs else st.info("No actions recorded yet.")


# ---------- staff accounts ----------
def _render_staff_accounts(staff_id: int):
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


# ---------- library settings & fresh reset ----------
def _render_settings_and_reset(staff_id: int):
    st.subheader("Library Settings")
    st.write(
        "The library's borrowing rules. Changes apply to new loans and returns from now on; "
        "loans already made keep their due dates."
    )
    st.caption("The starting values are placeholders. Replace them with the library's official rules.")
    with st.form("settings_form"):
        entered = {}
        for key, label, value, whole, low, high in get_settings():
            if whole:
                entered[key] = st.number_input(
                    label, min_value=int(low), max_value=int(high), value=int(value), step=1, key=f"set_{key}"
                )
            else:
                step = 0.01 if high <= 1 else 50.0
                entered[key] = st.number_input(
                    label, min_value=float(low), max_value=float(high), value=float(value), step=step, key=f"set_{key}"
                )
        if st.form_submit_button("Save settings", type="primary"):
            changed, problems = save_settings(staff_id, entered)
            for problem in problems:
                st.error(problem)
            if not problems:
                st.session_state.flash = (
                    f"Saved {changed} change(s). Each is recorded in the audit log."
                    if changed
                    else "Nothing changed."
                )
                st.rerun()

    st.divider()
    st.subheader("Reset Activity (Fresh Log)")
    st.markdown(
        """
        <div class="danger-box">
            <strong>Start with a clean slate for demos or a new term.</strong><br>
            This clears all <em>loans, fines, flagged kiosk reviews, and audit logs</em> and sets all 30 book copies
            back to <strong>available</strong>. Your staff accounts, borrowing settings, book catalogue, and
            registered students are kept safe.
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.write("")
    remove_demo = st.checkbox(
        "Also remove the two seeded demo accounts (Demo Student One & Demo Student Two)",
        value=False,
        key="reset_remove_demo",
    )
    confirm_reset = st.checkbox(
        "I understand this will clear all current loans, fines, and pending reviews",
        value=False,
        key="reset_confirm_chk",
    )
    if st.button("Clear Activity & Start Fresh", type="primary", disabled=not confirm_reset, key="reset_run_btn"):
        _act(_reset_activity_data(staff_id, remove_demo_students=remove_demo))


# ---------- register a student (staff only, when supported by db_helper) ----------
def render_register_student(staff_id):
    if _register_student is None or _get_student_record is None:
        st.info("Student desk registration is not enabled on this branch.")
        return
    st.subheader("Register a Student")
    st.write(
        "Students are registered here by library staff. The account is approved straight away and a "
        "library ID card with a QR code is issued. The student uses the card at the kiosk to borrow books."
    )
    with st.form("register_student_form", clear_on_submit=False):
        full_name = st.text_input("Full name")
        email = st.text_input("Email address", placeholder="name@example.com")
        phone = st.text_input("Phone number", placeholder="08012345678")
        address = st.text_area("Home address", placeholder="House number, street, area, city")
        uploaded = st.file_uploader(
            "Passport photo (JPG or PNG, max 5 MB)", type=["jpg", "jpeg", "png"], key="reg_staff_upload"
        )
        submitted = st.form_submit_button("Register student and issue card", type="primary")

    st.session_state.setdefault("reg_staff_camera", False)
    label = "🔴 Turn camera off" if st.session_state.reg_staff_camera else "📷 Take the photo with the camera instead"
    if st.button(label, key="reg_staff_camera_toggle"):
        st.session_state.reg_staff_camera = not st.session_state.reg_staff_camera
        st.rerun()
    snapshot = st.camera_input("Passport photo", key="reg_staff_cam") if st.session_state.reg_staff_camera else None

    if submitted:
        photo = snapshot or uploaded
        ok, message, user_id = _register_student(
            staff_id, full_name, email, phone, address, photo.getvalue() if photo is not None else None
        )
        if ok:
            st.session_state.last_registered = user_id
            st.session_state.reg_staff_camera = False
            st.success(message)
        else:
            st.error(message)

    new_id = st.session_state.get("last_registered")
    if new_id:
        record = _get_student_record(new_id)
        if record:
            st.markdown(f"#### Library ID card for {record['name']}")
            card = get_card_png(new_id)
            st.image(card, width=460)
            st.download_button(
                "Download card to print (PNG, 85.6 x 54 mm)",
                card,
                file_name=f"library-card-{record['library_id']}.png",
                mime="image/png",
                key=f"dl_new_{new_id}",
            )
            if st.button("Register another student", key="reg_another"):
                st.session_state.pop("last_registered", None)
                st.rerun()


# ---------- student records (when supported by db_helper) ----------
def render_student_records(staff_id):
    if _find_students is None or _get_student_record is None:
        st.info("Detailed student records view is not enabled on this branch.")
        return
    st.subheader("Student Records")
    query = st.text_input("Search by name, Library ID, email or phone", key="student_search")
    found = _find_students(query)
    if not found:
        st.info("No students found." if query else "No students yet. Register one in Register Student.")
        return
    table = pd.DataFrame(found).drop(columns=["id"])
    st.dataframe(table, width="stretch", hide_index=True)

    people = {s["id"]: f"{s['name']} ({s['library_id']})" for s in found}
    chosen = st.selectbox("Open a student's record", list(people), format_func=lambda i: people[i], key="student_open")
    record = _get_student_record(chosen)
    if record is None:
        return
    st.divider()

    photo_col, info_col, card_col = st.columns([1, 3, 2])
    with photo_col:
        if record["photo"]:
            st.image(record["photo"], width=130)
    with info_col:
        st.markdown(f"### {record['name']}")
        st.markdown(
            f"**Library ID:** `{record['library_id']}` &nbsp; {status_badge(record['status'])}",
            unsafe_allow_html=True,
        )
        st.write(
            f"**Email:** {record['email']}  \n**Phone:** {record['phone']}  \n"
            f"**Address:** {record['address']}  \n**Registered:** {record['registered']}"
        )
    with card_col:
        st.download_button(
            "Download library card",
            get_card_png(record["id"]),
            file_name=f"library-card-{record['library_id']}.png",
            mime="image/png",
            key=f"dl_card_{record['id']}",
        )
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
        a.markdown(
            f"**{loan['book_title']}** `{loan['copy_code']}` — borrowed {loan['borrowed_date']}, due **{loan['due_date']}**"
        )
        if b.button("Return", key=f"rec_ret_{loan['id']}"):
            _act(_do_return(staff_id, loan["copy_code"]))
        if c.button("Renew", key=f"rec_ren_{loan['id']}"):
            _act(_do_renew(staff_id, loan["id"]))

    if record["status"] == "approved" and _desk_borrow is not None:
        with st.expander("Borrow a book for this student at the desk"):
            available = get_available_copies()
            if available:
                code = st.selectbox(
                    "Book copy", list(available), format_func=lambda c: available[c], key=f"rec_pick_{record['id']}"
                )
                if st.button("Lend this book", key=f"rec_lend_{record['id']}"):
                    _act(_desk_borrow(staff_id, record["id"], code))
            else:
                st.info("No copies are on the shelf right now.")

    st.markdown("#### Fines")
    if not record["fines"]:
        st.write("No fines.")
    for fine in record["fines"]:
        a, b, c = st.columns([4, 1, 2])
        a.markdown(
            f"**{fine['book_title']}** — {fine['days_overdue']} day(s) late, NGN {fine['amount_ngn']:,.0f} "
            f"&nbsp; {status_badge(fine['status'])}",
            unsafe_allow_html=True,
        )
        if fine["status"] == "unpaid":
            if b.button("Mark paid", key=f"rec_paid_{fine['id']}"):
                _act(_do_fine_paid(staff_id, fine["id"]))
            reason = c.text_input(
                "Waive reason", key=f"rec_wr_{fine['id']}", label_visibility="collapsed", placeholder="Reason to waive"
            )
            if c.button("Waive", key=f"rec_waive_{fine['id']}"):
                _act(waive_fine(staff_id, fine["id"], reason))

    st.markdown("#### Returned books")
    if record["returned"]:
        st.dataframe(
            pd.DataFrame(record["returned"])[["book_title", "copy_code", "borrowed_date", "due_date", "returned_date"]],
            width="stretch",
            hide_index=True,
        )
    else:
        st.write("No returns yet.")

    st.markdown("#### Activity history")
    st.caption("Every registration, card, borrow, return, renewal and fine for this student, and who did it.")
    if record["history"]:
        st.dataframe(pd.DataFrame(record["history"]), width="stretch", hide_index=True)


# ---------- catalogue & add new book ----------
def _next_book_ids(all_books: list) -> tuple[str, str]:
    """Suggest the next unused BK### book_id and BK###-A copy_code."""
    max_num = 0
    for row in all_books:
        m = re.match(r"^BK(\d+)$", str(row["book_id"] or "").upper())
        if m:
            max_num = max(max_num, int(m.group(1)))
    next_id = f"BK{max_num + 1:03d}"
    return next_id, f"{next_id}-A"


def _append_clip_cover(copy_code: str, cover_path: Path) -> str:
    """If CLIP + matcher_index.npz exist, append this cover embedding to the live index."""
    repo_root = Path(__file__).resolve().parents[1]
    vision_dir = repo_root / "vision"
    index_path = vision_dir / "matcher_index.npz"
    if not index_path.is_file():
        return "Cover photo saved (no CLIP index found yet — OCR & barcode matching will still work)."
    try:
        import numpy as np

        if str(vision_dir) not in sys.path:
            sys.path.insert(0, str(vision_dir))
        import matcher as fusion

        embedder = fusion.ClipEmbedder()
        vec = embedder.embed(cover_path).astype(np.float32)
        if vec.ndim == 1:
            vec = vec[None, :]
        with np.load(index_path, allow_pickle=False) as data:
            model_name = str(data["model"])
            if model_name != embedder.name:
                return f"Cover photo saved, but CLIP index uses {model_name} (rebuild index to add CLIP embedding)."
            embeddings = np.vstack([data["embeddings"], vec])
            codes = np.concatenate([data["codes"], np.array([copy_code])])
            paths = np.concatenate([data["paths"], np.array([str(cover_path)])])
        np.savez_compressed(index_path, model=model_name, embeddings=embeddings, codes=codes, paths=paths)
        return "Cover photo indexed into CLIP matcher_index.npz (visual + OCR matching ready)."
    except Exception as exc:
        return f"Cover photo saved (CLIP auto-index skipped: {exc}; OCR & barcode matching still work)."


def _add_catalogue_book(
    staff_id: int,
    book_id: str,
    copy_code: str,
    title: str,
    author: str = "",
    edition: str = "",
    isbn: str = "",
    shelf: str = "",
    cover_bytes: bytes | None = None,
) -> tuple[bool, str]:
    """Insert a new book/copy into SQLite, sync data/catalogue.csv, and optionally index its cover photo."""
    book_id = re.sub(r"\s+", "", book_id or "").upper()
    copy_code = re.sub(r"\s+", "", copy_code or "").upper()
    title = re.sub(r"\s+", " ", title or "").strip()
    author = re.sub(r"\s+", " ", author or "").strip()
    edition = re.sub(r"\s+", " ", edition or "").strip()
    isbn_clean = re.sub(r"[\s-]", "", isbn or "").upper()
    shelf = re.sub(r"\s+", " ", shelf or "").strip()

    if not title:
        return False, "Please enter a book title."
    if not book_id:
        return False, "Please enter a Book ID (e.g. BK031)."
    if not copy_code:
        copy_code = f"{book_id}-A"
    if not copy_code.startswith(book_id + "-"):
        return False, f"Copy code must start with {book_id}- (e.g. {book_id}-A)."

    conn = db.get_connection()
    try:
        existing_copy = conn.execute("SELECT id FROM copies WHERE copy_code = ?", (copy_code,)).fetchone()
        if existing_copy is not None:
            return False, f"Copy code {copy_code} already exists in the catalogue."

        book_row = conn.execute("SELECT id FROM books WHERE book_id = ?", (book_id,)).fetchone()
        if book_row is None:
            book_pk = conn.execute(
                "INSERT INTO books (book_id, title, author, edition, isbn, shelf) VALUES (?, ?, ?, ?, ?, ?)",
                (book_id, title, author, edition or None, isbn_clean, shelf),
            ).lastrowid
        else:
            book_pk = book_row["id"]

        conn.execute(
            "INSERT INTO copies (book_id, copy_code, status) VALUES (?, ?, 'available')",
            (book_pk, copy_code),
        )
        db.write_audit(conn, staff_id, "add_book", copy_code, f"{title} ({author or 'no author'})")
        conn.commit()
    finally:
        conn.close()

    # Keep data/catalogue.csv in sync when present
    repo_root = Path(__file__).resolve().parents[1]
    csv_path = repo_root / "data" / "catalogue.csv"
    if csv_path.is_file():
        try:
            with open(csv_path, encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                fieldnames = reader.fieldnames or [
                    "book_id", "copy_code", "title", "author", "edition", "isbn", "shelf", "status"
                ]
                already = any((r.get("copy_code") or "").strip().upper() == copy_code for r in reader)
            if not already:
                row_data = {
                    "book_id": book_id,
                    "copy_code": copy_code,
                    "title": title,
                    "author": author,
                    "edition": edition,
                    "isbn": isbn_clean,
                    "shelf": shelf,
                    "status": "Available",
                }
                with open(csv_path, "a", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fieldnames)
                    writer.writerow({k: row_data.get(k, "") for k in fieldnames})
        except Exception:
            pass

    note = ""
    if cover_bytes:
        ref_dir = repo_root / "data" / "reference_covers"
        ref_dir.mkdir(parents=True, exist_ok=True)
        cover_path = ref_dir / f"{copy_code}_front.jpg"
        try:
            from PIL import Image
            import io

            Image.open(io.BytesIO(cover_bytes)).convert("RGB").save(cover_path, format="JPEG", quality=92)
            note = " " + _append_clip_cover(copy_code, cover_path)
        except Exception as exc:
            note = f" (Could not save cover photo: {exc})"

    return True, f"Added {copy_code} — {title} to the live catalogue.{note}"


def _remove_catalogue_copy(staff_id: int, copy_code: str) -> tuple[bool, str]:
    """Remove an available copy from SQLite, data/catalogue.csv, reference cover, and CLIP index."""
    copy_code = re.sub(r"\s+", "", copy_code or "").upper()
    if not copy_code:
        return False, "Select a copy code to remove."

    conn = db.get_connection()
    try:
        row = conn.execute(
            """
            SELECT c.id AS copy_pk, c.book_id AS book_pk, c.status, b.book_id, b.title
            FROM copies c
            JOIN books b ON b.id = c.book_id
            WHERE c.copy_code = ?
            """,
            (copy_code,),
        ).fetchone()
        if row is None:
            return False, f"Copy {copy_code} was not found."
        active_loan = conn.execute(
            "SELECT id FROM loans WHERE copy_id = ? AND return_date IS NULL",
            (row["copy_pk"],),
        ).fetchone()
        if active_loan is not None or str(row["status"] or "").lower() != "available":
            return False, f"{copy_code} is currently on loan. Return it first before removing."

        # Clean up any closed loans/fines/flags tied to this copy so rehearsal copies delete cleanly
        loan_ids = [r["id"] for r in conn.execute("SELECT id FROM loans WHERE copy_id = ?", (row["copy_pk"],)).fetchall()]
        if loan_ids:
            placeholders = ",".join("?" for _ in loan_ids)
            conn.execute(f"DELETE FROM fines WHERE loan_id IN ({placeholders})", loan_ids)
            conn.execute("DELETE FROM loans WHERE copy_id = ?", (row["copy_pk"],))
        conn.execute(
            "DELETE FROM flagged_checkouts WHERE confirmed_copy_code = ? OR guess_1 = ?",
            (copy_code, copy_code),
        )
        conn.execute("DELETE FROM copies WHERE id = ?", (row["copy_pk"],))

        remaining = conn.execute("SELECT COUNT(*) AS n FROM copies WHERE book_id = ?", (row["book_pk"],)).fetchone()["n"]
        if remaining == 0:
            conn.execute("DELETE FROM books WHERE id = ?", (row["book_pk"],))

        db.write_audit(conn, staff_id, "remove_book", copy_code, f"Removed {row['title']}")
        conn.commit()
        removed_title = row["title"]
    finally:
        conn.close()

    repo_root = Path(__file__).resolve().parents[1]

    # Sync data/catalogue.csv
    csv_path = repo_root / "data" / "catalogue.csv"
    if csv_path.is_file():
        try:
            with open(csv_path, encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                fieldnames = reader.fieldnames or []
                kept = [r for r in reader if (r.get("copy_code") or "").strip().upper() != copy_code]
            if fieldnames:
                with open(csv_path, "w", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fieldnames)
                    writer.writeheader()
                    writer.writerows(kept)
        except Exception:
            pass

    # Remove saved reference cover photo if present
    cover_path = repo_root / "data" / "reference_covers" / f"{copy_code}_front.jpg"
    if cover_path.is_file():
        try:
            cover_path.unlink()
        except Exception:
            pass

    # Remove from CLIP matcher_index.npz if present
    index_path = repo_root / "vision" / "matcher_index.npz"
    if index_path.is_file():
        try:
            import numpy as np

            with np.load(index_path, allow_pickle=False) as data:
                codes = data["codes"]
                keep = codes != copy_code
                if not bool(np.all(keep)):
                    np.savez_compressed(
                        index_path,
                        model=str(data["model"]),
                        embeddings=data["embeddings"][keep],
                        codes=codes[keep],
                        paths=data["paths"][keep],
                    )
        except Exception:
            pass

    return True, f"Removed {copy_code} — {removed_title} from SQLite, catalogue.csv, and CLIP index."


def _render_catalogue_manager(staff_id: int, all_books: list):
    st.subheader("Catalogue & Add New Book")
    st.caption(
        "Add a book directly to SQLite (and data/catalogue.csv) with zero model retraining. "
        "Upload an optional cover photo if you want CLIP visual matching in addition to OCR & barcode."
    )

    suggested_book_id, suggested_copy_code = _next_book_ids(all_books)

    with st.form("add_book_form", clear_on_submit=True):
        c1, c2 = st.columns(2)
        title = c1.text_input("Book Title *", placeholder="e.g. Deep Learning with Python")
        author = c2.text_input("Author", placeholder="e.g. François Chollet")

        c3, c4, c5 = st.columns(3)
        book_id = c3.text_input("Book ID *", value=suggested_book_id)
        copy_code = c4.text_input("Copy Code *", value=suggested_copy_code)
        shelf = c5.text_input("Shelf", placeholder="e.g. Shelf 4")

        c6, c7 = st.columns(2)
        isbn = c6.text_input("ISBN (optional)", placeholder="e.g. 9781617296864")
        edition = c7.text_input("Edition (optional)", placeholder="e.g. 2nd Edition")

        cover_upload = st.file_uploader(
            "Optional front cover photo (JPG / PNG — improves dim-light CLIP matching)",
            type=["jpg", "jpeg", "png"],
        )

        submitted = st.form_submit_button("Add Book to Catalogue", type="primary")
        if submitted:
            cover_bytes = cover_upload.getvalue() if cover_upload is not None else None
            ok, msg = _add_catalogue_book(
                staff_id=staff_id,
                book_id=book_id,
                copy_code=copy_code,
                title=title,
                author=author,
                edition=edition,
                isbn=isbn,
                shelf=shelf,
                cover_bytes=cover_bytes,
            )
            if ok:
                st.cache_resource.clear()
                st.session_state["staff_notice"] = (
                    "success",
                    msg + " Reload the Kiosk tab if it is open in another window so the scanner picks up the new title.",
                )
                st.rerun()
            else:
                st.error(msg)

    st.divider()
    st.markdown(f"#### Current Catalogue ({len(all_books)} copies)")
    search = st.text_input("Search catalogue", placeholder="Filter by title, author, copy code, or ISBN…", key="cat_search")
    rows = [
        {
            "Copy Code": r["copy_code"],
            "Book ID": r["book_id"],
            "Title": r["title"],
            "Author": r["author"] or "",
            "ISBN": r["isbn"] or "",
            "Shelf": r["shelf"] or "",
            "Status": r["copy_status"],
        }
        for r in all_books
    ]
    if search.strip():
        q = search.strip().lower()
        rows = [
            r for r in rows
            if q in r["Title"].lower()
            or q in r["Author"].lower()
            or q in r["Copy Code"].lower()
            or q in r["ISBN"].lower()
        ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    st.divider()
    with st.expander("🗑️ Remove a book copy", expanded=False):
        if not all_books:
            st.info("No copies in the catalogue.")
        else:
            # Show newest copies first so newly added books (e.g. BK031-A) are right at the top
            copies_sorted = list(reversed(all_books))
            status_by_code = {r["copy_code"]: str(r["copy_status"] or "").lower() for r in copies_sorted}
            options = {
                r["copy_code"]: (
                    f"{r['copy_code']} — {r['title']}"
                    + (" [on loan]" if str(r["copy_status"] or "").lower() != "available" else "")
                )
                for r in copies_sorted
            }
            pick = st.selectbox(
                "Select copy to remove",
                list(options),
                format_func=lambda c: options[c],
                key="remove_copy_select",
            )
            is_on_loan = status_by_code.get(pick) != "available"
            if is_on_loan:
                st.warning(
                    f"`{pick}` is currently **on loan**. Confirm below to return its active loan and remove the copy in one step."
                )
            confirm = st.checkbox(
                f"Yes, permanently remove {pick} from the database, catalogue.csv, and CLIP index"
                + (" (and close its active loan)" if is_on_loan else ""),
                key="remove_copy_confirm",
            )
            btn_label = "Return Loan & Remove Copy" if is_on_loan else "Remove Copy"
            if st.button(btn_label, type="secondary", disabled=not confirm, key="remove_copy_btn"):
                if is_on_loan:
                    ret_ok, ret_msg, _ = loans.return_book(pick)
                    if not ret_ok:
                        st.error(f"Could not return active loan for {pick}: {ret_msg}")
                        st.stop()
                ok, msg = _remove_catalogue_copy(staff_id, pick)
                if ok:
                    st.cache_resource.clear()
                    st.session_state["staff_notice"] = (
                        "success",
                        msg + " Reload the Kiosk tab if it is open in another window.",
                    )
                    st.rerun()
                else:
                    st.error(msg)


