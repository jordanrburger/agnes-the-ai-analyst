#!/usr/bin/env python3
from __future__ import annotations

import argparse
import inspect
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = REPO_ROOT / "tests" / "snapshots" / "cli_help_violations.txt"

SUMMARY_MAX = 80
SECTION_THRESHOLD = 12

RULES = {
    "summary-missing": "every visible command and group has a one-line summary",
    "summary-multiline": "the summary (first paragraph) is a single line; details go in a second paragraph",
    "summary-too-long": f"the summary is at most {SUMMARY_MAX} characters",
    "summary-capital": "the summary starts with a capital letter",
    "summary-period": "the summary is a sentence ending with a period",
    "summary-internal": (
        "the summary speaks the user's language: no API paths or HTTP verbs, spec references, "
        "backticks, or internal words (app-state, server-only, PAT)"
    ),
    "group-sections": (
        f"a group with more than {SECTION_THRESHOLD} visible subcommands puts every one "
        "in a named section (rich_help_panel)"
    ),
    "help-markup": (
        "help text holds no Rich markup: typer drops a [word] it reads as a style tag, "
        "so a literal bracket is written \\["
    ),
}

_INTERNAL_WORDS = re.compile(r"(?<![\w/])/(?:api|v\d+)/|\bspec\b|§|`|\bapp-state\b|\bserver-only\b", re.IGNORECASE)
_INTERNAL_TERMS = re.compile(r"\b(?:GET|POST|PUT|PATCH|DELETE|PAT)\b")


def summary_of(command) -> str:
    text = command.short_help or command.help or ""
    return inspect.cleandoc(text).split("\n\n")[0].strip()


def summary_violations(summary: str) -> list[str]:
    if not summary:
        return ["summary-missing"]
    found = []
    if "\n" in summary:
        found.append("summary-multiline")
    if len(summary) > SUMMARY_MAX:
        found.append("summary-too-long")
    if not summary[0].isupper():
        found.append("summary-capital")
    if not summary.endswith("."):
        found.append("summary-period")
    if _INTERNAL_WORDS.search(summary) or _INTERNAL_TERMS.search(summary):
        found.append("summary-internal")
    return found


def has_markup(text: str | None) -> bool:
    if not text or "[" not in text:
        return False
    from rich.errors import MarkupError
    from rich.text import Text

    try:
        return bool(Text.from_markup(text).spans)
    except MarkupError:
        return True


def _visible(group) -> list[tuple[str, object]]:
    return [(name, sub) for name, sub in group.commands.items() if not sub.hidden]


def collect(root, root_name: str = "agnes") -> list[str]:
    import click

    found: list[str] = []

    def walk(command, path: str) -> None:
        if path != root_name:
            found.extend(f"{rule} {path}" for rule in summary_violations(summary_of(command)))
        if isinstance(command, click.Group):
            subs = _visible(command)
            if len(subs) > SECTION_THRESHOLD and any(not getattr(sub, "rich_help_panel", None) for _, sub in subs):
                found.append(f"group-sections {path}")
            for name, sub in subs:
                walk(sub, f"{path} {name}")

    def walk_markup(command, path: str) -> None:
        if any(has_markup(text) for text in (command.help, command.short_help, command.epilog)):
            found.append(f"help-markup {path}")
        found.extend(
            f"help-markup {path} {param.name}" for param in command.params if has_markup(getattr(param, "help", None))
        )
        if isinstance(command, click.Group):
            for name, sub in command.commands.items():
                walk_markup(sub, f"{path} {name}")

    walk(root, root_name)
    walk_markup(root, root_name)
    return sorted(set(found))


def current_violations() -> list[str]:
    import typer

    sys.path.insert(0, str(REPO_ROOT))
    from cli.main import app

    return collect(typer.main.get_command(app))


def committed_violations() -> list[str] | None:
    if not SNAPSHOT_PATH.exists():
        return None
    return [line for line in SNAPSHOT_PATH.read_text(encoding="utf-8").splitlines() if line]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Check `agnes` help text against the CLI help rules in "
            ".claude/skills/agnes-conventions/references/command-ux.md (Help text). "
            "--write stores the current violations as the shrink-only list "
            "tests/test_cli_help_panels.py compares against."
        )
    )
    parser.add_argument("--write", action="store_true", help="Store the current violations as the frozen list.")
    parser.add_argument("--group", help="Only report commands under this path, e.g. 'agnes agent'.")
    args = parser.parse_args(argv)
    lines = current_violations()
    if args.write:
        SNAPSHOT_PATH.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        print(f"wrote {len(lines)} violations to {SNAPSHOT_PATH.relative_to(REPO_ROOT)}")
        return 0
    if args.group:
        prefix = args.group.strip()
        lines = [
            line for line in lines if line.split(" ", 1)[1] == prefix or line.split(" ", 1)[1].startswith(prefix + " ")
        ]
    for line in lines:
        print(line)
    by_rule: dict[str, int] = {}
    for line in lines:
        by_rule[line.split(" ", 1)[0]] = by_rule.get(line.split(" ", 1)[0], 0) + 1
    for rule, count in sorted(by_rule.items()):
        print(f"# {rule}: {count} — {RULES[rule]}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
