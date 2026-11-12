import pytest

from tests._wait import wait_until


def test_wait_until_returns_the_first_truthy_value():
    answers = iter([None, 0, "", "ready"])
    assert wait_until(lambda: next(answers), timeout=1, interval=0) == "ready"


def test_wait_until_fails_naming_the_deadline():
    with pytest.raises(AssertionError, match=r"within 0\.05 s"):
        wait_until(lambda: False, timeout=0.05, interval=0.01)
