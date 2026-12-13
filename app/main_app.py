import pandas as pd
import streamlit as st
from db_helper import (
    authenticate,
    borrow_copy,
    get_card_png,
    get_available_copies,
    get_fines_for_user,
    get_loans_for_user,
    init_db,
    pay_fine,
    refresh_session,
    register_new_user,
    renew_loan,
    return_copy,
)
from staff_dashboard import render_staff_dashboard
from ui_theme import apply_student_theme, hero_header, stat_card, status_badge

st.set_page_config(page_title="Self-Service Library App", page_icon="📚", layout="wide")
apply_student_theme()
init_db()

if "user" not in st.session_state:
    st.session_state.user = None


def show_result(ok, message):
    """Show a backend message as success or error, then refresh the page on success."""
    if ok:
        st.session_state.flash = message
        st.rerun()
    else:
        st.error(message)


if st.session_state.user is None:
    hero_header(
        "📚 Welcome to the Self-Service Library App, What book is on your mind today?",
        "Fast, smart book checkout & student portal — Sign in or register for your Library ID",
    )
    st.info("Demo logins — Staff: `STAFF01` / `staff123`  |  Approved Student: `STU001` / `user123`")

    login_tab, register_tab = st.tabs(["Log In", "New Student Registration"])

    with login_tab:
        with st.form("login_form"):
            login = st.text_input("Username or Library ID (staff use their staff username)")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Log In")

        if submitted:
            person = authenticate(login, password)
            if person:
                st.session_state.user = person
                st.rerun()
            else:
                st.error("Invalid username, ID or password.")

    with register_tab:
        st.subheader("Get Your Student Library ID")
        st.write("Register below to get your Library ID. Staff will approve your ID before you borrow or return books.")
        st.caption("All fields are required.")
        full_name = st.text_input("Full Name", key="reg_name")
        username = st.text_input("Choose a Username", key="reg_username")
        email = st.text_input("Email Address", placeholder="name@example.com", key="reg_email")
        phone = st.text_input("Phone Number", placeholder="08012345678", key="reg_phone")
        address = st.text_area("Home Address", placeholder="House number, street, area, city", key="reg_address")
        new_password = st.text_input("Create Password", type="password", key="reg_password")

        st.markdown("**Passport Photograph**")
        st.caption("Upload a passport photo, or switch the camera on and take one. "
                   "Face the camera on a plain background.")
        uploaded = st.file_uploader("Upload a passport photo (JPG or PNG, max 5 MB)",
                                    type=["jpg", "jpeg", "png"], key="reg_upload")
        # the camera stays off until the student asks for it (privacy, and no surprise permission prompt)
        st.session_state.setdefault("reg_camera_on", False)
        camera_label = "🔴 Turn camera off" if st.session_state.reg_camera_on else "📷 Activate camera"
        if st.button(camera_label, key="reg_camera_toggle"):
            st.session_state.reg_camera_on = not st.session_state.reg_camera_on
            st.rerun()
        snapshot = st.camera_input("Take your passport photo", key="reg_camera") if st.session_state.reg_camera_on else None

        if st.button("Register & Generate My ID", type="primary", key="reg_submit"):
            photo = snapshot or uploaded          # a camera snapshot is used if both are given
            photo_bytes = photo.getvalue() if photo is not None else None
            ok, message, user_code = register_new_user(full_name, username, new_password, email, phone,
                                                       address, photo_bytes)
            if ok:
                st.session_state.reg_camera_on = False
                st.success(f"Registration successful! Your Library ID is: **{user_code}**")
                st.info("Log in with your username or this ID. You can borrow once staff approve your registration.")
            else:
                st.error(message)

else:
    current_user = refresh_session(st.session_state.user)
    if current_user is None:
        st.session_state.user = None
        st.rerun()
    st.session_state.user = current_user

    with st.sidebar:
        st.markdown("### 🎓 Library Pass")
        if current_user.get("photo"):
            st.image(current_user["photo"], width=140)
        st.write(f"**Name:** {current_user['full_name']}")
        st.write(f"**Library ID:** `{current_user['user_code']}`")
        st.write(f"**Role:** `{current_user['role'].upper()}`")
        if current_user["role"] == "user" and current_user["approval_status"] == "approved":
            st.download_button("Download my library card", get_card_png(current_user["id"]),
                               file_name=f"library-card-{current_user['user_code']}.png", mime="image/png")
        st.markdown("---")
        if st.button("Log Out"):
            st.session_state.user = None
            st.rerun()

    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))

    if current_user["role"] == "staff":
        render_staff_dashboard(current_user)
    else:
        hero_header(
            f"👋 Welcome, {current_user['full_name']}!",
            f"Library ID: {current_user['user_code']} — Track your borrowed books, returns, and fines",
        )

        status = current_user["approval_status"]
        loans = get_loans_for_user(current_user["id"])
        fines = get_fines_for_user(current_user["id"])
        active_loans = [l for l in loans if l["status"] == "borrowed"]
        returned_loans = [l for l in loans if l["status"] == "returned"]
        unpaid_total = sum(f["amount_ngn"] for f in fines if f["status"] == "unpaid")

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
            st.caption("Until the camera checkout is connected, pick the copy code printed on the book's sticker.")
            available = get_available_copies()
            if not available:
                st.info("No copies are on the shelf right now.")
            else:
                with st.form("borrow_form"):
                    copy_code = st.selectbox("Book copy", options=list(available),
                                             format_func=lambda code: available[code])
                    borrow_btn = st.form_submit_button("Borrow Book")
                if borrow_btn:
                    show_result(*borrow_copy(current_user["id"], copy_code))
        else:
            st.warning(
                f"Account Status: {status.upper()} — Please see library staff about ID "
                f"`{current_user['user_code']}` before borrowing or returning books."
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
                    col_a, col_b, col_c = st.columns([4, 1, 1])
                    with col_a:
                        st.markdown(
                            f"""
                            <div class="item-card">
                                <strong>{l['book_title']}</strong> <code>{l['copy_code']}</code> &nbsp;
                                {status_badge(l['status'])}<br>
                                <small style="color:#4b5563;">Borrowed: {l['borrowed_date']} • Due Date: <b>{l['due_date']}</b></small>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )
                    if status == "approved":
                        with col_b:
                            if st.button("Return Book", key=f"ret_{l['id']}"):
                                show_result(*return_copy(l["copy_code"]))
                        with col_c:
                            if st.button("Renew", key=f"ren_{l['id']}"):
                                show_result(*renew_loan(l["id"]))

            st.markdown("**Returned Books History:**")
            if returned_loans:
                st.dataframe(pd.DataFrame(returned_loans), width="stretch")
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
                            Overdue: <b>{f['days_overdue']} day(s)</b> • Amount: <b>NGN {f['amount_ngn']:,.2f}</b> • Note: {f['note']}
                            </small>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                with col_b:
                    if f["status"] == "unpaid":
                        if st.button("Pay Fine", key=f"pay_{f['id']}"):
                            show_result(*pay_fine(f["id"]))
