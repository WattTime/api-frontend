"""Permissions-upgrade request.

Primary path: POST the username to a Google Apps Script web app
(scripts/upgrade_request.gs), which emails the request.
Fallback: a prefilled email to the address in the UPGRADE_REQUEST_EMAIL secret,
sent from the user's own mail program. The address is configuration, not code,
so it isn't published with the repo. Neither path carries a password or token --
only the username.
"""
from __future__ import annotations

from urllib.parse import quote

import requests

TIMEOUT_S = 30


class RequestNotSent(Exception):
    """The Apps Script endpoint did not confirm that the email went out."""


def send_request(url: str, key: str, username: str) -> None:
    """Ask the Apps Script web app to email the request. Raises RequestNotSent on any failure."""
    # Messages name the failure but never include `url`: it is a secret, and the
    # text is shown to the visitor (requests' own messages contain the URL).
    try:
        resp = requests.post(url, json={"key": key, "username": username}, timeout=TIMEOUT_S)
    except requests.RequestException as exc:
        raise RequestNotSent(f"no response from the request service ({type(exc).__name__})") from exc
    if not resp.ok:
        raise RequestNotSent(f"the request service returned HTTP {resp.status_code}")
    try:
        body = resp.json()
    except ValueError as exc:
        # e.g. a Google sign-in page because the deployment isn't open to "Anyone"
        raise RequestNotSent("the request service returned a page instead of a confirmation") from exc
    if body.get("ok") is not True:
        raise RequestNotSent(f"the request service declined it ({body.get('error', 'no reason given')})")


def mailto_link(to: str, username: str) -> str:
    subject = f"WattTime API permissions upgrade request: {username}"
    body = (
        "Please upgrade my WattTime API account to match my organization's license.\n\n"
        f"Username: {username}\n"
    )
    return f"mailto:{to}?subject={quote(subject)}&body={quote(body)}"
