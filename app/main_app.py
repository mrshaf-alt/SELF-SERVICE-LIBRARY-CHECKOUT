import pandas as pd
import streamlit as st
from auth import verify_password
from db_helper import (
    borrow_book,
    get_fines_for_user,
    get_loans_for_user,
    get_user_by_code,
    init_mock_db,
    log_audit,
    pay_fine,
    register_new_user,
    return_book,
)
from staff_dashboard import render_staff_dashboard
from ui_theme import apply_student_theme, hero_header, stat_card, status_badge

st.set_page_config(page_title="Self-Service Library App", page_icon="📚", layout="wide")
apply_student_theme()
init_mock_db()

if "user" not in st.session_state:
    st.session_state.user = None

if st.session_state.user is None:
    hero_header(
        "📚 Welcome to the Self-Service Library App, What book is on your mind today?",
        "Fast, smart book checkout & student portal — Sign in or register for your Library ID",
    )
    st.info("Demo logins — Staff: `STAFF01` / `staff123`  |  Approved Student: `STU001` / `user123`")

    login_tab, register_tab = st.tabs(["Log In", "New Student Registration"])

    with login_tab:
        with st.form("login_form"):
            user_code = st.text_input("System User ID or Staff ID (e.g., STU001 or STAFF01)")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Log In")

        if submitted:
            record = get_user_by_code(user_code)
            if record and verify_password(password, record["password_hash"]):
                st.session_state.user = record
                if record["role"] == "staff":
                    log_audit(record["user_code"], "staff_login", record["user_code"], "Logged into staff dashboard")
                st.rerun()
            else:
                st.error("Invalid ID or password.")

    with register_tab:
        st.subheader("Get Your Student Library ID")
        st.write("Register below to generate your System User ID. Staff will approve your ID before you borrow or return books.")
        with st.form("register_form"):
            full_name = st.text_input("Full Name")
            email = st.text_input("Email Address")
            new_password = st.text_input("Create Password", type="password")
            reg_submitted = st.form_submit_button("Register & Generate My ID")

        if reg_submitted:
            if not full_name.strip() or not email.strip() or not new_password.strip():
                st.error("Please fill in all fields.")
            else:
                generated_id = register_new_user(full_name, email, new_password)
                st.success(f"Registration successful! Your System User ID is: **{generated_id}**")
                st.info("Keep your ID safe! Once staff approves your registration, log in with this ID to borrow and return books.")

else:
    current_user = get_user_by_code(st.session_state.user["user_code"])
    st.session_state.user = current_user

    with st.sidebar:
        st.markdown("### 🎓 Library Pass")
        st.write(f"**Name:** {current_user['full_name']}")
        st.write(f"**System ID:** `{current_user['user_code']}`")
        st.write(f"**Role:** `{current_user['role'].upper()}`")
        st.markdown("---")
        if st.button("Log Out"):
            st.session_state.user = None
            st.rerun()

    if current_user["role"] == "staff":
        render_staff_dashboard(current_user)
    else:
        hero_header(
            f"👋 Welcome, {current_user['full_name']}!",
            f"Student ID: {current_user['user_code']} — Track your borrowed books, returns, and fines",
        )

        status = current_user["approval_status"]
        loans = get_loans_for_user(current_user["user_code"])
        fines = get_fines_for_user(current_user["user_code"])
        active_loans = [l for l in loans if l["status"] == "borrowed"]
        returned_loans = [l for l in loans if l["status"] == "returned"]
        unpaid_total = sum(f["amount_ngn"] for f in fines if f["status"] == "unpaid")

        # Colorful student stats row
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            stat_card("Account Status", status.upper(), "green" if status == "approved" else "amber")
        with c2:
            stat_card("Books Borrowed", str(len(active_loans)), "blue")
        with c3:
            stat_card("Books Returned", str(len(returned_loans)), "purple")
        with c4:
            stat_card("Unpaid Fines", f"NGN {unpaid_total:,.0f}", "pink" if unpaid_total > 0 else "green")

        if status == "approved":
            st.success("Your Library ID is APPROVED — You are cleared to borrow and return books.")

            st.subheader("Borrow a Book")
            with st.form("borrow_form"):
                col1, col2 = st.columns(2)
                with col1:
                    book_id = st.text_input("Book Code (e.g., BK005)")
                with col2:
                    book_title = st.text_input("Book Title")
                borrow_btn = st.form_submit_button("Borrow Book")

            if borrow_btn:
                if not book_id.strip() or not book_title.strip():
                    st.error("Enter both Book Code and Book Title.")
                else:
                    borrow_book(current_user["user_code"], book_id, book_title)
                    st.success(f"Borrowed '{book_title}'!")
                    st.rerun()
        else:
            st.warning(
                f"Account Status: {status.upper()} — Please wait for library staff to approve ID `{current_user['user_code']}` before borrowing or returning books."
            )

        st.subheader("Your Borrowed & Returned Books")
        if not loans:
            st.info("No book records yet.")
        else:
            st.markdown("**Currently Borrowed Books:**")
            if not active_loans:
                st.write("None right now.")
            else:
                for l in active_loans:
                    col_a, col_b = st.columns([4, 1])
                    with col_a:
                        st.markdown(
                            f"""
                            <div class="item-card">
                                <strong>{l['book_title']}</strong> <code>{l['book_id']}</code> &nbsp;
                                {status_badge(l['status'])}<br>
                                <small style="color:#4b5563;">Borrowed: {l['borrowed_date']} • Due Date: <b>{l['due_date']}</b></small>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
                    with col_b:
                        if status == "approved":
                            if st.button("Return Book", key=f"ret_{l['id']}"):
                                return_book(l["id"], current_user["user_code"])
                                st.success(f"Returned '{l['book_title']}'!")
                                st.rerun()

            st.markdown("**Returned Books History:**")
            if returned_loans:
                st.dataframe(pd.DataFrame(returned_loans), use_container_width=True)
            else:
                st.write("No returned books yet.")

        st.subheader("Your Fines (Unpaid, Paid & Waived)")
        if not fines:
            st.info("You have no fine records.")
        else:
            for f in fines:
                col_a, col_b = st.columns([4, 1])
                with col_a:
                    st.markdown(
                        f"""
                        <div class="item-card">
                            <strong>{f['book_title']}</strong> &nbsp; {status_badge(f['status'])}<br>
                            <small style="color:#4b5563;">
                            Overdue: <b>{f['days_overdue']} day(s)</b> • Amount: <b>NGN {f['amount_ngn']:.2f}</b> • Note: {f['note']}
                            </small>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                with col_b:
                    if f["status"] == "unpaid":
                        if st.button("Pay Fine", key=f"pay_{f['id']}"):
                            pay_fine(f["id"], current_user["user_code"])
                            st.success("Fine paid!")
                            st.rerun()