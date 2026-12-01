from identity_pages import password_problems


def test_short_password_lists_all_problems():
    problems = password_problems("abc")
    joined = " ".join(problems)
    assert "8 characters" in joined
    assert "a number" in problems
    assert "a special character" in problems
    assert "a letter" not in problems


def test_good_password():
    assert password_problems("abcdefg1!") == []


def test_needs_letter():
    assert "a letter" in password_problems("12345678!")


def test_needs_special():
    assert password_problems("abcdefgh1") == ["a special character"]


from identity_pages import USERNAME_MAX, username_problems  # noqa: E402


def test_username_allowed_characters():
    assert username_problems("geoff.h_test-1@wt") == []


def test_username_too_long():
    assert username_problems("a" * (USERNAME_MAX + 1))[0].startswith("Username is 24 characters")
    assert username_problems("a" * USERNAME_MAX) == []


def test_username_names_the_bad_characters():
    msg = " ".join(username_problems("geoff h!"))
    assert "space" in msg and "!" in msg and "@ _ - ." in msg


def test_username_empty():
    assert username_problems("") == ["Choose a username."]


import wt_api  # noqa: E402
from identity_pages import REGISTER_CONFLICT_HELP, register_failure_message  # noqa: E402


def test_register_generic_400_gets_actionable_help():
    # What /register sends for a taken username.
    exc = wt_api.BadRequest(400, "Failed to create user")
    assert register_failure_message(exc) == REGISTER_CONFLICT_HELP


def test_register_other_errors_pass_through():
    exc = wt_api.BadRequest(400, "Password too weak")
    assert register_failure_message(exc) == "We couldn't create the account: Password too weak"
    exc = wt_api.WattTimeError(500, "Failed to create user")
    assert register_failure_message(exc) == "We couldn't create the account: Failed to create user"
