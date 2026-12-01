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
import re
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


# Extra columns that particular steps fill in (blank on other rows).
DETAIL_FIELDS = (
    "date_range_days",   # data_pulled: days in the chosen range
    "quick_range",       # data_pulled: quick-range button used, or "custom"
    "download_seconds",  # data_pulled: Get data -> data ready
    "download_chunks",   # data_pulled: API requests the download needed
    "units",             # csv_downloaded
    "resolution",        # csv_downloaded
    "color_style",       # csv_downloaded
    "error",             # error: the message shown
)


def parse_user_agent(ua: Optional[str]) -> tuple:
    """(browser, os, device) from a User-Agent string, coarsely: "Chrome 131",
    "Windows", "desktop". Order matters: Edge and Opera also say "Chrome", and
    Chrome also says "Safari". Unknowns are blank."""
    if not ua:
        return "", "", ""
    browser = ""
    for label, pattern in (
        ("Edge", r"Edg(?:e|A|iOS)?/(\d+)"),
        ("Opera", r"(?:OPR|Opera)/(\d+)"),
        # Automated browsers (link previews, screenshot services, test scripts)
        ("Headless Chrome", r"HeadlessChrome/(\d+)"),
        ("Firefox", r"(?:Firefox|FxiOS)/(\d+)"),
        ("Chrome", r"(?:Chrome|CriOS)/(\d+)"),
        ("Safari", r"Version/(\d+).*Safari/"),
    ):
        m = re.search(pattern, ua)
        if m:
            browser = f"{label} {m.group(1)}"
            break
    if "iPhone" in ua or "iPad" in ua:
        os_name = "iOS"
    elif "Android" in ua:
        os_name = "Android"
    elif "Windows" in ua:
        os_name = "Windows"
    elif "CrOS" in ua:
        os_name = "ChromeOS"
    elif "Mac OS X" in ua or "Macintosh" in ua:
        os_name = "macOS"
    elif "Linux" in ua:
        os_name = "Linux"
    else:
        os_name = ""
    if "iPad" in ua or ("Android" in ua and "Mobile" not in ua):
        device = "tablet"
    elif "Mobi" in ua or "iPhone" in ua:
        device = "mobile"
    else:
        device = "desktop"
    return browser, os_name, device


def build_row(
    name: str,
    ss,
    username: Optional[str],
    host: str,
    browser_tz: Optional[str] = None,
    user_agent: Optional[str] = None,
    details: Optional[dict] = None,
) -> dict:
    details = details or {}
    unknown = set(details) - set(DETAIL_FIELDS)
    if unknown:
        raise ValueError(f"unknown usage fields: {sorted(unknown)}")
    sel = ss.get("sel")  # None until a place is chosen; region is None if no region covers a pin
    now = datetime.now(timezone.utc)
    clock = time.monotonic()
    browser, os_name, device = parse_user_agent(user_agent)
    row = {
        "time_utc": now.strftime("%Y-%m-%d %H:%M:%S"),
        "session": ss["_usage_sid"],
        "username": username or "",
        "step": name,
        "seconds_since_start": round(clock - ss["_usage_t0"], 1),
        "signal": sel["signal"] if sel else "",
        "region": (sel["region"] or "") if sel else "",
        "host": host,
        "user_local_time": _local_time(now, browser_tz),
        "browser": browser,
        "os": os_name,
        "device": device,
    }
    row.update({f: details.get(f, "") for f in DETAIL_FIELDS})
    return row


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


def _record(name: str, details: dict) -> None:
    ss = st.session_state
    row = build_row(
        name, ss, auth.username(), _host(), st.context.timezone, st.context.headers.get("User-Agent"), details
    )
    extra = " ".join(f"{k}={v}" for k, v in details.items() if k != "error")
    _log.info("session=%s step=%s t=%.1fs %s", row["session"], name, row["seconds_since_start"], extra)
    url, key = app_secrets.get("UPGRADE_REQUEST_URL"), app_secrets.get("UPGRADE_REQUEST_KEY")
    if url and key:
        _SENDER.submit(_send, url, key, row)


def _session() -> None:
    ss = st.session_state
    if "_usage_sid" not in ss:
        ss["_usage_sid"] = uuid.uuid4().hex[:10]
        ss["_usage_t0"] = time.monotonic()
    if "_usage_seen" not in ss:  # also after sign-in/out, which keeps the id but clears this
        ss["_usage_seen"] = set()


def step(name: str, once: bool = True, **details) -> None:
    """Record that this session reached `name`. With once=True (the default) only
    the first time; once=False for repeatable events such as downloads. `details`
    fill the matching DETAIL_FIELDS columns."""
    _session()
    seen = st.session_state["_usage_seen"]
    if once:
        if name in seen:
            return
        seen.add(name)
    _record(name, details)


def show_error(message: str, status: Optional[int] = None) -> None:
    """Show an error to the visitor and record it (each distinct message once per
    session, so an error that stays on screen across reruns isn't logged repeatedly).
    `status` is the API's HTTP status when the error came from the API; it is
    recorded ("HTTP 400: ...") but not shown to the visitor."""
    st.error(message)
    _session()
    seen = st.session_state["_usage_seen"]
    key = ("error", message)
    if key not in seen:
        seen.add(key)
        _record("error", {"error": f"HTTP {status}: {message}" if status else message})
