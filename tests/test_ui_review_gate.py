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
        "web/src/routes/me/personal-agent.test.tsx",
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
