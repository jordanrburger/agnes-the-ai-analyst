import os

import pytest


def restore_env_after_test(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    for name in names:
        current = os.environ.get(name)
        monkeypatch.setenv(name, current if current is not None else "")
        if current is None:
            monkeypatch.delenv(name)
