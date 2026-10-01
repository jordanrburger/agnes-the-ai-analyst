from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import jwt
import pytest

from tests.remote import test_cli
from tests.remote.test_cli import SIGN_IN_SCRIPT, AgnesCli

UNREACHABLE_SERVER = "http://127.0.0.1:9"


def _token() -> str:
    return jwt.encode(
        {"sub": "u-1", "email": "rcqa-cli@example.com", "typ": "pat"},
        "offline-test-signing-key-not-a-secret-0000",
        "HS256",
    )


def test_sign_in_keeps_the_token_off_the_command_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"args": args, **kwargs})
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(test_cli.subprocess, "run", fake_run)
    token = _token()
    AgnesCli(tmp_path, UNREACHABLE_SERVER).sign_in(token)
    assert len(calls) == 1
    assert not any(token in arg for arg in calls[0]["args"])
    assert calls[0]["input"] == token + "\n"


def test_the_sign_in_script_imports_the_token_from_stdin(tmp_path: Path) -> None:
    cli = AgnesCli(tmp_path, UNREACHABLE_SERVER)
    token = _token()
    result = cli._execute(["-c", SIGN_IN_SCRIPT, "--server", UNREACHABLE_SERVER, "--skip-verify"], stdin=token + "\n")
    assert result.code == 0, result.output
    stored = json.loads((cli.home / ".config" / "agnes" / "token.json").read_text())
    assert token in stored.values()
