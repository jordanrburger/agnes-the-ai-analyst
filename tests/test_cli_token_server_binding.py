"""A saved sign-in is bound to the server it was saved for.

``token.json`` beats ``AGNES_TOKEN`` on an analyst laptop, but the server comes
from ``AGNES_SERVER`` first. Pointing ``AGNES_SERVER`` at a second instance
therefore sent the FIRST instance's credential to the second instance's host —
a cross-instance credential leak, not merely a 401. ``config.yaml``'s
``server`` records which server ``token.json`` belongs to, so ``get_token()``
now refuses the saved token when ``AGNES_SERVER`` names a different one.
"""

from __future__ import annotations

import json

import pytest


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_SESSION_ID", raising=False)
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    (tmp_path / "token.json").write_text(json.dumps({"access_token": "saved-token", "email": "u@x"}))
    (tmp_path / "config.yaml").write_text("server: https://one.example.com\n")
    import cli.config

    monkeypatch.setattr(cli.config, "_warned_server_mismatch", False)
    return tmp_path


def test_saved_token_used_when_no_server_override(cfg):
    from cli.config import get_token

    assert get_token() == "saved-token"


@pytest.mark.parametrize(
    "env_server",
    [
        "https://one.example.com",
        "https://one.example.com/",
        "HTTPS://One.Example.com",
        "https://one.example.com:443",
    ],
)
def test_saved_token_used_when_override_names_same_server(cfg, monkeypatch, env_server):
    monkeypatch.setenv("AGNES_SERVER", env_server)
    from cli.config import get_token

    assert get_token() == "saved-token"


