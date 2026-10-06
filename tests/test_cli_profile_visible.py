from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from cli import profile
from tests._cli import CliRunner

ACME = "https://agnes.acme.example.com"


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    (cfg / "profiles" / "acme").mkdir(parents=True)
    (cfg / "config.yaml").write_text("server: https://agnes.example.com\n", encoding="utf-8")
    (cfg / "profiles" / "acme" / "config.yaml").write_text(f"server: {ACME}\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    profile.set_explicit_profile(None)
    monkeypatch.chdir(tmp_path)
    yield {"cfg": cfg, "tmp": tmp_path}
    profile.set_explicit_profile(None)


def test_scope_line_default_and_named(iso):
    from cli.lib.query_scope import no_local_data_note, table_miss_note
    from cli.query_hints import row_scope_note, scope_line

    assert scope_line("x") == "[scope] x"
    with profile.activated("acme"):
        assert scope_line("x") == "[scope] acme (agnes.acme.example.com): x"
        assert no_local_data_note() == "[scope] acme (agnes.acme.example.com): no local data yet — running server-side"
        assert table_miss_note("t").startswith("[scope] acme (agnes.acme.example.com): 't' not found locally")
        assert row_scope_note({"note": "n"}) == "[scope] acme (agnes.acme.example.com): n"


def test_scope_line_named_without_server(iso):
    from cli.query_hints import scope_line

    (iso["cfg"] / "profiles" / "acme" / "config.yaml").write_text("{}\n", encoding="utf-8")
    with profile.activated("acme"):
        assert scope_line("x") == "[scope] acme: x"


def test_no_scope_literal_outside_the_helper():
    root = Path(__file__).resolve().parents[1] / "cli"
    offenders = []
    for path in root.rglob("*.py"):
        if path.name == "query_hints.py" and path.parent == root:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if re.search(r"""["']\[scope\]""", code):
                offenders.append(f"{path.relative_to(root)}:{number}")
    assert offenders == []


def _me():
    return {"email": "a@example.com", "name": "A", "instance": {"web_url": ACME}}


def test_whoami_shows_profile_only_for_named(iso, monkeypatch):
    from cli.main import app

    monkeypatch.setattr("cli.commands.auth._fetch_me", lambda: _me())
    monkeypatch.setattr("cli.commands.auth.get_token", lambda: "tok")
    monkeypatch.setattr("sys.argv", ["agnes", "whoami"])
    result = CliRunner().invoke(app, ["whoami"])
    assert result.exit_code == 0, result.output
    assert "Profile:" not in result.stdout
    result = CliRunner().invoke(app, ["--profile", "acme", "whoami"])
    assert "Profile: acme" in result.stdout
    lines = result.stdout.splitlines()
    assert lines.index("Profile: acme") == next(i for i, x in enumerate(lines) if x.startswith("Instance:")) + 1
    result = CliRunner().invoke(app, ["--profile", "acme", "whoami", "--json"])
    assert json.loads(result.stdout)["profile"] == "acme"
    profile.set_explicit_profile(None)
    result = CliRunner().invoke(app, ["whoami", "--json"])
    assert json.loads(result.stdout)["profile"] == "default"


def test_statusline_prefixes_named_profile(iso, monkeypatch):
    from cli.commands import statusline

    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("{}"))
    with profile.activated("acme"):
        result = CliRunner().invoke(statusline.statusline_app, [], input="{}")
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("[acme]")
    result = CliRunner().invoke(statusline.statusline_app, [], input="{}")
    assert "[acme]" not in result.stdout
