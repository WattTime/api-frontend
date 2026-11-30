"""Read optional values from Streamlit secrets (.streamlit/secrets.toml locally,
Settings -> Secrets on Community Cloud). Named app_secrets to avoid shadowing the
standard library's `secrets` module."""
from __future__ import annotations

from typing import Optional

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError


def get(name: str) -> Optional[str]:
    """The secret's value, or None if it isn't set (or there is no secrets file at all)."""
    try:
        return st.secrets[name] if name in st.secrets else None
    except StreamlitSecretNotFoundError:
        return None
