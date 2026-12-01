"""One record per step a visitor reaches, for reading time-to-download and drop-off.

Each step is logged the first time a session reaches it: to the console, and --
when the upgrade-request Apps Script is configured (UPGRADE_REQUEST_URL and
UPGRADE_REQUEST_KEY) -- as a row in a Google Sheet via that script's "log" action.

A row holds the UTC time, a random per-session id, the signed-in username (blank
before sign-in), the step, seconds since the session started, the selected signal
and region (blank when none is selected), the app's host, which separates
local test runs from the deployed app, and the same moment on the visitor's own
clock with their browser's time zone. Never passwords, tokens or coordinates.

Sending happens in a background thread so visitors never wait on it. A failed
send is reported on the console and otherwise ignored: losing a usage row must
not interrupt a tester.
"""
from __future__ import annotations

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
import streamlit as st

import app_secrets
import auth

_log = logging.getLogger("easy_data.usage")
if not _log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s USAGE %(message)s"))
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)
    _log.propagate = False

TIMEOUT_S = 20
_SENDER = ThreadPoolExecutor(max_workers=2, thread_name_prefix="usage")


def _host() -> str:
    url = st.context.url  # the address the visitor opened, e.g. https://x.streamlit.app/
    return urlsplit(url).netloc if url else ""


def _local_time(now_utc: datetime, browser_tz: Optional[str]) -> str:
    """The same instant on the visitor's own clock, e.g. "2026-12-01 07:05:12 (America/Denver)".
    Blank if the browser didn't report a time zone or reported one we can't look up."""
    if not browser_tz:
        return ""
    try:
        zone = ZoneInfo(browser_tz)
    except (ZoneInfoNotFoundError, ValueError):
        return ""
    return f"{now_utc.astimezone(zone):%Y-%m-%d %H:%M:%S} ({browser_tz})"


def build_row(name: str, ss, username: Optional[str], host: str, browser_tz: Optional[str] = None) -> dict:
    sel = ss.get("sel")  # None until a place is chosen; region is None if no region covers a pin
    now = datetime.now(timezone.utc)
    return {
        "time_utc": now.strftime("%Y-%m-%d %H:%M:%S"),
        "session": ss["_usage_sid"],
        "username": username or "",
        "step": name,
        "seconds": round(time.monotonic() - ss["_usage_t0"], 1),
        "signal": sel["signal"] if sel else "",
        "region": (sel["region"] or "") if sel else "",
        "host": host,
        "user_local_time": _local_time(now, browser_tz),
    }


def _send(url: str, key: str, row: dict) -> None:
    """Runs in a worker thread. Never touches Streamlit."""
    try:
        resp = requests.post(url, json={"key": key, "action": "log", "row": row}, timeout=TIMEOUT_S)
        ok = resp.ok and resp.json().get("ok") is True
    except (requests.RequestException, ValueError) as exc:
        _log.warning("usage row not saved to the sheet (%s): step=%s", type(exc).__name__, row["step"])
        return
    if not ok:
        reason = f"HTTP {resp.status_code}" if not resp.ok else "the script declined it"
        _log.warning("usage row not saved to the sheet (%s): step=%s", reason, row["step"])


def step(name: str) -> None:
    """Record the first time this session reaches `name`."""
    ss = st.session_state
    if "_usage_sid" not in ss:
        ss["_usage_sid"] = uuid.uuid4().hex[:10]
        ss["_usage_t0"] = time.monotonic()
        ss["_usage_seen"] = set()
    if name in ss["_usage_seen"]:
        return
    ss["_usage_seen"].add(name)
    row = build_row(name, ss, auth.username(), _host(), st.context.timezone)
    _log.info("session=%s step=%s t=%.1fs", row["session"], name, row["seconds"])
    url, key = app_secrets.get("UPGRADE_REQUEST_URL"), app_secrets.get("UPGRADE_REQUEST_KEY")
    if url and key:
        _SENDER.submit(_send, url, key, row)
