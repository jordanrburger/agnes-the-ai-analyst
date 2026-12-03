from __future__ import annotations

import importlib.util
import io
import json
import pathlib

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "dev" / "auth_failure_hook.py"
_spec = importlib.util.spec_from_file_location("auth_failure_hook", SCRIPT)
assert _spec and _spec.loader
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

GCLOUD_REFRESH = (
    "ERROR: (gcloud.projects.list) There was a problem refreshing your current auth tokens: "
    "Reauthentication failed. cannot prompt during non-interactive execution.\n"
    "Please run:\n\n  $ gcloud auth login\n\nto obtain new credentials.\n\n"
    "If you have already logged in with a different account, run:\n\n"
    "  $ gcloud config set account ACCOUNT\n\nto select an already authenticated account to use."
)
ADC_MISSING = (
    "google.auth.exceptions.DefaultCredentialsError: Your default credentials were not found. "
    "To set up Application Default Credentials, see https://cloud.google.com/docs/authentication/external/set-up-adc"
)
GH_GRAPHQL = (
    "HTTP 401: Bad credentials (https://api.github.com/graphql)\nTry authenticating with:  gh auth login -h github.com"
)
GH_API = '{\n  "message": "Bad credentials",\n  "status": "401"\n}gh: Bad credentials (HTTP 401)'
AGNES = "Your credential is invalid. Run: agnes auth login"
AGNES_JSON = '{\n  "error": "credential_expired",\n  "message": "Your credential is invalid. Run: agnes auth login"\n}'


@pytest.fixture(autouse=True)
def _no_credential_overrides(monkeypatch):
    for _, _, _, names in hook.LOGINS:
        for name in names:
            monkeypatch.delenv(name, raising=False)


def _run(monkeypatch, capsys, payload) -> tuple[int, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(payload if isinstance(payload, str) else json.dumps(payload)))
    code = hook.main()
    return code, capsys.readouterr().out


@pytest.mark.parametrize(
    ("payload", "command"),
    [
        ({"hook_event_name": "PostToolUseFailure", "error": "Exit code 1\n" + GCLOUD_REFRESH}, "gcloud auth login"),
        (
            {"hook_event_name": "PostToolUse", "tool_response": {"stderr": ADC_MISSING}},
            "gcloud auth application-default login",
        ),
        ({"hook_event_name": "PostToolUse", "tool_response": {"stdout": GH_API, "stderr": ""}}, "gh auth login"),
        ({"tool_response": {"stdout": AGNES_JSON}}, "agnes auth login"),
        (
            {"tool_input": {"command": "agnes --profile staging catalog"}, "tool_response": "Exit code: 1\n" + AGNES},
            "agnes --profile staging auth login",
        ),
    ],
)
def test_auth_failure_tells_the_agent_to_ask_for_the_login(monkeypatch, capsys, payload, command):
    code, out = _run(monkeypatch, capsys, payload)
    output = json.loads(out)["hookSpecificOutput"]
    assert code == 0
    assert output["hookEventName"] == payload.get("hook_event_name", "PostToolUse")
    assert f"`{command}`" in output["additionalContext"]


@pytest.mark.parametrize(
    "payload",
    [
        {"hook_event_name": "PostToolUse", "tool_response": {"stdout": "hello", "stderr": ""}},
        {
            "tool_response": {
                "stdout": 'docs/x.md:12:  $ gcloud auth login\ncli/auth_errors.py:42:_S = " Run: agnes auth login"'
            }
        },
        "not json",
    ],
)
def test_other_output_is_silent(monkeypatch, capsys, payload):
    assert _run(monkeypatch, capsys, payload) == (0, "")


def test_token_override_is_named_instead_of_a_login(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "secret-value")
    payload = {"tool_input": {"command": "gh pr list"}, "error": "Exit code 1\n" + GH_GRAPHQL}
    context = json.loads(_run(monkeypatch, capsys, payload)[1])["hookSpecificOutput"]["additionalContext"]
    assert "`GITHUB_TOKEN` is set in the environment" in context
    assert "secret-value" not in context

    payload["tool_input"]["command"] = "GH_TOKEN=x gh pr list"
    context = json.loads(_run(monkeypatch, capsys, payload)[1])["hookSpecificOutput"]["additionalContext"]
    assert "`GH_TOKEN` is set in the command" in context
    assert "without the inline `GH_TOKEN=`" in context

    payload["tool_input"]["command"] = "GITHUB_TOKEN= gh pr list"
    context = json.loads(_run(monkeypatch, capsys, payload)[1])["hookSpecificOutput"]["additionalContext"]
    assert "`GITHUB_TOKEN= gh auth login`" in context
    assert "is set" not in context
