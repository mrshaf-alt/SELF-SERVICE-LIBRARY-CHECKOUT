import pandas as pd
import streamlit as st
from db_helper import (
    confirm_flagged_checkout,
    get_all_fines,
    get_all_loans,
    get_all_users,
    get_audit_logs,
    get_flagged_checkouts,
    get_pending_users,
    get_unpaid_fines,
    update_user_approval,
    waive_fine,
)
from ui_theme import hero_header, stat_card, status_badge


def render_staff_dashboard(staff_user: dict):
    staff_code = staff_user["user_code"]
    hero_header(
        "📚 Library Staff Control Center",
        f"Welcome back, {staff_user['full_name']} ({staff_code}) — Manage approvals, reviews, fines & records",
    )

    pending = get_pending_users()
    flagged = get_flagged_checkouts()
    unpaid_fines = get_unpaid_fines()
    all_loans = get_all_loans()
    active_borrows = [l for l in all_loans if l["status"] == "borrowed"]

    # Colorful top metrics row
    m1, m2, m3, m4 = st.columns(4)
    with m1:
        stat_card("Pending Approvals", str(len(pending)), "amber")
    with m2:
        stat_card("Flagged Checkouts", str(len(flagged)), "purple")
    with m3:
        stat_card("Unpaid Fines", str(len(unpaid_fines)), "pink")
    with m4:
        stat_card("Active Borrowed Books", str(len(active_borrows)), "green")

    tab1, tab2, tab3, tab4, tab5 = st.tabs(
        [
            "User Approvals",
            "Low-Confidence Review",
            "Fine Waivers",
            "All System Records",
            "Audit Log",
        ]
    )

    with tab1:
        st.subheader("Pending Student Registrations")
        st.write("Approve newly registered students so their ID works for borrowing and returning books.")
        if not pending:
            st.success("All caught up! No pending user registrations right now.")
        else:
            for u in pending:
                st.markdown(
                    f"""
                    <div class="item-card">
                        <strong>{u['full_name']}</strong> &nbsp;<code>{u['user_code']}</code> &nbsp;
                        {status_badge(u['approval_status'])}<br>
                        <small style="color:#6b7280;">Email: {u['email']} • Registered: {u['registered_at']}</small>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                col1, col2, _ = st.columns([1, 1, 4])
                with col1:
                    if st.button("Approve", key=f"approve_{u['user_code']}"):
                        update_user_approval(u["user_code"], "approved", staff_code)
                        st.success(f"Approved {u['user_code']}")
                        st.rerun()
                with col2:
                    if st.button("Reject", key=f"reject_{u['user_code']}"):
                        update_user_approval(u["user_code"], "rejected", staff_code)
                        st.warning(f"Rejected {u['user_code']}")
                        st.rerun()

    with tab2:
        st.subheader("Low-Confidence Book Match Review")
        if not flagged:
            st.success("No low-confidence checkouts waiting for review.")
        else:
            for item in flagged:
                st.markdown(
                    f"""
                    <div class="item-card">
                        <strong>Checkout #{item['id']}</strong> — Student ID: <code>{item['user_code']}</code><br>
                        <small style="color:#4b5563;">
                        1️⃣ {item['guess_1']} (<b>{item['conf_1']*100:.1f}%</b>) &nbsp;|&nbsp;
                        2️⃣ {item['guess_2']} (<b>{item['conf_2']*100:.1f}%</b>) &nbsp;|&nbsp;
                        3️⃣ {item['guess_3']} (<b>{item['conf_3']*100:.1f}%</b>)
                        </small>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                choice = st.selectbox(
                    "Select the actual book:",
                    options=[item["guess_1"], item["guess_2"], item["guess_3"]],
                    key=f"book_select_{item['id']}",
                )
                if st.button("Confirm Book", key=f"confirm_{item['id']}"):
                    confirm_flagged_checkout(item["id"], choice, staff_code)
                    st.success(f"Confirmed checkout #{item['id']} as '{choice}'")
                    st.rerun()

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
                        Amount: <b style="color:#dc2626;">NGN {f['amount_ngn']:.2f}</b>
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
                    if not reason.strip():
                        st.error("Please enter a reason before waiving a fine.")
                    else:
                        waive_fine(f["id"], reason.strip(), staff_code)
                        st.success(f"Waived fine #{f['id']}")
                        st.rerun()

    with tab4:
        st.subheader("All Library System Records")

        st.markdown("#### 1. Registered Users & Approval Status")
        users = get_all_users()
        if users:
            st.dataframe(pd.DataFrame(users), use_container_width=True)

        st.markdown("#### 2. Borrowed & Returned Books")
        if all_loans:
            st.dataframe(pd.DataFrame(all_loans), use_container_width=True)
        else:
            st.info("No loan records yet.")

        st.markdown("#### 3. All Fines (Unpaid, Paid & Waived)")
        all_fines = get_all_fines()
        if all_fines:
            st.dataframe(pd.DataFrame(all_fines), use_container_width=True)
        else:
            st.info("No fine records yet.")

    with tab5:
        st.subheader("System Audit Log")
        logs = get_audit_logs()
        if not logs:
            st.info("No actions recorded yet.")
        else:
            st.dataframe(pd.DataFrame(logs), use_container_width=True)
            