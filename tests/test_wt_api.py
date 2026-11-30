import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

import wt_api
from wt_api import (
    BadCredentials,
    BadRequest,
    Forbidden,
    HistoricalResult,
    NotFound,
    RateLimited,
    Token,
    WattTimeError,
)

UTC = timezone.utc
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def make_response(status, body=None, text=None):
    """A real requests.Response with a JSON or plain-text body."""
    resp = requests.Response()
    resp.status_code = status
    if body is not None:
        resp._content = json.dumps(body).encode("utf-8")
        resp.headers["content-type"] = "application/json"
    else:
        resp._content = (text or "").encode("utf-8")
        resp.headers["content-type"] = "text/plain; charset=utf-8"
    resp.encoding = "utf-8"
    return resp


def token():
    return Token("tok", datetime.now(UTC) + timedelta(minutes=20))


def meta(units="lbs_co2_per_mwh", model_date="2026-03-01"):
    return {
        "data_point_period_seconds": 300,
        "region": "CAISO_NORTH",
        "signal_type": "co2_moer",
        "units": units,
        "model": {"date": model_date, "type": "binned_regression"},
        "warnings": [],
    }


# --------------------------------------------------------------- historical_chunks


def test_chunks_short_span_is_one_chunk():
    end = T0 + timedelta(days=5)
    assert wt_api.historical_chunks(T0, end) == [(T0, end)]


def test_chunks_exactly_31_days_is_one_chunk():
    end = T0 + timedelta(days=31)
    assert wt_api.historical_chunks(T0, end) == [(T0, end)]


def test_chunks_31_days_plus_one_second_is_two_chunks():
    end = T0 + timedelta(days=31, seconds=1)
    chunks = wt_api.historical_chunks(T0, end)
    assert len(chunks) == 2
    assert chunks[0] == (T0, T0 + timedelta(days=31))
    assert chunks[1] == (T0 + timedelta(days=31), end)


def test_chunks_100_days_contiguous_and_bounded():
    end = T0 + timedelta(days=100)
    chunks = wt_api.historical_chunks(T0, end)
    assert chunks[0][0] == T0
    assert chunks[-1][1] == end
    for prev, cur in zip(chunks, chunks[1:]):
        assert cur[0] == prev[1]
    for s, e in chunks:
        assert e - s <= timedelta(days=31)
        assert e > s


def test_chunks_naive_datetimes_raise():
    with pytest.raises(ValueError):
        wt_api.historical_chunks(datetime(2026, 1, 1), datetime(2026, 1, 2))
    with pytest.raises(ValueError):
        wt_api.historical_chunks(T0, datetime(2026, 1, 2))


def test_chunks_end_before_start_raises():
    with pytest.raises(ValueError):
        wt_api.historical_chunks(T0, T0 - timedelta(seconds=1))


# --------------------------------------------------------------- historical()


def _boundary_iso(days):
    return (T0 + timedelta(days=days)).isoformat()


def test_historical_dedupes_boundary_and_sorts(monkeypatch):
    start, end = T0, T0 + timedelta(days=40)
    boundary = _boundary_iso(31)
    bodies = [
        {
            "data": [
                {"point_time": boundary, "value": 3.0},
                {"point_time": _boundary_iso(0), "value": 1.0},
                {"point_time": _boundary_iso(10), "value": 2.0},
            ],
            "meta": meta(),
        },
        {
            "data": [
                {"point_time": _boundary_iso(40), "value": 5.0},
                {"point_time": boundary, "value": 3.0},
                {"point_time": _boundary_iso(35), "value": 4.0},
            ],
            "meta": meta(),
        },
    ]
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return make_response(200, bodies[len(calls) - 1])

    monkeypatch.setattr(wt_api.requests, "get", fake_get)
    progress = []
    result = wt_api.historical(
        token(), "CAISO_NORTH", "co2_moer", start, end, progress=lambda i, n: progress.append((i, n))
    )
    times = [p["point_time"] for p in result.points]
    assert len(calls) == 2
    assert all(url.endswith("/v3/historical") for url, _ in calls)
    assert len(times) == len(set(times)) == 5
    assert times == sorted(times)
    assert [p["value"] for p in result.points] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert progress == [(1, 2), (2, 2)]


def test_historical_all_empty_is_not_an_error(monkeypatch):
    monkeypatch.setattr(
        wt_api.requests, "get", lambda url, **kw: make_response(200, {"data": [], "meta": meta()})
    )
    result = wt_api.historical(token(), "CAISO_NORTH", "co2_moer", T0, T0 + timedelta(days=40))
    assert isinstance(result, HistoricalResult)
    assert result.points == []


def test_historical_units_change_raises(monkeypatch):
    bodies = iter(
        [
            {"data": [{"point_time": _boundary_iso(0), "value": 1.0}], "meta": meta(units="lbs_co2_per_mwh")},
            {"data": [{"point_time": _boundary_iso(35), "value": 1.0}], "meta": meta(units="kg_co2_per_mwh")},
        ]
    )
    monkeypatch.setattr(wt_api.requests, "get", lambda url, **kw: make_response(200, next(bodies)))
    with pytest.raises(WattTimeError):
        wt_api.historical(token(), "CAISO_NORTH", "co2_moer", T0, T0 + timedelta(days=40))