def test_saved_token_withheld_from_another_server(cfg, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", "https://two.example.com")
    from cli.config import get_token

    assert get_token() is None
    err = capsys.readouterr().err
    assert "https://one.example.com" in err
    assert "https://two.example.com" in err
    assert "agnes profile list" in err


def test_mismatch_warning_printed_once(cfg, monkeypatch, capsys):
    monkeypatch.setenv("AGNES_SERVER", "https://two.example.com")
    from cli.config import get_token

    get_token()
    get_token()
    assert capsys.readouterr().err.count("AGNES_SERVER") == 1


def test_env_token_used_for_another_server(cfg, monkeypatch, capsys):
    """Naming both AGNES_SERVER and AGNES_TOKEN is an explicit pair — use it, quietly."""
    monkeypatch.setenv("AGNES_SERVER", "https://two.example.com")
    monkeypatch.setenv("AGNES_TOKEN", "env-token")
    from cli.config import get_token

    assert get_token() == "env-token"
    assert capsys.readouterr().err == ""


def test_same_server_keeps_file_over_env(cfg, monkeypatch):
    """The laptop precedence is unchanged when the servers agree."""
    monkeypatch.setenv("AGNES_SERVER", "https://one.example.com")
    monkeypatch.setenv("AGNES_TOKEN", "env-token")
    from cli.config import get_token

    assert get_token() == "saved-token"


def test_no_saved_server_keeps_legacy_behavior(cfg, monkeypatch):
    """Without a recorded server there is nothing to compare against."""
    (cfg / "config.yaml").unlink()
    monkeypatch.setenv("AGNES_SERVER", "https://two.example.com")
    from cli.config import get_token

    assert get_token() == "saved-token"


def test_explicit_override_still_wins(cfg, monkeypatch):
    """`agnes init --token X --server Y` scopes its own pair; the check never sees it."""
    monkeypatch.setenv("AGNES_SERVER", "https://two.example.com")
    from cli.config import _with_token_override, get_token

    with _with_token_override("explicit-token"):
        assert get_token() == "explicit-token"


def test_chat_sandbox_relay_keeps_file_fallback(cfg, monkeypatch):
    """The sandbox runner points AGNES_SERVER at its loopback relay; an empty
    AGNES_TOKEN there still falls back to the file, as before."""
    monkeypatch.setenv("AGNES_SESSION_ID", "chat_abc123")
    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:41234/agnes-api")
    monkeypatch.setenv("AGNES_TOKEN", "")
    from cli.config import get_token

    assert get_token() == "saved-token"


# ---- The token records its own server (Devin Review on #2818) ----


def test_sign_in_via_env_server_stamps_token_and_moves_config(cfg, monkeypatch):
    """`agnes auth login` with only AGNES_SERVER set: the new token is usable there
    AND on the next command without the env var — config.yaml follows the sign-in."""
    monkeypatch.setenv("AGNES_SERVER", "https://two.example.com")
    from cli.config import get_token, load_config, save_token

    save_token("new-token", "u@two")
    assert json.loads((cfg / "token.json").read_text())["server"] == "https://two.example.com"
    assert get_token() == "new-token"
    monkeypatch.delenv("AGNES_SERVER")
    assert load_config()["server"] == "https://two.example.com"
    assert get_token() == "new-token"


def test_set_server_does_not_hand_legacy_token_to_new_server(cfg, capsys):
    """`agnes config set-server` over a pre-stamp token.json pins the old server first."""
    from cli.config import get_token, save_config

    save_config({"server": "https://two.example.com"})
    assert json.loads((cfg / "token.json").read_text())["server"] == "https://one.example.com"
    assert get_token() is None
    assert "https://one.example.com" in capsys.readouterr().err


def test_set_server_to_same_server_keeps_token(cfg):
    from cli.config import get_token, save_config

    save_config({"server": "https://one.example.com/"})
    assert get_token() == "saved-token"


def test_stamped_token_withheld_when_config_repointed(cfg, monkeypatch):
    (cfg / "token.json").write_text(
        json.dumps({"access_token": "saved-token", "email": "u@x", "server": "https://one.example.com"})
    )
    (cfg / "config.yaml").write_text("server: https://two.example.com\n")
    from cli.config import get_token

    assert get_token() is None


def test_saved_token_for_explicit_server(cfg):
    """`agnes init --server-url X` falls back to the saved token only when it is X's."""
    from cli.config import saved_token_for

    assert saved_token_for("https://one.example.com/") == "saved-token"
    assert saved_token_for("https://two.example.com") is None


def test_init_does_not_send_saved_token_to_another_server(cfg, monkeypatch, tmp_path):
    import contextlib

    import cli.commands.init as init_mod
    from cli.main import app
    from tests._cli import CliRunner

    sent: list[str | None] = []

    @contextlib.contextmanager
    def _record_env(server_url, token):
        sent.append(token)
        raise RuntimeError("network reached")
        yield

    monkeypatch.setattr(init_mod, "_override_server_env", _record_env)
    monkeypatch.setattr(init_mod, "probe_status", lambda server_url, token: sent.append(token))
    monkeypatch.setattr(init_mod, "save_token", lambda token, **kw: sent.append(token))
    workspace = tmp_path / "ws"
    workspace.mkdir()
    result = CliRunner().invoke(
        app,
        ["init", "--server-url", "https://two.example.com", "--workspace", str(workspace)],
    )
    assert sent == []
    assert result.exit_code == 1
    assert "agnes auth login" in result.output


def test_onboard_accepts_env_token_for_another_server(cfg, monkeypatch):
    """AGNES_SERVER + AGNES_TOKEN naming instance two, token.json for instance one:
    onboarding against two uses the env token instead of forcing a browser login."""
    monkeypatch.setenv("AGNES_SERVER", "https://two.example.com")
    monkeypatch.setenv("AGNES_TOKEN", "env-token")
    from cli.commands.onboard import _saved_credential_email_for

    assert _saved_credential_email_for("https://two.example.com") == "you"


def test_onboard_rejects_file_token_for_another_server(cfg):
    from cli.commands.onboard import _saved_credential_email_for

    assert _saved_credential_email_for("https://two.example.com") is None
    assert _saved_credential_email_for("https://one.example.com") == "u@x"
