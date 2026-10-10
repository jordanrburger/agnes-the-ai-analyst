from __future__ import annotations

import pytest

from src.source_access import modes

REAL_PASSTHROUGH_BACKEND_CHECK = modes.passthrough_backend_available


@pytest.fixture(autouse=True)
def passthrough_writes_allowed_on_the_test_backend(monkeypatch):
    monkeypatch.setattr(modes, "passthrough_backend_available", lambda: True)