def test_historical_reports_first_meta_before_later_chunks(monkeypatch):
    events = []

    def fake_get(url, **kw):
        events.append("get")
        return make_response(200, {"data": [], "meta": meta()})

    monkeypatch.setattr(wt_api.requests, "get", fake_get)
    wt_api.historical(
        token(), "CAISO_NORTH", "co2_moer", T0, T0 + timedelta(days=70),
        on_first_meta=lambda m: events.append(("meta", m["units"])),
    )
    assert events == ["get", ("meta", meta()["units"]), "get", "get"]


def test_historical_collects_warnings_across_chunks(monkeypatch):
    w1 = {"type": "MISSING_DATA", "message": "17 records missing"}
    w2 = {"type": "OTHER", "message": "something else"}
    bodies = iter([
        {"data": [], "meta": {**meta(), "warnings": [w1]}},
        {"data": [], "meta": {**meta(), "warnings": [w1, w2]}},
        {"data": [], "meta": meta()},
    ])
    monkeypatch.setattr(wt_api.requests, "get", lambda url, **kw: make_response(200, next(bodies)))
    res = wt_api.historical(token(), "SPP", "co2_aoer", T0, T0 + timedelta(days=70))
    assert res.warnings == [w1, w2]


def test_historical_interval_change_raises(monkeypatch):
    m2 = {**meta(), "data_point_period_seconds": 3600}
    bodies = iter([{"data": [], "meta": meta()}, {"data": [], "meta": m2}])
    monkeypatch.setattr(wt_api.requests, "get", lambda url, **kw: make_response(200, next(bodies)))
    with pytest.raises(WattTimeError):
        wt_api.historical(token(), "CAISO_NORTH", "co2_moer", T0, T0 + timedelta(days=40))


# --------------------------------------------------------------- status mapping


def _raise(resp):
    with pytest.raises(WattTimeError) as exc:
        wt_api._raise_for_status(resp)
    return exc.value


def test_status_400_bad_request_with_code_and_message():
    msg = "You must provide a valid signal type..."
    err = _raise(make_response(400, {"error": "INVALID_SIGNAL_TYPE", "message": msg}))
    assert type(err) is BadRequest
    assert err.code == "INVALID_SIGNAL_TYPE"
    assert err.message == msg
    assert err.status == 400


def test_status_401_bad_credentials_plain_text():
    err = _raise(make_response(401, text="Unauthorized"))
    assert type(err) is BadCredentials
    assert err.message == "Unauthorized"


def test_status_403_forbidden_plain_text():
    err = _raise(make_response(403, text="Please verify your email address"))
    assert type(err) is Forbidden
    assert err.message == "Please verify your email address"


def test_status_404_error_only_body():
    text = "No coverage available for these coordinates and signal_type"
    err = _raise(make_response(404, {"error": text}))
    assert type(err) is NotFound
    assert err.message == text


def test_status_429_rate_limited():
    err = _raise(make_response(429, text="Too many requests"))
    assert type(err) is RateLimited


def test_status_500_is_base_class_only():
    err = _raise(make_response(500, text="Internal Server Error"))
    assert type(err) is WattTimeError
    for sub in (BadRequest, BadCredentials, Forbidden, NotFound, RateLimited):
        assert not isinstance(err, sub)
    assert err.message == "Internal Server Error"


def test_status_ok_does_not_raise():
    wt_api._raise_for_status(make_response(200, {"data": []}))


# --------------------------------------------------------------- login / register


def test_login_basic_auth_and_expiry(monkeypatch):
    seen = {}

    def fake_request(method, url, **kwargs):
        seen["method"], seen["url"] = method, url
        seen.update(kwargs)
        return make_response(200, {"token": "abc123"})

    monkeypatch.setattr(wt_api.requests, "request", fake_request)
    before = datetime.now(UTC)
    tok = wt_api.login("alice", "pw!")
    assert seen["url"].endswith("/login")
    assert seen["method"] == "GET"
    assert seen["auth"] == ("alice", "pw!")
    assert tok.value == "abc123"
    assert "abc123" not in repr(tok)  # the bearer token never shows up in a repr
    assert before + timedelta(minutes=27) <= tok.expires_at <= before + timedelta(minutes=29)
    assert tok.is_valid()
    assert not tok.is_valid(tok.expires_at + timedelta(seconds=1))
    assert not tok.is_valid(tok.expires_at)


def test_register_posts_json(monkeypatch):
    seen = {}

    def fake_request(method, url, **kwargs):
        seen["method"], seen["url"] = method, url
        seen.update(kwargs)
        return make_response(200, {"user": "alice", "ok": "User created"})

    monkeypatch.setattr(wt_api.requests, "request", fake_request)
    out = wt_api.register("alice", "pw!", "a@example.org", "Acme")
    assert seen["url"].endswith("/register")
    assert seen["json"] == {"username": "alice", "password": "pw!", "email": "a@example.org", "org": "Acme"}
    assert out == {"user": "alice", "ok": "User created"}


