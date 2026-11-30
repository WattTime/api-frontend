"""Thin WattTime API client built on raw ``requests``.

Every call takes the caller's token explicitly. The official ``watttime`` SDK is
deliberately not used here: its login reads credentials from process-wide
environment variables, so on a server shared by several visitors one person's
sign-in would silently rebind everyone else's client.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import requests

BASE_URL = os.environ.get("WATTTIME_API_URL", "https://api.watttime.org").rstrip("/")
TIMEOUT_S = 60

# /login tokens are valid for 30 minutes. Treat them as expired a little early so
# a request is never sent with a token that dies in flight.
TOKEN_LIFETIME = timedelta(minutes=30)
TOKEN_SAFETY_MARGIN = timedelta(minutes=2)

# /v3/historical accepts at most 32 days per query; stay under it.
HISTORICAL_CHUNK = timedelta(days=31)


# --------------------------------------------------------------------------- errors


class WattTimeError(Exception):
    """An HTTP error from the WattTime API, carrying the status and API error code."""

    def __init__(self, status: int, message: str, code: Optional[str] = None):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(f"HTTP {status}" + (f" {code}" if code else "") + f": {message}")


class BadCredentials(WattTimeError):
    """401: username/password wrong, or the token is missing or expired."""


class Forbidden(WattTimeError):
    """403: email not verified yet (at /login) or no access to this signal/region."""


class BadRequest(WattTimeError):
    """400 or 422: the request itself was invalid."""


class NotFound(WattTimeError):
    """404: e.g. no grid region covers the given coordinates."""


class RateLimited(WattTimeError):
    """429: too many requests."""


_STATUS_TO_ERROR = {
    400: BadRequest,
    401: BadCredentials,
    403: Forbidden,
    404: NotFound,
    422: BadRequest,
    429: RateLimited,
}


def _raise_for_status(resp: requests.Response) -> None:
    if resp.ok:
        return
    code = None
    message = resp.text.strip()
    if message.startswith("<") or len(message) > 300:
        message = f"{resp.status_code} {resp.reason}"
    if resp.headers.get("content-type", "").startswith("application/json"):
        body = resp.json()
        if isinstance(body, dict):
            # The API uses {"error": CODE, "message": text} for most errors and
            # {"error": text} for a few older ones (e.g. /register 400).
            if "message" in body:
                message = str(body["message"])
                code = str(body["error"]) if "error" in body else None
            elif "error" in body:
                message = str(body["error"])
    error_cls = _STATUS_TO_ERROR.get(resp.status_code, WattTimeError)
    raise error_cls(resp.status_code, message, code)


class ServiceUnavailable(WattTimeError):
    """The API did not answer (timeout / connection failure), after retries where retried."""


class Cancelled(Exception):
    """A download was stopped because a newer one replaced it or the user signed out."""


_NO_RESPONSE = "The WattTime API didn't respond. Please try again in a few minutes."


def _send(method: str, url: str, **kwargs) -> requests.Response:
    """One request with no retry (sign-in, registration and reset are not repeated
    automatically). Network failures become ServiceUnavailable."""
    try:
        return requests.request(method, url, timeout=TIMEOUT_S, **kwargs)
    except requests.RequestException as exc:
        raise ServiceUnavailable(0, f"{_NO_RESPONSE} ({type(exc).__name__})") from exc


def _json(resp: requests.Response):
    try:
        return resp.json()
    except ValueError as exc:
        raise WattTimeError(resp.status_code, "The WattTime API sent a response that couldn't be read.") from exc


# --------------------------------------------------------------------------- auth


@dataclass(frozen=True)
class Token:
    value: str = field(repr=False)
    expires_at: datetime  # UTC

    def is_valid(self, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now(timezone.utc)
        return now < self.expires_at

    def header(self) -> dict:
        return {"Authorization": f"Bearer {self.value}"}


def login(username: str, password: str) -> Token:
    """Exchange username/password for a token. Raises BadCredentials or Forbidden."""
    issued = datetime.now(timezone.utc)
    resp = _send("GET", f"{BASE_URL}/login", auth=(username, password))
    _raise_for_status(resp)
    return Token(_json(resp)["token"], issued + TOKEN_LIFETIME - TOKEN_SAFETY_MARGIN)


def register(username: str, password: str, email: str, org: str) -> dict:
    """Create an account. Access starts only after the email link is clicked."""
    resp = _send(
        "POST",
        f"{BASE_URL}/register",
        json={"username": username, "password": password, "email": email, "org": org},
    )
    _raise_for_status(resp)
    return _json(resp)


def request_password_reset(username: str) -> dict:
    """Ask the API to email password reset instructions (it does not reveal if the user exists)."""
    resp = _send("GET", f"{BASE_URL}/password", params={"username": username})
    _raise_for_status(resp)
    return _json(resp)


# --------------------------------------------------------------------------- data


# Waits before each retry of a data request. Covers timeouts, dropped connections,
# 429 and 5xx -- transient failures that a second attempt usually clears.
RETRY_DELAYS_S = (2, 5)
_RETRY_STATUSES = {429, 500, 502, 503, 504}


def _get(token: Token, path: str, params: dict) -> dict:
    last_resp = None
    last_exc = None
    for delay in (0, *RETRY_DELAYS_S):
        if delay:
            time.sleep(delay)
        try:
            resp = requests.get(f"{BASE_URL}{path}", headers=token.header(), params=params, timeout=TIMEOUT_S)
        except requests.RequestException as exc:  # timeouts, dropped connections, truncated bodies
            last_exc, last_resp = exc, None
            continue
        if resp.status_code in _RETRY_STATUSES:
            last_resp, last_exc = resp, None
            continue
        _raise_for_status(resp)
        return _json(resp)
    if last_resp is not None:
        _raise_for_status(last_resp)
    raise ServiceUnavailable(
        0,
        f"The WattTime API didn't respond after {1 + len(RETRY_DELAYS_S)} attempts "
        f"({type(last_exc).__name__}). Please try again in a few minutes.",
    )


def my_access(token: Token) -> dict:
    return _get(token, "/v3/my-access", {})


def region_from_loc(token: Token, latitude: float, longitude: float, signal_type: str) -> dict:
    """Returns {"region", "region_full_name", "signal_type"}. Raises NotFound if no region covers it."""
    return _get(
        token,
        "/v3/region-from-loc",
        {"latitude": latitude, "longitude": longitude, "signal_type": signal_type},
    )


def maps(token: Token, signal_type: str) -> dict:
    """Full-resolution region boundaries (GeoJSON FeatureCollection). ANALYST/PRO accounts only."""
    return _get(token, "/v3/maps", {"signal_type": signal_type})


@dataclass
class HistoricalResult:
    points: list  # [{"point_time": ISO str, "value": float}, ...] sorted, de-duplicated
    meta: dict  # meta of the first chunk; units and model checked consistent across chunks
    # API warnings from all chunks, de-duplicated: [{"type": ..., "message": ...}].
    # E.g. MISSING_DATA when records in the window aren't published (yet).
    warnings: list = field(default_factory=list)


def historical_chunks(start: datetime, end: datetime) -> list:
    """Split [start, end] into consecutive spans no longer than HISTORICAL_CHUNK.

    Both API bounds are inclusive, so adjacent chunks share their boundary
    instant; the caller de-duplicates on point_time.
    """
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("start and end must be timezone-aware")
    if end < start:
        raise ValueError("end is before start")
    chunks = []
    s = start
    while True:
        e = min(s + HISTORICAL_CHUNK, end)
        chunks.append((s, e))
        if e >= end:
            return chunks
        s = e


def historical(
    token: Token,
    region: str,
    signal_type: str,
    start: datetime,
    end: datetime,
    progress: Optional[Callable[[int, int], None]] = None,
    on_first_meta: Optional[Callable[[dict], None]] = None,
    cancel: Optional[threading.Event] = None,
) -> HistoricalResult:
    """Pull /v3/historical over any span by chunking. An empty result is not an error.

    on_first_meta receives the first chunk's meta (units, interval length, model)
    as soon as it arrives, before the remaining chunks are fetched. Setting `cancel`
    stops the pull before its next request (raises Cancelled).
    """
    chunks = historical_chunks(start, end)
    by_time: dict = {}
    metas = []
    for i, (s, e) in enumerate(chunks):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        body = _get(
            token,
            "/v3/historical",
            {
                "region": region,
                "signal_type": signal_type,
                "start": s.astimezone(timezone.utc).isoformat(),
                "end": e.astimezone(timezone.utc).isoformat(),
            },
        )
        metas.append(body["meta"])
        if i == 0 and on_first_meta is not None:
            on_first_meta(body["meta"])
        for point in body["data"]:
            by_time[point["point_time"]] = point
        if progress is not None:
            progress(i + 1, len(chunks))

    units = {m["units"] for m in metas}
    if len(units) > 1:
        raise WattTimeError(200, f"units changed between requests: {sorted(units)}")
    periods = {m["data_point_period_seconds"] for m in metas}
    if len(periods) > 1:
        raise WattTimeError(200, f"interval length changed between requests: {sorted(periods)} seconds")
    models = {m["model"]["date"] for m in metas if m.get("model")}
    if len(models) > 1:
        raise WattTimeError(200, f"model changed between requests: {sorted(models)}")

    warnings = []
    for m in metas:
        for w in m.get("warnings") or []:  # the key is absent when there are none
            if w not in warnings:
                warnings.append(w)

    points = [by_time[k] for k in sorted(by_time)]
    return HistoricalResult(points=points, meta=metas[0], warnings=warnings)
