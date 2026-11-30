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
