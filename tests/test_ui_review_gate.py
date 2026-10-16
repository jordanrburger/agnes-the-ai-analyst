from __future__ import annotations

import importlib.util
import pathlib

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "dev" / "ui_review_gate.py"

_spec = importlib.util.spec_from_file_location("ui_review_gate", SCRIPT)
assert _spec and _spec.loader
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)

ROUTE = "web/src/routes/me/personal-agent.tsx"


def test_first_ui_edit_is_refused_until_the_actor_has_read_the_catalogue_and_playbook():
    state: dict = {}
    refused = gate.pre_edit_decision(ROUTE, state, "main")
    assert refused["hookSpecificOutput"]["permissionDecision"] == "deny"
    for doc in gate.REQUIRED_READING:
        gate.record_read(doc, state, "main")
    assert gate.pre_edit_decision(ROUTE, state, "main") is None
    assert gate.pre_edit_decision(ROUTE, state, "subagent-1") is not None


def test_codex_patch_targets_and_shell_reads_are_recognised():
    patch = f"*** Begin Patch\n*** Update File: {ROUTE}\n@@\n*** End Patch"
    assert gate.patch_targets(patch) == [ROUTE]
    command = "sed -n 1,400p web/src/patterns/README.md && cat .claude/skills/agnes-conventions/references/ui.md"
    assert gate.reads_in_command(command) == list(gate.REQUIRED_READING)
    assert gate.reads_in_command("cat web/src/patterns/IndexPage.tsx") == []


def test_edits_outside_ui_and_to_ui_tests_are_never_gated():
    for rel in ("src/db.py", "web/src/routes/me/personal-agent.test.tsx", "web/src/routeTree.gen.ts", None):
        assert gate.pre_edit_decision(rel, {}, "main") is None


def test_turn_with_unreviewed_ui_changes_is_held_once_and_released_by_a_review():
    paths, digest = [ROUTE], "abc"
    held = gate.stop_decision(paths, digest, {}, stop_hook_active=False)
    assert held["decision"] == "block" and ROUTE in held["reason"]
    assert gate.stop_decision(paths, digest, {}, stop_hook_active=True) is None
    assert gate.stop_decision(paths, digest, {"reviewed": "abc"}, stop_hook_active=False) is None
    assert gate.stop_decision(paths, "changed", {"reviewed": "abc"}, stop_hook_active=False) is not None
    assert gate.stop_decision([], "", {}, stop_hook_active=False) is None


def test_a_small_ui_change_waits_for_the_next_review_unless_it_adds_a_file():
    paths, digest = [ROUTE], "abc"
    small = gate.SMALL_CHANGE_LINES - 1
    assert gate.lines_changed("a\nb\n", "a\nc\nd\n") == 3
    assert gate.stop_decision(paths, digest, {}, False, changed_lines=small, new_files=[]) is None
    assert gate.stop_decision(paths, digest, {}, False, changed_lines=small, new_files=[ROUTE]) is not None
    assert gate.stop_decision(paths, digest, {}, False, changed_lines=gate.SMALL_CHANGE_LINES, new_files=[]) is not None


def test_a_new_shared_pattern_needs_the_persons_approval():
    paths = ["web/src/patterns/ExportPanel.tsx"]
    asked = gate.new_pattern_decision(paths, {}, codex=False)
    assert asked["hookSpecificOutput"]["permissionDecision"] == "ask"
    state: dict = {}
    first = gate.new_pattern_decision(paths, state, codex=True)
    assert first["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert gate.new_pattern_decision(paths, state, codex=True) is None
    assert gate.new_pattern_decision([], {}, codex=False) is None
