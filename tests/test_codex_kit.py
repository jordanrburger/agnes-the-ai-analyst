from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import sys
import tomllib

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sync = _load("sync_codex_kit", "scripts/dev/sync_codex_kit.py")
codex_hook = _load("codex_hook", "scripts/codex_hook.py")

HOOK_EVENTS_NOT_PORTED: dict[str, str] = {
    "PostToolUseFailure": "Codex has no failure event; its PostToolUse also fires after a shell command that exits non-zero",
}
HOOK_TOOLS_NOT_PORTED: dict[str, str] = {
    "MultiEdit": "Codex has no MultiEdit tool; its edits arrive as Edit or Write",
    "Read": "Codex reads files through shell commands, which the Bash matcher covers",
    "Agent": "Codex starts a reviewer without a tool call a hook can refuse; docs/codex-development.md says so",
    "Task": "the older name of the Agent tool",
}


def test_codex_layer_is_in_sync():
    problems = sync.drift(REPO_ROOT, sync.build_outputs(REPO_ROOT))
    assert not problems, "Codex layer is stale; run scripts/dev/sync_codex_kit.py and commit:\n" + "\n".join(problems)


def test_skill_names_match_their_folders():
    for skill in sorted((REPO_ROOT / ".claude" / "skills").glob("*/SKILL.md")):
        data = sync.frontmatter(skill)
        assert data.get("name") == skill.parent.name, (
            f"{skill}: `name` must equal the folder name (Codex calls skills by it)"
        )
        assert str(data.get("description") or "").strip(), f"{skill}: needs a description"


def test_agents_md_is_a_symlink_to_claude_md():
    agents_md = REPO_ROOT / "AGENTS.md"
    assert agents_md.is_symlink(), (
        "AGENTS.md must be a symlink to CLAUDE.md (an editor may have replaced it with a copy)"
    )
    assert os.readlink(agents_md) == "CLAUDE.md"


def test_claude_md_fits_the_codex_instruction_limit():
    config = tomllib.loads((REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8"))
    limit = config["project_doc_max_bytes"]
    size = (REPO_ROOT / "CLAUDE.md").stat().st_size
    assert size < limit, (
        f"CLAUDE.md is {size} bytes, Codex reads only {limit} (project_doc_max_bytes in .codex/config.toml): "
        "raise the limit or trim CLAUDE.md"
    )


def _hooks(rel: str) -> dict:
    return json.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))["hooks"]


def test_every_claude_hook_event_is_ported():
    missing = set(_hooks(".claude/settings.json")) - set(_hooks(".codex/hooks.json")) - set(HOOK_EVENTS_NOT_PORTED)
    assert not missing, (
        f"port these Claude hook events to .codex/hooks.json or exempt them with a reason: {sorted(missing)}"
    )


def _matched_tools(entries: list) -> set[str]:
    return {tool for entry in entries for tool in (entry.get("matcher") or "*").split("|")}


def test_every_claude_hook_matcher_is_ported():
    claude, codex = _hooks(".claude/settings.json"), _hooks(".codex/hooks.json")
    for event in ("PreToolUse", "PostToolUse"):
        ported = _matched_tools(codex.get(event, []))
        missing = set() if "*" in ported else _matched_tools(claude[event]) - ported - set(HOOK_TOOLS_NOT_PORTED)
        assert not missing, (
            f"{event}: add {sorted(missing)} to the .codex/hooks.json matcher or exempt it with a reason"
        )


def _only_command(entries: list) -> tuple[str, str]:
    assert len(entries) == 1 and len(entries[0]["hooks"]) == 1, "keep .codex/hooks.json to one dispatch per event"
    return entries[0].get("matcher", ""), entries[0]["hooks"][0]["command"]


def test_session_start_hook_runs_the_claude_command():
    _, claude = _only_command(_hooks(".claude/settings.json")["SessionStart"])
    _, codex = _only_command(_hooks(".codex/hooks.json")["SessionStart"])
    assert codex == claude.replace("$CLAUDE_PROJECT_DIR", "$(git rev-parse --show-toplevel)")


def test_edit_hooks_dispatch_to_codex_hook():
    codex = _hooks(".codex/hooks.json")
    for event, sub, expected in (
        ("PreToolUse", "pre-tool-use", "Edit|Write|Bash"),
        ("PostToolUse", "post-tool-use", "Edit|Write|Bash"),
        ("Stop", "stop", ""),
        ("SubagentStop", "subagent-stop", ""),
    ):
        matcher, command = _only_command(codex[event])
        assert matcher == expected, f"{event} must match {expected}"
        assert command == f'python3 "$(git rev-parse --show-toplevel)/scripts/codex_hook.py" {sub}'


def test_rules_declare_paths_codex_can_read():
    for rule in sorted((REPO_ROOT / ".claude" / "rules").glob("*.md")):
        globs, _ = codex_hook.parse_rule(rule.read_text(encoding="utf-8"))
        assert globs, f'{rule}: write `paths` as a one-line JSON array, e.g. paths: ["web/src/**"]'


def test_generated_agents_carry_the_required_keys():
    files = sorted((REPO_ROOT / ".codex" / "agents").glob("*.toml"))
    assert files, "no Codex agents generated"
    for path in files:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        assert {"name", "description", "developer_instructions"} <= data.keys(), path


def test_dockerignores_exclude_the_codex_layer():
    for rel in (
        ".dockerignore",
        "tests/e2e/Dockerfile.e2e.dockerignore",
        "tests/e2e/demo/Dockerfile.demo.dockerignore",
    ):
        lines = (REPO_ROOT / rel).read_text(encoding="utf-8").splitlines()
        assert ".agents/" in lines and ".codex/" in lines, f"{rel} must exclude .agents/ and .codex/"
