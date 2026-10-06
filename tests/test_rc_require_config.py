from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


rc = _load("rc_require_config_under_test", "scripts/rc/require_config.py")


def test_all_set_passes():
    env = {"TOKEN": "x" * 20, "URL": "https://rc.example.com", "NAME": "v"}
    assert rc.problems(env, secrets=["TOKEN"], variables=["NAME"], https_variables=["URL"]) == []


def test_every_missing_name_is_reported_at_once():
    found = rc.problems({"URL": "  "}, secrets=["TOKEN", "HOOK"], variables=["NAME"], https_variables=["URL"])
    assert found == [
        "the repository secret TOKEN is not set",
        "the repository secret HOOK is not set",
        "the repository variable NAME is not set",
        "the repository variable URL is not set",
    ]


def test_http_url_is_refused():
    found = rc.problems({"URL": "http://rc.example.com"}, secrets=[], variables=[], https_variables=["URL"])
    assert found == ["the repository variable URL must be an https:// URL"]


def test_cli_names_the_missing_secret_and_never_a_value(monkeypatch, capsys):
    monkeypatch.setenv("RC_QA_URL", "https://rc.example.com")
    monkeypatch.setenv("OTHER_SECRET", "super-secret-value-123")
    monkeypatch.delenv("RC_QA_ADMIN_PAT", raising=False)
    code = rc.main(
        [
            "--secret",
            "RC_QA_ADMIN_PAT",
            "--secret",
            "OTHER_SECRET",
            "--https-var",
            "RC_QA_URL",
            "--purpose",
            "the night run",
        ]
    )
    out = capsys.readouterr().out
    assert code == rc.EXIT_MISSING
    assert out == "::error::the repository secret RC_QA_ADMIN_PAT is not set; the night run needs it\n"
    assert "super-secret-value-123" not in out


def test_cli_passes_when_everything_is_set(monkeypatch, capsys):
    monkeypatch.setenv("RC_QA_ADMIN_PAT", "token-value")
    assert rc.main(["--secret", "RC_QA_ADMIN_PAT", "--purpose", "x"]) == rc.EXIT_OK
    assert capsys.readouterr().out == ""