@pytest.mark.parametrize("fn,args", [
    (wt_api.login, ("alice", "pw")),
    (wt_api.register, ("alice", "pw", "a@example.org", "Acme")),
    (wt_api.request_password_reset, ("alice",)),
])
def test_auth_calls_turn_network_failures_into_service_unavailable(monkeypatch, fn, args):
    def boom(method, url, **kwargs):
        raise requests.ConnectionError(f"failed to reach {url}?username=alice")

    monkeypatch.setattr(wt_api.requests, "request", boom)
    with pytest.raises(wt_api.ServiceUnavailable) as exc:
        fn(*args)
    assert "alice" not in exc.value.message


def test_html_error_body_is_not_shown_verbatim():
    resp = make_response(502, text="<html><body>Bad gateway from the load balancer</body></html>")
    with pytest.raises(WattTimeError) as exc:
        wt_api._raise_for_status(resp)
    assert "<html>" not in exc.value.message


# --------------------------------------------------------------- retries in _get


@pytest.fixture
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr(wt_api.time, "sleep", waits.append)
    return waits


def _sequence_get(monkeypatch, outcomes):
    """requests.get returns/raises each outcome in turn; returns the call counter."""
    calls = {"n": 0}

    def fake_get(url, **kw):
        outcome = outcomes[calls["n"]]
        calls["n"] += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(wt_api.requests, "get", fake_get)
    return calls


def test_get_retries_timeout_then_succeeds(monkeypatch, no_sleep):
    calls = _sequence_get(monkeypatch, [requests.ReadTimeout("slow"), make_response(200, {"ok": 1})])
    assert wt_api._get(token(), "/v3/x", {}) == {"ok": 1}
    assert calls["n"] == 2
    assert no_sleep == [wt_api.RETRY_DELAYS_S[0]]


def test_get_retries_5xx_then_succeeds(monkeypatch, no_sleep):
    calls = _sequence_get(monkeypatch, [make_response(503, text="busy"), make_response(200, {"ok": 1})])
    assert wt_api._get(token(), "/v3/x", {}) == {"ok": 1}
    assert calls["n"] == 2


def test_get_gives_up_on_repeated_timeouts(monkeypatch, no_sleep):
    n = 1 + len(wt_api.RETRY_DELAYS_S)
    calls = _sequence_get(monkeypatch, [requests.ReadTimeout("slow")] * n)
    with pytest.raises(wt_api.ServiceUnavailable) as exc:
        wt_api._get(token(), "/v3/x", {})
    assert calls["n"] == n
    assert "didn't respond" in exc.value.message
    assert no_sleep == list(wt_api.RETRY_DELAYS_S)


def test_get_repeated_429_raises_rate_limited(monkeypatch, no_sleep):
    n = 1 + len(wt_api.RETRY_DELAYS_S)
    _sequence_get(monkeypatch, [make_response(429, text="slow down")] * n)
    with pytest.raises(RateLimited):
        wt_api._get(token(), "/v3/x", {})


def test_get_does_not_retry_client_errors(monkeypatch, no_sleep):
    calls = _sequence_get(monkeypatch, [make_response(403, text="Forbidden")])
    with pytest.raises(Forbidden):
        wt_api._get(token(), "/v3/x", {})
    assert calls["n"] == 1
    assert no_sleep == []


def test_get_retries_truncated_body_then_succeeds(monkeypatch, no_sleep):
    # ChunkedEncodingError (connection dropped mid-body) is not a ConnectionError subclass.
    calls = _sequence_get(monkeypatch, [requests.exceptions.ChunkedEncodingError("cut"), make_response(200, {"ok": 1})])
    assert wt_api._get(token(), "/v3/x", {}) == {"ok": 1}
    assert calls["n"] == 2


def test_historical_stops_when_cancelled(monkeypatch):
    import threading
    cancel = threading.Event()
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        cancel.set()  # e.g. the user started a newer download after the first chunk
        return make_response(200, {"data": [], "meta": meta()})

    monkeypatch.setattr(wt_api.requests, "get", fake_get)
    with pytest.raises(wt_api.Cancelled):
        wt_api.historical(token(), "CAISO_NORTH", "co2_moer", T0, T0 + timedelta(days=70), cancel=cancel)
    assert len(calls) == 1


def test_historical_survives_one_timeout_mid_pull(monkeypatch, no_sleep):
    body = {"data": [{"point_time": "2026-01-01T00:00:00+00:00", "value": 1.0}], "meta": meta()}
    _sequence_get(monkeypatch, [make_response(200, body), requests.ReadTimeout("slow"), make_response(200, body)])
    res = wt_api.historical(token(), "CAISO_NORTH", "co2_moer", T0, T0 + timedelta(days=40))
    assert len(res.points) == 1
