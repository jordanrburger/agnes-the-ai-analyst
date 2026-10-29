from __future__ import annotations

import importlib.util
import io
import json
import pathlib

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "dev" / "feature_switch_prompt_hook.py"
_spec = importlib.util.spec_from_file_location("feature_switch_prompt_hook", SCRIPT)
assert _spec and _spec.loader
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)


def _run(monkeypatch, capsys, stdin: str) -> tuple[int, str]:
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = hook.main()
    return code, capsys.readouterr().out


@pytest.mark.parametrize(
    "prompt",
    [
        "work on #4412",
        "see https://github.com/acme/repo/issues/77",
        "Implement this FEATURE please",
        "udelej ten tiket",
        "open ticket about exports",
    ],
)
def test_issue_mention_adds_context(monkeypatch, capsys, prompt):
    code, out = _run(monkeypatch, capsys, json.dumps({"prompt": prompt}))
    assert code == 0
    output = json.loads(out)["hookSpecificOutput"]
    assert output["hookEventName"] == "UserPromptSubmit"
    assert "rollout switch" in output["additionalContext"]


def test_unrelated_prompt_is_silent(monkeypatch, capsys):
    code, out = _run(monkeypatch, capsys, json.dumps({"prompt": "rename this variable"}))
    assert (code, out) == (0, "")


@pytest.mark.parametrize("stdin", ["", "not json", "[]", json.dumps({"prompt": 5})])
def test_bad_input_never_blocks(monkeypatch, capsys, stdin):
    code, out = _run(monkeypatch, capsys, stdin)
    assert (code, out) == (0, "")
