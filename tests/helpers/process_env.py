import os

import pytest


def restore_env_after_test(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Have ``monkeypatch`` put each variable back as it is now when the test
    ends, including removing one that is absent now.

    ``monkeypatch.delenv(name, raising=False)`` on an absent variable records
    nothing to undo, so a value production code later writes into
    ``os.environ`` (the vault overlay projection, a CLI export) outlives the
    test.
    """
    for name in names:
        current = os.environ.get(name)
        monkeypatch.setenv(name, current if current is not None else "")
        if current is None:
            monkeypatch.delenv(name)
