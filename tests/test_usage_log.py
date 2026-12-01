import logging
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
import requests

import usage_log


def _ss(sel=None):
    return {"_usage_sid": "abc123", "_usage_t0": time.monotonic() - 5, "sel": sel}


def test_row_has_username_step_and_selection_but_no_coordinates():
    sel = {"signal": "co2_moer", "region": "CAISO_NORTH", "region_name": "x", "pin": (37.77, -122.42)}
    row = usage_log.build_row("data_pulled", _ss(sel), "alice", "app.streamlit.app")
    assert row["username"] == "alice"
    assert row["step"] == "data_pulled"
    assert (row["signal"], row["region"], row["host"]) == ("co2_moer", "CAISO_NORTH", "app.streamlit.app")
    assert 4.5 <= row["seconds_since_start"] <= 6
    assert row["seconds_since_previous"] == row["seconds_since_start"]  # first row of the session
    assert "37.77" not in str(row) and "-122.42" not in str(row)
    assert list(row)[:13] == ["time_utc", "session", "username", "step", "seconds_since_start",
                              "seconds_since_previous", "signal", "region", "host",
                              "user_local_time", "browser", "os", "device"]
    assert list(row)[13:] == list(usage_log.DETAIL_FIELDS)


def test_row_before_sign_in_and_before_a_place_is_chosen():
    row = usage_log.build_row("landing", _ss(None), None, "localhost:8501")
    assert (row["username"], row["signal"], row["region"]) == ("", "", "")


def test_row_for_a_pin_outside_every_region():
    sel = {"signal": "co2_moer", "region": None, "region_name": None, "pin": (0.0, 0.0)}
    row = usage_log.build_row("pin_dropped", _ss(sel), "alice", "h")
    assert (row["signal"], row["region"]) == ("co2_moer", "")


class _Resp:
    def __init__(self, status, body):
        self.status_code, self.ok, self._body = status, status < 400, body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def test_send_posts_log_action(monkeypatch):
    seen = {}

    def fake_post(url, json, timeout):
        seen.update(url=url, json=json)
        return _Resp(200, {"ok": True})

    monkeypatch.setattr(usage_log.requests, "post", fake_post)
    usage_log._send("https://script.example/exec", "k", {"step": "landing"})
    assert seen["json"] == {"key": "k", "action": "log", "row": {"step": "landing"}}


@pytest.mark.parametrize("outcome", [
    requests.ConnectionError("down"),
    _Resp(500, {"ok": False}),
    _Resp(200, {"ok": False, "error": "SHEET_ID is not set"}),
    _Resp(200, ValueError("not json")),
], ids=["connection", "http-500", "declined", "html-page"])
def test_send_failure_is_reported_not_raised(monkeypatch, caplog, outcome):
    def fake_post(url, json, timeout):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(usage_log.requests, "post", fake_post)
    usage_log._log.propagate = True  # let caplog see it
    try:
        with caplog.at_level(logging.WARNING, logger="easy_data.usage"):
            usage_log._send("https://script.example/exec", "k", {"step": "landing"})
    finally:
        usage_log._log.propagate = False
    assert "not saved to the sheet" in caplog.text
    assert "script.example" not in caplog.text  # the secret URL never reaches the log


def test_user_local_time_is_the_same_instant_on_the_visitors_clock():
    row = usage_log.build_row("landing", _ss(None), None, "h", "America/Denver")
    utc = datetime.strptime(row["time_utc"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    expected = utc.astimezone(ZoneInfo("America/Denver")).strftime("%Y-%m-%d %H:%M:%S")
    assert row["user_local_time"] == f"{expected} (America/Denver)"


@pytest.mark.parametrize("tz", [None, "", "Not/AZone"])
def test_user_local_time_blank_without_a_usable_time_zone(tz):
    assert usage_log.build_row("landing", _ss(None), None, "h", tz)["user_local_time"] == ""


def test_script_columns_match_the_row_the_app_sends():
    import re
    from pathlib import Path
    gs = Path(__file__).resolve().parents[1].joinpath("scripts", "upgrade_request.gs").read_text(encoding="utf-8")
    block = re.search(r"const LOG_COLUMNS = \[(.*?)\];", gs, re.S).group(1)
    script_cols = re.findall(r"'([a-z_]+)'", block)
    row = usage_log.build_row("landing", _ss(None), None, "h")
    assert script_cols == list(row)


@pytest.mark.parametrize("ua,expected", [
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
     ("Chrome 131", "Windows", "desktop")),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
     ("Edge 131", "Windows", "desktop")),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
     ("Safari 18", "macOS", "desktop")),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0",
     ("Firefox 133", "macOS", "desktop")),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
     ("Safari 18", "iOS", "mobile")),
    ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
     ("Chrome 131", "Android", "mobile")),
    ("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/131.0 Mobile/15E148 Safari/604.1",
     ("Chrome 131", "iOS", "tablet")),
    (None, ("", "", "")),
])
def test_parse_user_agent(ua, expected):
    assert usage_log.parse_user_agent(ua) == expected


def test_details_fill_their_columns_and_others_stay_blank():
    row = usage_log.build_row("data_pulled", _ss(None), "alice", "h",
                              details={"date_range_days": 30, "quick_range": "Past month"})
    assert (row["date_range_days"], row["quick_range"], row["units"], row["error"]) == (30, "Past month", "", "")


def test_unknown_detail_field_is_a_bug_not_a_silent_column():
    with pytest.raises(ValueError):
        usage_log.build_row("x", _ss(None), None, "h", details={"colour": "red"})


def test_seconds_since_previous_counts_from_the_last_row():
    ss = _ss(None)
    ss["_usage_last"] = time.monotonic() - 2
    row = usage_log.build_row("pin_dropped", ss, "alice", "h")
    assert 4.5 <= row["seconds_since_start"] <= 6
    assert 1.5 <= row["seconds_since_previous"] <= 3
