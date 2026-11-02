from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mp = _load("rc_mint_admin_pat_under_test", "scripts/rc/mint_admin_pat.py")


def _fake(calls, *, login=None, created=None):
    def post(url, body, headers, timeout_s):
        calls.append((url, body, headers))
        if url.endswith(mp.LOGIN_PATH):
            return login if login is not None else {"access_token": "session-jwt"}
        return created if created is not None else {"token": "pat-jwt"}

    return post


def _state(tmp_path):
    state = tmp_path / "stack.env"
    state.write_text("AGNES_RC_ADMIN_EMAIL=admin@stack.test\nAGNES_RC_ADMIN_PASSWORD=state-password\n")
    return state


def test_the_pat_is_minted_with_the_login_session_and_written_privately(tmp_path, capsys):
    calls: list = []
    out = tmp_path / "rc.env"
    out.write_text("stale " * 50)
    out.chmod(0o644)
    argv = ["--out", str(out), "--url", "http://stack:8000/", "--state", str(_state(tmp_path))]
    assert mp.main(argv, post=_fake(calls)) == mp.EXIT_OK
    assert out.read_text() == "AGNES_RC_URL=http://stack:8000\nAGNES_RC_TOKEN=pat-jwt\n"
    assert out.stat().st_mode & 0o777 == 0o600
    assert calls[1][2] == {"Authorization": "Bearer session-jwt"}
    assert calls[0][1] == {"email": "admin@stack.test", "password": "state-password"}
    captured = capsys.readouterr()
    assert "pat-jwt" not in captured.out + captured.err
    assert "session-jwt" not in captured.out + captured.err


@pytest.mark.parametrize("kwargs", [{"login": {}}, {"created": {"token": ""}}])
def test_a_missing_token_fails_without_writing_the_file(tmp_path, kwargs):
    out = tmp_path / "rc.env"
    argv = ["--out", str(out), "--state", str(_state(tmp_path))]
    assert mp.main(argv, post=_fake([], **kwargs)) == mp.EXIT_FAILED
    assert not out.exists()
