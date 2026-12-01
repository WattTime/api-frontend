"""Simulated identity-provider screens (sign in, create account, verify email, reset password).

They stand in for WattTime's future Keycloak-hosted pages: the data app itself has
no credential fields. These are the only screens that handle a password, and the
password is used for one API call and not stored.
"""
from __future__ import annotations

import re

import streamlit as st

import auth
import routes
import usage_log
import wt_api

PASSWORD_RULE = "At least 8 characters, including a letter, a number and a special character (such as ! @ # $)."
# From the API's /register error text: "less than 24 characters and only include
# alphanumerics or special characters (@, _, -, .)". Not in the published spec.
USERNAME_MAX = 23
USERNAME_RULE = f"Up to {USERNAME_MAX} characters: letters, numbers and @ _ - . only (no spaces)."
_USERNAME_RE = re.compile(r"^[A-Za-z0-9@_.\-]+$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def username_problems(user: str) -> list:
    """Plain-language reasons the API would reject this username (empty = fine)."""
    problems = []
    if not user:
        return ["Choose a username."]
    if len(user) > USERNAME_MAX:
        problems.append(f"Username is {len(user)} characters; the limit is {USERNAME_MAX}.")
    bad = sorted({c for c in user if not _USERNAME_RE.match(c)})
    if bad:
        shown = " ".join("space" if c == " " else c for c in bad)
        problems.append(f"Username can't contain: {shown}. Use letters, numbers and @ _ - . only.")
    return problems


# /register answers 400 {"error": "Failed to create user"} when the username is
# already taken (checked against the live API 2026-12-01); it may say the same for
# other conflicts, such as an email that already has an account.
_REGISTER_GENERIC_FAILURE = "Failed to create user"
REGISTER_CONFLICT_HELP = (
    "We couldn't create the account. The username may already be taken, or this email "
    "may already have an account. Try a different username, or, if you've used the "
    "WattTime API before, sign in or reset your password."
)


def register_failure_message(exc: wt_api.WattTimeError) -> str:
    """What to tell the visitor when /register refuses."""
    if exc.status == 400 and exc.message.strip() == _REGISTER_GENERIC_FAILURE:
        return REGISTER_CONFLICT_HELP
    return f"We couldn't create the account: {exc.message}"


def password_problems(pw: str) -> list:
    problems = []
    if len(pw) < 8:
        problems.append("at least 8 characters")
    if not re.search(r"[A-Za-z]", pw):
        problems.append("a letter")
    if not re.search(r"\d", pw):
        problems.append("a number")
    if not re.search(r"[^A-Za-z0-9]", pw):
        problems.append("a special character")
    return problems


def _card():
    """Centered card with the account-service header, like a hosted sign-in page."""
    st.markdown(
        "<style>[data-testid='stHeader']{display:none}</style>"
        "<div style='text-align:center;margin:2.5rem 0 1rem'>"
        "<div style='font-family:\"Lexend Deca\",sans-serif;font-weight:700;font-size:1.9rem'>WattTime</div>"
        "<div style='color:#434343;font-size:0.95rem'>Account</div></div>",
        unsafe_allow_html=True,
    )
    _, mid, _ = st.columns([1, 1.4, 1])
    return mid.container(border=True)


def _notice():
    note = st.session_state.pop("_auth_notice", None)
    if note:
        st.info(note)


def sign_in():
    usage_log.step("signin_screen")
    with _card():
        st.subheader("Sign in to your account")
        _notice()
        with st.form("signin", border=False):
            user = st.text_input("Username", autocomplete="username")
            pw = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submitted:
            if not user or not pw:
                usage_log.show_error("Enter your username and password.")
            else:
                try:
                    auth.sign_in(user.strip(), pw)
                except wt_api.BadCredentials:
                    usage_log.show_error("Invalid username or password.")
                except wt_api.Forbidden:
                    usage_log.show_error(
                        "This account can't sign in yet. If you just created it, click the link in "
                        "the verification email we sent, then try again."
                    )
                except wt_api.WattTimeError as exc:  # rate limit, outage, no response
                    usage_log.show_error(f"Sign-in didn't work: {exc.message}", exc.status)
                else:
                    usage_log.step("signed_in")
                    st.switch_page(routes.page("main"))
        c1, c2 = st.columns(2)
        if c1.button("Forgot password?", type="tertiary"):
            st.switch_page(routes.page("reset"))
        if c2.button("New user? Create account", type="tertiary"):
            st.switch_page(routes.page("register"))
        if st.button("Back to data download", type="tertiary"):
            st.switch_page(routes.page("main"))


def register():
    usage_log.step("register_screen")
    with _card():
        st.subheader("Create your account")
        with st.form("register", border=False):
            user = st.text_input("Username", help="You'll use this to sign in.", autocomplete="username")
            st.caption(USERNAME_RULE)
            email = st.text_input("Work email", help="We'll send a link to confirm it.", autocomplete="email")
            org = st.text_input("Organization", autocomplete="organization")
            pw = st.text_input("Password", type="password", autocomplete="new-password")
            pw2 = st.text_input("Confirm password", type="password", autocomplete="new-password")
            st.caption(PASSWORD_RULE)
            submitted = st.form_submit_button("Create account", type="primary", width="stretch")
        if submitted:
            errors = []
            errors.extend(username_problems(user.strip()))
            if not _EMAIL_RE.match(email.strip()):
                errors.append("Enter a valid email address.")
            if not org.strip():
                errors.append("Enter your organization.")
            problems = password_problems(pw)
            if problems:
                errors.append("Password needs " + ", ".join(problems) + ".")
            elif pw != pw2:
                errors.append("The two passwords don't match.")
            for e in errors:
                usage_log.show_error(e)
            if not errors:
                try:
                    wt_api.register(user.strip(), pw, email.strip(), org.strip())
                except wt_api.WattTimeError as exc:
                    usage_log.show_error(register_failure_message(exc), exc.status)
                else:
                    usage_log.step("registered")
                    st.session_state["_pending_user"] = user.strip()
                    st.session_state["_pending_email"] = email.strip()
                    st.switch_page(routes.page("verify"))
        if st.button("Already have an account? Sign in", type="tertiary"):
            st.switch_page(routes.page("signin"))


def verify_email():
    usage_log.step("verify_screen")
    email = st.session_state.get("_pending_email", "your email address")
    with _card():
        st.subheader("Check your email")
        st.write(
            f"We sent a verification link to **{email}**. Click the link in that email, "
            "then come back here and sign in."
        )
        st.caption("It can take a few minutes to arrive. Check your spam folder if you don't see it.")
        if st.button("I've verified -- continue to sign in", type="primary", width="stretch"):
            st.session_state["_auth_notice"] = "Email verified? Sign in with your new account."
            st.switch_page(routes.page("signin"))


def forgot_password():
    usage_log.step("reset_screen")
    with _card():
        st.subheader("Reset your password")
        with st.form("reset", border=False):
            user = st.text_input("Username", autocomplete="username")
            submitted = st.form_submit_button("Email me a reset link", type="primary", width="stretch")
        if submitted:
            if not user.strip():
                usage_log.show_error("Enter your username.")
            else:
                try:
                    wt_api.request_password_reset(user.strip())
                except wt_api.WattTimeError as exc:
                    usage_log.show_error(f"We couldn't send a reset link: {exc.message}", exc.status)
                else:
                    st.success("If that account exists, we've emailed it a link to reset the password.")
        if st.button("Back to sign in", type="tertiary"):
            st.switch_page(routes.page("signin"))
