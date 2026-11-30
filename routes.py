"""Page registry. Identity screens get their own URL paths, as a real sign-in redirect would.

Pages are rebuilt on every call (cheap) rather than held in a module global, so no
Streamlit page object is shared between visitors' sessions. st.switch_page matches
pages by URL path, so a freshly built page is equivalent to the one in navigation.
"""
from __future__ import annotations

import streamlit as st


def _pages() -> dict:
    import identity_pages
    import main_page

    return {
        "main": st.Page(main_page.render, title="WattTime Historical Data Download", url_path="main", default=True),
        "signin": st.Page(identity_pages.sign_in, title="Sign in -- WattTime account", url_path="signin"),
        "register": st.Page(identity_pages.register, title="Create account -- WattTime account", url_path="register"),
        "verify": st.Page(identity_pages.verify_email, title="Verify email -- WattTime account", url_path="verify-email"),
        "reset": st.Page(identity_pages.forgot_password, title="Reset password -- WattTime account", url_path="reset-password"),
    }


def page(name: str):
    return _pages()[name]


def all_pages() -> list:
    return list(_pages().values())
