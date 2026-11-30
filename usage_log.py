"""One log line per step a visitor reaches, for reading time-to-download and drop-off.

Logged: a random per-session id, the step name, and seconds since the session
started. Never usernames, credentials, coordinates or regions.
"""
from __future__ import annotations

import logging
import time
import uuid

import streamlit as st

_log = logging.getLogger("easy_data.usage")
if not _log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s USAGE %(message)s"))
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)
    _log.propagate = False


def step(name: str) -> None:
    """Log the first time this session reaches `name`."""
    ss = st.session_state
    if "_usage_sid" not in ss:
        ss["_usage_sid"] = uuid.uuid4().hex[:10]
        ss["_usage_t0"] = time.monotonic()
        ss["_usage_seen"] = set()
    if name in ss["_usage_seen"]:
        return
    ss["_usage_seen"].add(name)
    _log.info("session=%s step=%s t=%.1fs", ss["_usage_sid"], name, time.monotonic() - ss["_usage_t0"])
