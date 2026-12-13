import pandas as pd
import streamlit as st
from db_helper import (
    confirm_flagged_checkout,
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
        f"Welcome back, {staff_user['full_name']} ({staff_user['user_code']}) — Manage approvals, reviews, fines & records",
    )

    pending = get_pending_users()
    flagged = get_flagged_checkouts()
    unpaid_fines = get_unpaid_fines()
    all_loans = get_all_loans()
    active_borrows = [l for l in all_loans if l["status"] == "borrowed"]

    m1, m2, m3, m4 = st.columns(4)
    with m1:
        stat_card("Pending Approvals", str(len(pending)), "amber")
    with m2:
        stat_card("Flagged Checkouts", str(len(flagged)), "purple")
    with m3:
        stat_card("Unpaid Fines", str(len(unpaid_fines)), "pink")
    with m4:
        stat_card("Active Borrowed Books", str(len(active_borrows)), "green")

    tab1, tab2, tab3, tab7, tab6, tab8, tab9, tab4, tab5 = st.tabs(
        ["User Approvals", "Low-Confidence Review", "Fine Waivers", "Reminders", "Library Cards",
         "Staff Accounts", "Library Settings", "All System Records", "Audit Log"]
    )

    with tab1:
        st.subheader("Pending Student Registrations")
        st.write("Approve newly registered students so their ID works for borrowing and returning books.")
        if not pending:
            st.success("All caught up! No pending user registrations right now.")
        else:
            for u in pending:
                photo_col, details_col = st.columns([1, 5])
                with photo_col:
                    if u["photo"]:
                        st.image(u["photo"], width=110)
                    else:
                        st.caption("No photo")
                details_col.markdown(
                    f"""
                    <div class="item-card">
                        <strong>{u['full_name']}</strong> &nbsp;<code>{u['user_code']}</code> &nbsp;
                        {status_badge(u['approval_status'])}<br>
                        <small style="color:#6b7280;">Username: {u['username']} • Email: {u['email']} • Phone: {u['phone']}<br>
                        Address: {u['address']} • Registered: {u['registered_at']}</small>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                col1, col2, _ = st.columns([1, 1, 4])
                with col1:
                    if st.button("Approve", key=f"approve_{u['id']}"):
                        _act(update_user_approval(staff_id, u["id"], "approved"))
                with col2:
                    if st.button("Deactivate", key=f"deactivate_{u['id']}"):
                        _act(update_user_approval(staff_id, u["id"], "deactivated"))
                st.divider()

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
