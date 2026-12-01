"""Identity for the app. The rest of the app asks only this module who is signed in.

Today this is backed by simulated sign-in screens (identity_pages.py) that call
the WattTime /login endpoint. Moving to real Keycloak sign-in means replacing
this module (e.g. with st.login / st.user) and deleting identity_pages.py; no
other module reads credentials or the token directly.
"""
from __future__ import annotations

from typing import Optional

import streamlit as st

import wt_api

_TOKEN = "_auth_token"
_USER = "_auth_username"


def _clear_user_state() -> None:
    """Forget everything from the previous user: their access table, selections,
    downloaded data and widget values. Stops their download if one is running."""
    job = st.session_state.get("job")
    if job is not None:
        job["cancel"].set()
    for key in list(st.session_state.keys()):
        # The usage-log session id and clock describe the browser visit, not the
        # account, so one visit stays one session across sign-in. Its "steps
        # already logged" set is reset so the new account's steps are recorded.
        if key in ("_usage_sid", "_usage_t0", "_usage_last"):
            continue
        del st.session_state[key]


def _set(username: str, token: wt_api.Token) -> None:
    # Same user signing back in after a timeout keeps their place; anyone else
    # starts clean, so they never see the previous account's regions or data.
    if st.session_state.get(_USER) != username:
        _clear_user_state()
    st.session_state[_USER] = username
    st.session_state[_TOKEN] = token


def sign_in(username: str, password: str) -> None:
    """Called only by the identity screens. Raises wt_api errors on failure."""
    token = wt_api.login(username, password)
    _set(username, token)


def is_signed_in() -> bool:
    token: Optional[wt_api.Token] = st.session_state.get(_TOKEN)
    return token is not None and token.is_valid()


def session_expired() -> bool:
    """Signed in earlier in this session, but the token has since expired."""
    token: Optional[wt_api.Token] = st.session_state.get(_TOKEN)
    return token is not None and not token.is_valid()


def username() -> Optional[str]:
    return st.session_state.get(_USER) if is_signed_in() else None


def token() -> wt_api.Token:
    """The current token. Sends the user to sign in (and stops this run) if there is none."""
    if not is_signed_in():
        require_sign_in()
    return st.session_state[_TOKEN]


def require_sign_in(reason: Optional[str] = None) -> None:
    import routes

    st.session_state.pop(_TOKEN, None)
    if reason:
        st.session_state["_auth_notice"] = reason
    st.switch_page(routes.page("signin"))


def sign_out() -> None:
    _clear_user_state()
