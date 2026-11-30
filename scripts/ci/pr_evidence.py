from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from scripts.ci.frontend_gates_scope import changed_paths, load_config
from scripts.ci.selection_rules import matches_any

UI_GLOBS = ("web/**", "app/web/**")
TEMPLATE = Path(__file__).resolve().parents[2] / ".github" / "pull_request_template.md"
SECTION = re.compile(r"^##\s+Evidence\s*$(.*?)(?=^##\s|\Z)", re.DOTALL | re.MULTILINE | re.IGNORECASE)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
BOILERPLATE = re.compile(r"^.*(?:Generated with \[Claude Code\]|Co-Authored-By:).*$", re.MULTILINE | re.IGNORECASE)
NOT_UI = re.compile(r"^[\s`*_]*not a ui change[\s`*_.]*$", re.IGNORECASE)


def ui_paths(paths: list[str], inert: list[str]) -> list[str]:
    return [p for p in paths if matches_any(p, UI_GLOBS) and not matches_any(p, inert)]


def evidence_text(body: str) -> str:
    match = SECTION.search(body or "")
    if not match:
        return ""
    return BOILERPLATE.sub("", HTML_COMMENT.sub("", match.group(1))).strip()


def template_placeholder() -> str:
    return evidence_text(TEMPLATE.read_text(encoding="utf-8"))


def report(paths: list[str], body: str, inert: list[str], placeholder: str = "") -> tuple[str, str]:
    ui = ui_paths(paths, inert)
    if not ui:
        return "not-ui", "No page or web-app file changed, so no product evidence is expected."
    text = evidence_text(body)
    unfilled = not text or " ".join(text.split()) == " ".join(placeholder.split()) or NOT_UI.match(text)
    if not unfilled:
        return "present", f"{len(ui)} web file(s) changed and the Evidence section is filled in."
    return (
        "missing",
        f"{len(ui)} web file(s) changed and the Evidence section is empty. Add a screenshot, a recording or a "
        "link to the verification run (see the verify-agnes-app skill).",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report whether a UI pull request carries product evidence.")
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    repo = Path(__file__).resolve().parents[2]
    inert = load_config().get("inert", [])
    status, message = report(
        changed_paths(repo, args.base, args.head), os.environ.get("PR_BODY", ""), inert, template_placeholder()
    )
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    text = f"### Product evidence: {status}\n\n{message}\n\nReport-only: this check never blocks a merge.\n"
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text)
    print(text)
    if status == "missing":
        print(f"::warning title=Product evidence::{message}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
