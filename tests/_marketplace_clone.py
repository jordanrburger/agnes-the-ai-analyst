from __future__ import annotations

from pathlib import Path


def use_clone(monkeypatch, clone: Path) -> Path:
    assert clone.name == "marketplace", clone
    monkeypatch.setattr("cli.profile.agnes_home", lambda: clone.parent)
    return clone
