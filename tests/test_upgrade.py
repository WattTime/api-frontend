from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import requests

import upgrade


def test_mailto_goes_to_request_address_with_username():
    link = upgrade.mailto_link("requests+access@example.org", "alice_acme")
    parts = urlsplit(link)
    assert parts.scheme == "mailto"
    assert parts.path == "requests+access@example.org"
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert "alice_acme" in query["subject"]
    assert "Username: alice_acme" in query["body"]


def test_mailto_is_url_encoded():
    link = upgrade.mailto_link("requests@example.org", "alice smith")
    assert " " not in link
    assert "\n" not in link
    assert "alice smith" in unquote(link)


class _Resp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code = status
        self.ok = status < 400
        self._body = body
        self._text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")

    def json(self):
        if self._text is not None:
            raise ValueError("not json")
        return self._body


def _patch_post(monkeypatch, outcome):
    calls = []

    def fake_post(url, json, timeout):
        calls.append((url, json))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(upgrade.requests, "post", fake_post)
    return calls


def test_send_request_posts_only_key_and_username(monkeypatch):
    calls = _patch_post(monkeypatch, _Resp(body={"ok": True}))
    upgrade.send_request("https://script.example/exec", "k123", "alice")
    assert calls == [("https://script.example/exec", {"key": "k123", "username": "alice"})]


@pytest.mark.parametrize(
    "outcome",
    [
        _Resp(body={"ok": False, "error": "unauthorized"}),
        _Resp(body={}),
        _Resp(text="<html>Sign in</html>"),
        _Resp(status=500, body={"ok": True}),
        requests.ConnectionError("down"),
        requests.Timeout("slow"),
    ],
    ids=["declined", "no-ok-field", "html-page", "http-500", "connection", "timeout"],
)
def test_send_request_failures_raise(monkeypatch, outcome):
    _patch_post(monkeypatch, outcome)
    with pytest.raises(upgrade.RequestNotSent):
        upgrade.send_request("https://script.example/exec", "k", "alice")


SECRET_URL = "https://script.google.com/macros/s/SECRET-DEPLOYMENT-ID/exec"


@pytest.mark.parametrize(
    "outcome",
    [_Resp(status=404, body={}), requests.ConnectionError(f"Max retries exceeded with url: {SECRET_URL}")],
    ids=["http-404", "connection"],
)
def test_send_request_error_never_shows_the_secret_url(monkeypatch, outcome):
    _patch_post(monkeypatch, outcome)
    with pytest.raises(upgrade.RequestNotSent) as exc:
        upgrade.send_request(SECRET_URL, "k", "alice")
    assert "SECRET-DEPLOYMENT-ID" not in str(exc.value)
