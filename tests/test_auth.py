import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import auth
import wt_api


def _token():
    return wt_api.Token("t", datetime.now(timezone.utc) + timedelta(minutes=20))


def _state(user):
    cancel = threading.Event()
    return {
        auth._USER: user,
        "access_df": f"{user}'s regions",
        "result": f"{user}'s download",
        "job": {"cancel": cancel},
        "dates_co2_moer_CAISO_NORTH": "a date range",
    }, cancel


def test_different_user_starts_clean_and_old_download_stops(monkeypatch):
    state, cancel = _state("alice")
    monkeypatch.setattr(auth, "st", SimpleNamespace(session_state=state))
    auth._set("bob", _token())
    assert cancel.is_set()
    assert set(state) == {auth._USER, auth._TOKEN}
    assert state[auth._USER] == "bob"


def test_same_user_signing_back_in_keeps_their_place(monkeypatch):
    state, cancel = _state("alice")
    monkeypatch.setattr(auth, "st", SimpleNamespace(session_state=state))
    auth._set("alice", _token())
    assert not cancel.is_set()
    assert state["result"] == "alice's download"


def test_sign_out_clears_everything(monkeypatch):
    state, cancel = _state("alice")
    monkeypatch.setattr(auth, "st", SimpleNamespace(session_state=state))
    auth.sign_out()
    assert state == {}
    assert cancel.is_set()


def test_usage_session_survives_sign_in_but_its_logged_steps_reset(monkeypatch):
    state, _ = _state(None)
    state.update({"_usage_sid": "visit1", "_usage_t0": 1.0, "_usage_last": 2.0, "_usage_seen": {"landing"}})
    monkeypatch.setattr(auth, "st", SimpleNamespace(session_state=state))
    auth._set("bob", _token())
    assert (state["_usage_sid"], state["_usage_t0"], state["_usage_last"]) == ("visit1", 1.0, 2.0)
    assert "_usage_seen" not in state
