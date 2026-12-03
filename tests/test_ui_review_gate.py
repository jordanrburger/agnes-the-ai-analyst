from __future__ import annotations

import importlib.util
import pathlib
import types

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "dev" / "ui_review_gate.py"

_spec = importlib.util.spec_from_file_location("ui_review_gate", SCRIPT)
assert _spec and _spec.loader
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

ROUTE = "web/src/routes/me/artifact-updates.tsx"
TEMPLATE = "app/web/templates/home.html"


def test_a_ui_edit_is_refused_until_the_docs_for_that_surface_are_read():
    refused = gate.reading_decision(ROUTE, [])
    assert refused["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert gate.reading_decision(ROUTE, [gate.CATALOGUE, gate.PLAYBOOK]) is None
    assert gate.reading_decision(TEMPLATE, [gate.CATALOGUE, gate.PLAYBOOK]) is not None
    assert gate.reading_decision(TEMPLATE, [gate.PLAYBOOK, gate.JINJA_PLAYBOOK]) is None


def test_only_ui_source_is_gated():
    for rel in (ROUTE, TEMPLATE, "app/web/static/js/components/markdown_safe.js"):
        assert gate.is_ui_path(rel)
    for rel in (
        "src/db.py",
        "web/src/routes/me/artifact-updates.test.tsx",
        "web/src/routeTree.gen.ts",
        "app/web/static/vendor/lib.min.js",
        "app/web/static/img/logo.png",
        "web/src/api/client.ts",
    ):
        assert not gate.is_ui_path(rel)


def test_codex_patch_targets_and_shell_reads_are_recognised():
    patch = f"*** Begin Patch\n*** Update File: {ROUTE}\n@@\n*** End Patch"
    assert gate.patch_targets(patch) == [ROUTE]
    command = f"sed -n 1,400p {gate.CATALOGUE} && cat {gate.PLAYBOOK}"
    assert gate.reads_in_command(command) == [gate.CATALOGUE, gate.PLAYBOOK]
    assert gate.reads_in_command("cat web/src/patterns/IndexPage.tsx") == []


def test_a_new_shared_pattern_or_status_word_needs_the_persons_approval():
    assert gate.is_new_pattern_component("web/src/patterns/ExportPanel.tsx")
    for rel in ("web/src/patterns/fixtures/rows.tsx", "web/src/patterns/helpers.ts", "web/src/patterns/x.stories.tsx"):
        assert not gate.is_new_pattern_component(rel)
    asked = gate.approval_decision(["web/src/patterns/ExportPanel.tsx"], [], codex=False, what="new pattern")
    assert asked["hookSpecificOutput"]["permissionDecision"] == "ask"
    seen: list[str] = []
    first = gate.approval_decision([gate.STATUS_VOCABULARY], seen, codex=True, what="status words")
    assert first["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert gate.approval_decision([gate.STATUS_VOCABULARY], seen, codex=True, what="status words") is None


def test_a_turn_is_held_once_for_a_real_change_it_made():
    held = gate.stop_decision(True, [ROUTE], False, gate.SMALL_CHANGE_LINES, [])
    assert held["decision"] == "block" and ROUTE in held["reason"]
    assert gate.stop_decision(True, [ROUTE], True, 500, []) is None
    assert gate.stop_decision(False, [ROUTE], False, 500, []) is None
    assert gate.stop_decision(True, [ROUTE], False, gate.SMALL_CHANGE_LINES - 1, []) is None
    assert gate.stop_decision(True, [ROUTE], False, 1, [ROUTE]) is not None


def test_a_session_is_held_once_per_real_change_and_released_only_by_a_review(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    route = repo / ROUTE
    route.parent.mkdir(parents=True)
    route.write_text("export const a = 1\n")
    monkeypatch.setattr(gate, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(gate, "BLOB_DIR", tmp_path / "state" / "blobs")
    git = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    gate._git(str(repo), "init", "-q", "-b", "main")
    gate._git(str(repo), "add", "-A")
    gate._git(str(repo), *git, "commit", "-qm", "base")
    gate._git(str(repo), "checkout", "-qb", "feature")
    monkeypatch.setattr(gate, "flow_stop", lambda *args: None)
    monkeypatch.setattr(
        gate,
        "ui_flow",
        lambda: types.SimpleNamespace(expect_review_rounds=lambda root: None, pre_edit_reason=lambda root, paths: None),
    )

    def event(name: str, **extra: object) -> dict | None:
        return gate.handle(name, {"session_id": "s1", "cwd": str(repo), **extra})

    def edit(lines: int) -> dict | None:
        with route.open("a") as f:
            f.write("".join(f"// line {i}\n" for i in range(lines)))
        return event("pre-edit", tool_input={"file_path": str(route)})

    assert event("pre-edit", tool_input={"file_path": str(route)})["hookSpecificOutput"]["permissionDecision"] == "deny"
    for doc in (gate.CATALOGUE, gate.PLAYBOOK):
        event("post-read", tool_input={"file_path": str(repo / doc)})
    assert edit(25) is None
    assert event("stop")["decision"] == "block"
    assert event("stop", stop_hook_active=True) is None

    reviewer = {"agent_id": "r1", "agent_type": gate.REVIEWER}
    event("post-shell", tool_input={"command": "git diff"}, **reviewer)
    edit(25)
    event("subagent-stop", **reviewer)
    assert event("stop")["decision"] == "block"

    event("post-shell", tool_input={"command": "git diff"}, **reviewer)
    event("subagent-stop", **reviewer)
    assert event("stop") is None
    assert edit(1) is None
    assert event("stop") is None
    assert gate.handle("stop", {"session_id": "other", "cwd": str(repo)}) is None


def test_a_changed_line_counts_whatever_it_starts_with_and_a_lost_baseline_needs_review(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "BLOB_DIR", tmp_path / "blobs")
    (tmp_path / "old.tsx").write_text("a\n--b\n")
    (tmp_path / "new.tsx").write_text("a\n" + "".join(f"++x{i}\n" for i in range(20)))
    old = gate.blob_of_file(tmp_path, "old.tsx")
    new = gate.blob_of_file(tmp_path, "new.tsx")
    assert gate.lines_between(tmp_path, old, new) == 21
    assert gate.cached_ref_alive(old)
    (gate.BLOB_DIR / old.removeprefix(gate.CACHED)).unlink()
    assert not gate.cached_ref_alive(old)
    _, needs_review = gate.pending_change(tmp_path, ["new.tsx"], {"new.tsx": old})
    assert needs_review == ["new.tsx"]


def test_a_ui_change_made_from_the_shell_is_held_to_the_same_steps_as_an_edit(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    route = repo / ROUTE
    other = repo / "web/src/routes/other.tsx"
    route.parent.mkdir(parents=True)
    route.write_text("export const a = 1\n")
    other.write_text("export const b = 1\n")
    monkeypatch.setattr(gate, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(gate, "BLOB_DIR", tmp_path / "state" / "blobs")
    git = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    gate._git(str(repo), "init", "-q", "-b", "main")
    gate._git(str(repo), "add", "-A")
    gate._git(str(repo), *git, "commit", "-qm", "base")
    gate._git(str(repo), "checkout", "-qb", "proto/greeting")
    route.write_text("export const a = 3\n")
    assert gate.flow_stop(repo, "branch-proto", False) is None
    assert gate.flow_stop(repo, "branch-proto", True)["decision"] == "block"
    route.write_text("export const a = 1\n")
    gate._git(str(repo), "checkout", "-q", "main")
    monkeypatch.setattr(gate, "flow_stop", lambda *args: None)
    entry = "start local Agnes first"
    monkeypatch.setattr(
        gate,
        "ui_flow",
        lambda: types.SimpleNamespace(
            expect_review_rounds=lambda root: None, pre_edit_reason=lambda root, paths: entry
        ),
    )
    calls = iter(range(100))

    def event(name: str, session: str = "s1", **extra: object) -> dict | None:
        return gate.handle(name, {"session_id": session, "cwd": str(repo), **extra})

    def shell(act, session: str = "s1") -> dict | None:
        call = {"tool_use_id": f"t{next(calls)}", "tool_input": {"command": "python3 edit.py"}}
        event("pre-shell", session, **call)
        act()
        return event("post-shell", session, **call)

    def told(noticed: dict | None) -> str:
        assert noticed is not None
        return noticed["hookSpecificOutput"]["additionalContext"]

    assert shell(lambda: None) is None
    other.write_text("export const b = 2\n")
    assert shell(lambda: None) is None
    assert event("stop") is None

    first = told(shell(lambda: route.write_text("export const a = 2\n" + "// line\n" * 25)))
    assert ROUTE in first and "other.tsx" not in first
    assert gate.CATALOGUE in first and gate.PLAYBOOK in first and entry in first
    assert gate.session_edited_ui("session-s1")
    assert event("stop")["decision"] == "block"

    def edit_and_commit() -> None:
        other.write_text("export const b = 3\n")
        gate._git(str(repo), *git, "commit", "-qam", "both")

    assert "other.tsx" in told(shell(edit_and_commit))
    assert shell(lambda: gate._git(str(repo), "reset", "-q", "--soft", "HEAD~1")) is None
    assert shell(lambda: gate._git(str(repo), *git, "commit", "-qam", "the person's work")) is None

    def commit_from_the_index_only() -> None:
        patch = f"--- a/{ROUTE}\n+++ b/{ROUTE}\n@@ -1 +1 @@\n-export const a = 2\n+export const staged = 1\n"
        assert gate._git(str(repo), "apply", "--cached", "--unidiff-zero", "-", stdin=patch) is not None
        gate._git(str(repo), *git, "commit", "-qm", "index only")

    assert ROUTE in told(shell(commit_from_the_index_only))
    gate._git(str(repo), "reset", "-q", "--hard")
    assert ROUTE in told(shell(lambda: gate._git(str(repo), "checkout", "-q", "HEAD~1", "--", ROUTE)))
    gate._git(str(repo), "reset", "-q", "--hard")
    route.write_text("export const reviewed = 1\n")
    assert ROUTE in told(shell(lambda: gate._git(str(repo), "checkout", "-q", "--", ROUTE)))

    def add_shared_parts() -> None:
        (repo / gate.PATTERNS_DIR).mkdir(parents=True)
        (repo / gate.PATTERNS_DIR / "ExportPanel.tsx").write_text("export const ExportPanel = () => null\n")
        (repo / gate.STATUS_VOCABULARY).write_text("export const words = ['done']\n")

    shared = told(shell(add_shared_parts))
    assert "creates a new shared pattern" in shared and "changes the shared status words" in shared
    gate._git(str(repo), "add", "-A")
    gate._git(str(repo), *git, "commit", "-qm", "shared parts")

    def reword_and_commit() -> None:
        (repo / gate.STATUS_VOCABULARY).write_text("export const words = ['complete']\n")
        gate._git(str(repo), *git, "commit", "-qam", "reword")

    assert "changes the shared status words" in told(shell(reword_and_commit))

    (repo / gate.STATUS_VOCABULARY).write_text("export const words = ['finished']\n")
    gate._git(str(repo), "add", "-A")
    (repo / gate.STATUS_VOCABULARY).write_text("export const words = ['finished', 'late']\n")
    assert shell(lambda: gate._git(str(repo), *git, "commit", "-qm", "staged part")) is None
    (repo / gate.STATUS_VOCABULARY).write_text("export const words = ['complete']\n")
    gate._git(str(repo), *git, "commit", "-qam", "back")
    (repo / gate.STATUS_VOCABULARY).write_text("export const words = ['finished']\n")
    (repo / gate.PATTERNS_DIR / "ExportPanel.tsx").unlink()
    rollback = told(shell(lambda: gate._git(str(repo), "checkout", "-q", "--", gate.PATTERNS_DIR)))
    assert "ExportPanel.tsx" in rollback and "approval" not in rollback

    monkeypatch.setattr(
        gate,
        "ui_flow",
        lambda: types.SimpleNamespace(expect_review_rounds=lambda root: None, pre_edit_reason=lambda root, paths: None),
    )
    for doc in (gate.CATALOGUE, gate.PLAYBOOK):
        event("post-read", "s2", tool_input={"file_path": str(repo / doc)})

    def edit_with_the_tool() -> None:
        assert event("pre-edit", "s2", tool_input={"file_path": str(route)}) is None
        route.write_text("export const a = 3\n")

    assert shell(edit_with_the_tool, "s2") is None
    assert told(shell(lambda: route.write_text("export const a = 4\n"), "s2")).count("Read `") == 0

    event("pre-shell", "s3", tool_use_id="failed", tool_input={"command": "sed -i"})
    route.write_text("export const a = 5\n" + "// more\n" * 30)
    assert not gate.session_edited_ui("session-s3")
    event("stop", "s3")
    assert gate.session_edited_ui("session-s3")


def test_only_a_message_a_person_typed_starts_a_new_count_of_review_rounds() -> None:
    assert gate.is_person_prompt({"prompt": "make the greeting hideable"})
    assert not gate.is_person_prompt({"prompt": "<task-notification>done</task-notification>"})
    assert not gate.is_person_prompt({"prompt": "continue", "wakeupSource": "schedule"})
    assert not gate.is_person_prompt({"prompt": "You are the agnes-app-reviewer agent. Read its file and follow it."})
    assert not gate.is_person_prompt({"prompt": "Follow .claude/agents/agnes-reviewer-ui.md on the last commit."})
    assert not gate.is_person_prompt({"prompt": "check the popover", "agent_id": "agent-1"})
    assert not gate.is_person_prompt({"prompt": "You are `agnes-app-reviewer`. Review the updated popover."})
    assert gate.is_person_prompt({"prompt": "Please have agnes-app-reviewer check the updated popover again."})
    assert not gate.is_person_prompt({})
