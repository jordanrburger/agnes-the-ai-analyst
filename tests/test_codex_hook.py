"""Behavior tests for scripts/codex_hook.py, the Codex hook dispatcher.

Codex reads project hooks from the main checkout's .codex/hooks.json even in a
linked worktree, so that file only dispatches here. These tests pin the
dispatcher: which files an apply_patch touched, how quality-script exit codes
map to Codex feedback, that path rules are injected once per session, and that
no malformed input can block a session.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "codex_hook.py"

_spec = importlib.util.spec_from_file_location("codex_hook", SCRIPT)
assert _spec and _spec.loader
codex_hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(codex_hook)


def _root(tmp_path: pathlib.Path) -> str:
    return os.path.realpath(tmp_path)


# ── paths_from_patch ─────────────────────────────────────────────────────────


def test_collects_add_update_move_and_skips_delete(tmp_path):
    root = _root(tmp_path)
    patch = "\n".join(  # noqa: FLY002
        [
            "*** Begin Patch",
            "*** Add File: new.py",
            "+x = 1",
            "*** Update File: old.py",
            "*** Move to: moved/renamed.py",
            "@@",
            "*** Delete File: gone.py",
            "*** End Patch",
        ]
    )
    assert codex_hook.paths_from_patch(patch, root, root) == [
        os.path.join(root, "new.py"),
        os.path.join(root, "old.py"),
        os.path.join(root, "moved", "renamed.py"),
    ]


def test_relative_paths_resolve_against_cwd_and_absolute_paths_are_kept(tmp_path):
    root = _root(tmp_path)
    sub = os.path.join(root, "sub")
    patch = f"*** Update File: a.py\n*** Add File: {os.path.join(root, 'b.py')}"
    assert codex_hook.paths_from_patch(patch, sub, root) == [
        os.path.join(sub, "a.py"),
        os.path.join(root, "b.py"),
    ]


def test_paths_outside_the_repository_are_dropped(tmp_path):
    root = os.path.join(_root(tmp_path), "repo")
    os.makedirs(root)
    outside = os.path.join(_root(tmp_path), "outside.py")
    pathlib.Path(outside).write_text("x = 1\n")
    os.symlink(outside, os.path.join(root, "link.py"))
    patch = "\n".join(  # noqa: FLY002
        [
            "*** Add File: ../outside.py",
            "*** Update File: /etc/hosts",
            "*** Update File: link.py",
            "*** Update File: inside.py",
        ]
    )
    assert codex_hook.paths_from_patch(patch, root, root) == [os.path.join(root, "inside.py")]


def test_paths_with_spaces_are_kept_and_duplicates_collapse(tmp_path):
    root = _root(tmp_path)
    patch = "*** Add File: dir with space/a b.py\n*** Update File: dir with space/a b.py"
    assert codex_hook.paths_from_patch(patch, root, root) == [os.path.join(root, "dir with space", "a b.py")]


# ── post_tool_use ────────────────────────────────────────────────────────────

PATCH = "*** Begin Patch\n*** Update File: a.py\n@@\n-x\n+x\n*** Add File: b.py\n+y = 2\n*** End Patch"


def _quality_root(tmp_path: pathlib.Path, executable: bool = True) -> str:
    script = tmp_path / "scripts" / "post-edit-quality.sh"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\nexit 0\n")
    if executable:
        script.chmod(0o755)
    (tmp_path / "a.py").write_text("x = 1\n")
    (tmp_path / "b.py").write_text("y = 2\n")
    return _root(tmp_path)


def _stub(codes: dict[str, int]):
    calls: list[str] = []

    def runner(script: str, path: str) -> subprocess.CompletedProcess:
        calls.append(path)
        code = codes.get(os.path.basename(path), 0)
        return subprocess.CompletedProcess(
            [script], code, stdout="", stderr=f"err {os.path.basename(path)}" if code else ""
        )

    return runner, calls


@pytest.mark.parametrize(
    ("codes", "expected"),
    [
        ({}, (0, "")),
        ({"a.py": 2}, (2, "err a.py")),
        ({"a.py": 1}, (1, "err a.py")),
        ({"a.py": 1, "b.py": 2}, (2, "err a.py\n\nerr b.py")),
    ],
)
def test_post_tool_use_maps_exit_codes(tmp_path, codes, expected):
    root = _quality_root(tmp_path)
    runner, calls = _stub(codes)
    result = codex_hook.post_tool_use({"cwd": root, "tool_input": {"command": PATCH}}, root, runner)
    assert result == expected
    assert calls == [os.path.join(root, "a.py"), os.path.join(root, "b.py")]


def _fixed(code: int, stderr: str = "", stdout: str = ""):
    def runner(script: str, path: str) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess([script], code, stdout=stdout, stderr=stderr)

    return runner


def test_post_tool_use_returns_advisory_output_of_passing_files(tmp_path):
    root = _quality_root(tmp_path)
    payload = {"cwd": root, "tool_input": {"command": "*** Update File: a.py"}}
    result = codex_hook.post_tool_use(payload, root, _fixed(0, stderr="a.py:1: error: advisory from mypy\n"))
    assert result == (0, "a.py:1: error: advisory from mypy")


def test_post_tool_use_feedback_carries_stderr_then_stdout(tmp_path):
    root = _quality_root(tmp_path)
    payload = {"cwd": root, "tool_input": {"command": "*** Update File: a.py"}}
    runner = _fixed(2, stderr="post-edit: ruff found unresolved issues\n", stdout="a.py:1:9: F821 Undefined name\n")
    assert codex_hook.post_tool_use(payload, root, runner) == (
        2,
        "post-edit: ruff found unresolved issues\na.py:1:9: F821 Undefined name",
    )


def test_post_tool_use_caps_feedback_length(tmp_path):
    root = _quality_root(tmp_path)
    payload = {"cwd": root, "tool_input": {"command": "*** Update File: a.py"}}
    code, message = codex_hook.post_tool_use(payload, root, _fixed(2, stdout="x" * 50_000))
    assert code == 2
    assert len(message) < 10_000
    assert message.endswith("[output truncated]")


def test_blocking_feedback_survives_long_advisories_from_earlier_files(tmp_path):
    root = _quality_root(tmp_path)
    names = [f"f{i}.py" for i in range(8)] + ["z_last.py"]
    for name in names:
        (tmp_path / name).write_text("x = 1\n")
    patch = "\n".join(f"*** Update File: {name}" for name in names)

    def runner(script: str, path: str) -> subprocess.CompletedProcess:
        if path.endswith("z_last.py"):
            return subprocess.CompletedProcess([script], 2, stdout="", stderr="post-edit: eslint failed in z_last.py")
        return subprocess.CompletedProcess([script], 0, stdout="", stderr="advisory " + "m" * 1100)

    code, message = codex_hook.post_tool_use({"cwd": root, "tool_input": {"command": patch}}, root, runner)
    assert code == 2
    assert message.startswith("post-edit: eslint failed in z_last.py")
    assert "advisory" in message
    assert len(message) <= codex_hook.MAX_FEEDBACK_CHARS + 200


def test_every_failing_file_keeps_a_share_of_the_feedback(tmp_path):
    root = _quality_root(tmp_path)
    names = [f"f{i}.py" for i in range(6)]
    for name in names:
        (tmp_path / name).write_text("x = 1\n")
    patch = "\n".join(f"*** Update File: {name}" for name in names)

    def runner(script: str, path: str) -> subprocess.CompletedProcess:
        name = os.path.basename(path)
        return subprocess.CompletedProcess([script], 2, stdout="d" * 20_000, stderr=f"post-edit: ruff failed in {name}")

    code, message = codex_hook.post_tool_use({"cwd": root, "tool_input": {"command": patch}}, root, runner)
    assert code == 2
    for name in names:
        assert f"post-edit: ruff failed in {name}" in message


def test_post_tool_use_skips_missing_quality_script(tmp_path):
    root = _quality_root(tmp_path, executable=False)
    runner, calls = _stub({"a.py": 2})
    assert codex_hook.post_tool_use({"cwd": root, "tool_input": {"command": PATCH}}, root, runner) == (0, "")
    assert calls == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"tool_input": "not a dict"},
        {"tool_input": {"command": ["*** Add File: a.py"]}},
        {"tool_input": {}},
    ],
)
def test_post_tool_use_ignores_malformed_payload(tmp_path, payload):
    root = _quality_root(tmp_path)
    runner, calls = _stub({"a.py": 2})
    assert codex_hook.post_tool_use(payload, root, runner) == (0, "")
    assert calls == []


def test_post_tool_use_skips_files_that_no_longer_exist(tmp_path):
    root = _quality_root(tmp_path)
    runner, calls = _stub({})
    os.rename(os.path.join(root, "a.py"), os.path.join(root, "moved.py"))
    patch = "*** Update File: a.py\n*** Move to: moved.py"
    codex_hook.post_tool_use({"cwd": root, "tool_input": {"command": patch}}, root, runner)
    assert calls == [os.path.join(root, "moved.py")]


# ── rules and pre_tool_use ───────────────────────────────────────────────────

RULE = '---\npaths: ["web/src/**"]\n---\n\n# Frontend patterns\n\nUse the typed client.\n'


def test_parse_rule_reads_json_paths_and_body():
    assert codex_hook.parse_rule(RULE) == (["web/src/**"], "# Frontend patterns\n\nUse the typed client.")


@pytest.mark.parametrize(
    "text",
    [
        "no frontmatter\n",
        "---\npaths:\n  - web/src/**\n---\nbody\n",
        "---\npaths: [web/src/**]\n---\nbody\n",
        "---\ndescription: x\n---\nbody\n",
    ],
)
def test_parse_rule_rejects_other_formats(text):
    assert codex_hook.parse_rule(text)[0] == []


def _rules_root(tmp_path: pathlib.Path) -> str:
    rules = tmp_path / ".claude" / "rules"
    rules.mkdir(parents=True)
    (rules / "frontend-patterns.md").write_text(RULE)
    return _root(tmp_path)


def test_load_rules_skips_unreadable_or_non_utf8_rule_files(tmp_path):
    root = _rules_root(tmp_path)
    rules = pathlib.Path(root, ".claude", "rules")
    (rules / "bad.md").write_bytes(b'---\npaths: ["web/src/**"]\n---\n\xff\xfe')
    loaded = codex_hook.load_rules(root)
    assert [stem for stem, _, _ in loaded] == ["frontend-patterns"]


def test_pre_tool_use_injects_matching_rule_once_per_session(tmp_path):
    root = _rules_root(tmp_path)
    state = tmp_path / "state"
    payload = {"session_id": "s1", "cwd": root, "tool_input": {"command": "*** Update File: web/src/main.tsx"}}
    first = codex_hook.pre_tool_use(payload, root, state)
    assert first is not None
    out = json.loads(first)["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse"
    assert ".claude/rules/frontend-patterns.md" in out["additionalContext"]
    assert "Use the typed client." in out["additionalContext"]
    assert codex_hook.pre_tool_use(payload, root, state) is None
    assert codex_hook.pre_tool_use({**payload, "session_id": "s2"}, root, state) is not None


def test_pre_tool_use_without_session_id_injects_every_time(tmp_path):
    root = _rules_root(tmp_path)
    state = tmp_path / "state"
    payload = {"cwd": root, "tool_input": {"command": "*** Update File: web/src/main.tsx"}}
    assert codex_hook.pre_tool_use(payload, root, state) is not None
    assert codex_hook.pre_tool_use(payload, root, state) is not None
    assert not state.exists()


def test_pre_tool_use_ignores_non_matching_and_malformed_payloads(tmp_path):
    root = _rules_root(tmp_path)
    state = tmp_path / "state"
    assert (
        codex_hook.pre_tool_use(
            {"session_id": "s", "cwd": root, "tool_input": {"command": "*** Update File: src/db.py"}}, root, state
        )
        is None
    )
    assert codex_hook.pre_tool_use({"session_id": "s", "tool_input": "x"}, root, state) is None


def test_session_ids_cannot_escape_the_state_directory(tmp_path):
    root = _rules_root(tmp_path)
    state = tmp_path / "state"
    payload = {"session_id": "../../evil", "cwd": root, "tool_input": {"command": "*** Update File: web/src/a.tsx"}}
    assert codex_hook.pre_tool_use(payload, root, state) is not None
    assert all(p.parent == state for p in state.iterdir())


# ── main (subprocess, real git) ──────────────────────────────────────────────


def _git_repo_with_failing_quality(tmp_path: pathlib.Path) -> str:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    script = tmp_path / "scripts" / "post-edit-quality.sh"
    script.parent.mkdir()
    script.write_text('#!/bin/sh\ncat >/dev/null\necho "BOOM ruff failed" >&2\nexit 2\n')
    script.chmod(0o755)
    (tmp_path / "a.py").write_text("value = undefined_name\n")
    return _root(tmp_path)


def _run(argv: list[str], stdin: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *argv], input=stdin, text=True, capture_output=True, check=False
    )


def test_main_post_tool_use_surfaces_quality_failure(tmp_path):
    root = _git_repo_with_failing_quality(tmp_path)
    payload = {
        "cwd": root,
        "tool_name": "apply_patch",
        "tool_input": {"command": "*** Add File: a.py\n+value = undefined_name"},
    }
    result = _run(["post-tool-use"], json.dumps(payload))
    assert result.returncode == 2
    assert "BOOM ruff failed" in result.stderr


def test_main_post_tool_use_delivers_advisory_output_without_blocking(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    script = tmp_path / "scripts" / "post-edit-quality.sh"
    script.parent.mkdir()
    script.write_text('#!/bin/sh\ncat >/dev/null\necho "post-edit: web/node_modules missing" >&2\nexit 0\n')
    script.chmod(0o755)
    (tmp_path / "a.py").write_text("x = 1\n")
    root = _root(tmp_path)
    payload = {"cwd": root, "tool_input": {"command": "*** Update File: a.py"}}
    result = _run(["post-tool-use"], json.dumps(payload))
    assert result.returncode == 0
    assert result.stderr == ""
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out == {"hookEventName": "PostToolUse", "additionalContext": "post-edit: web/node_modules missing"}


@pytest.mark.parametrize("stdin", ["", "not json", "[]", '{"cwd": 5}'])
def test_main_malformed_stdin_exits_zero(stdin):
    for event in ("post-tool-use", "pre-tool-use"):
        result = _run([event], stdin)
        assert result.returncode == 0, result.stderr
        assert result.stdout == ""


def test_main_outside_a_git_repository_exits_zero(tmp_path):
    payload = {"cwd": str(tmp_path), "tool_input": {"command": "*** Add File: a.py"}}
    assert _run(["post-tool-use"], json.dumps(payload)).returncode == 0


def test_main_rejects_unknown_subcommand():
    result = _run(["bogus"], "{}")
    assert result.returncode == 1
    assert "usage" in result.stderr


# ── portability ──────────────────────────────────────────────────────────────


def test_source_parses_as_python_39():
    ast.parse(SCRIPT.read_text(encoding="utf-8"), feature_version=(3, 9))


@pytest.mark.skipif(
    not os.access("/usr/bin/python3", os.X_OK)
    or subprocess.run(
        ["/usr/bin/python3", "-c", "import sys; sys.exit(sys.version_info >= (3, 10))"], check=False
    ).returncode
    != 0,
    reason="needs a pre-3.10 /usr/bin/python3 (macOS ships 3.9)",
)
def test_runs_under_old_system_python(tmp_path):
    payload = {"cwd": str(tmp_path), "tool_input": {"command": "*** Add File: a.py"}}
    result = subprocess.run(
        ["/usr/bin/python3", str(SCRIPT), "pre-tool-use"],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
