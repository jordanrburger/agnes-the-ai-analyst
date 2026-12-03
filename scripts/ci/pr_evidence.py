from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from scripts.ci.selection_rules import matches_any

ROOT = Path(__file__).resolve().parents[2]
RULES_FILE = Path(__file__).resolve().with_suffix(".json")
TEMPLATE = ROOT / ".github" / "pull_request_template.md"
HEADING = re.compile(r"^(#{1,4})\s+(.*?)\s*#*\s*$", re.MULTILINE)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
BOILERPLATE = re.compile(r"^.*(?:Generated with \[Claude Code\]|Co-Authored-By:).*$", re.MULTILINE | re.IGNORECASE)
NOT_UI = re.compile(r"^[\s`*_]*not a ui change[\s`*_.]*$", re.MULTILINE | re.IGNORECASE)
LINK = re.compile(r"\]\([^)]*\)|https?://\S+")
SHA = re.compile(r"(?<![0-9a-f])[0-9a-f]{7,40}(?![0-9a-f])")
HEADING_WORDS = re.compile(r"[^a-z ]+")
LIST_ITEM = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])(?:\s|$)")
CLAUSE_BREAK = re.compile(r"[.;!?\n]")
LISTED_PATHS = 3

NOT_NEEDED = "not needed"
PRESENT = "present"
NO_RESULT = "no observed result recognised"
STALE = "run on an older commit"
NO_REVISION = "no revision named"
MISSING = "missing"
BEFORE_PR = "needed once the PR exists"
NOT_EVALUATED = "not evaluated"
REPORTED = frozenset({NO_RESULT, STALE, NO_REVISION, MISSING})


@cache
def load_rules(path: Path = RULES_FILE) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def _term(term: str) -> re.Pattern[str]:
    head = r"\b" if term[0].isalnum() else ""
    tail = r"\b" if term[-1].isalnum() else ""
    return re.compile(head + re.escape(term) + tail)


def _mentions(text: str, terms: list[str]) -> bool:
    return any(_term(term).search(text) for term in terms)


def has_behaviour(path: str, rules: dict) -> bool:
    if matches_any(path, rules["shipped_tooling"]) and not path.endswith(".md"):
        return True
    return not matches_any(path, rules["no_behaviour"])


def path_surfaces(path: str, rules: dict) -> list[str]:
    for entry in rules["path_surfaces"]:
        if matches_any(path, entry["globs"]):
            return list(entry["surfaces"])
    return []


def named_surfaces(text: str, rules: dict) -> list[str]:
    plain = LINK.sub("", text).lower()
    return [surface for surface, terms in rules["named_surfaces"].items() if _mentions(plain, terms)]


@dataclass
class Surfaces:
    behaviour: list[str] = field(default_factory=list)
    by_path: dict[str, list[str]] = field(default_factory=dict)
    named: dict[str, list[str]] = field(default_factory=dict)
    unmapped: list[str] = field(default_factory=list)

    @property
    def needed(self) -> bool:
        return bool(self.behaviour)

    def all(self) -> list[str]:
        return list(dict.fromkeys([*self.by_path, *self.named]))


def surfaces(paths: list[str], read: Callable[[str], str | None], rules: dict) -> Surfaces:
    found = Surfaces(behaviour=[path for path in paths if has_behaviour(path, rules)])
    for path in found.behaviour:
        mapped = path_surfaces(path, rules)
        if not mapped:
            found.unmapped.append(path)
        for surface in mapped:
            found.by_path.setdefault(surface, []).append(path)
    if found.needed:
        for path in paths:
            if matches_any(path, rules["naming_files"]):
                for surface in named_surfaces(read(path) or "", rules):
                    found.named.setdefault(surface, []).append(path)
    return found


def _sections(body: str, rules: dict) -> list[tuple[str, str]]:
    headings = list(HEADING.finditer(body))
    out = []
    for index, heading in enumerate(headings):
        title = " ".join(HEADING_WORDS.sub(" ", heading.group(2).lower()).split())
        if not any(title.startswith(word) for word in rules["evidence_headings"]):
            continue
        level = len(heading.group(1))
        end = next(
            (later.start() for later in headings[index + 1 :] if len(later.group(1)) <= level),
            len(body),
        )
        out.append((title, body[heading.end() : end]))
    return out


def _clean(text: str) -> str:
    text = NOT_UI.sub("", BOILERPLATE.sub("", HTML_COMMENT.sub("", text)))
    return text.strip()


@cache
def template_placeholders(template: Path = TEMPLATE) -> frozenset[str]:
    try:
        text = template.read_text(encoding="utf-8")
    except OSError:
        return frozenset()
    return frozenset(" ".join(_clean(part).split()) for _, part in _sections(text, load_rules()))


def evidence_text(body: str, rules: dict, placeholders: frozenset[str] = frozenset()) -> str:
    kept = []
    for _, part in _sections(body or "", rules):
        cleaned = _clean(part)
        if cleaned and " ".join(cleaned.split()) not in placeholders:
            kept.append(cleaned)
    return "\n\n".join(kept)


def named_revision(text: str, commits: list[str]) -> str | None:
    tokens = set(SHA.findall(text.lower()))
    if not tokens:
        return None
    return next((commit for commit in commits if any(commit.startswith(token) for token in tokens)), None)


def entries(text: str) -> list[str]:
    out: list[list[str]] = []
    in_item = blank = False
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not line.strip():
            blank = True
            continue
        item = bool(LIST_ITEM.match(line))
        continues = not blank or (in_item and line[:1] in " \t")
        if item or not out or not continues:
            out.append([line])
            in_item = item
        else:
            out[-1].append(line)
        blank = False
    return ["\n".join(lines) for lines in out]


def _observed_match(text: str, start: int, rules: dict) -> bool:
    clause = CLAUSE_BREAK.split(text[:start])[-1]
    return not _mentions(clause, rules["expectation_words"])


def states_result(text: str, rules: dict) -> bool:
    lowered = text.lower()
    return _mentions(lowered, rules["result_terms"]) or any(
        _observed_match(lowered, match.start(), rules)
        for pattern in rules["result_patterns"]
        for match in re.finditer(pattern, lowered)
    )


def observed_revision(text: str, commits: list[str], rules: dict) -> str | None:
    runs: set[str] = set()
    current: str | None = None
    for entry in entries(text):
        current = named_revision(entry, commits) or current
        if current is not None and states_result(entry, rules):
            runs.add(current)
    return next((commit for commit in commits if commit in runs), None)


def _listed(paths: list[str]) -> str:
    shown = ", ".join(paths[:LISTED_PATHS])
    return shown + (f" and {len(paths) - LISTED_PATHS} more" if len(paths) > LISTED_PATHS else "")


def evaluate(
    body: str,
    found: Surfaces,
    commits: list[str],
    changed_since: Callable[[str], list[str]],
    rules: dict,
    placeholders: frozenset[str] = frozenset(),
) -> tuple[str, str]:
    if not found.needed:
        return NOT_NEEDED, "Only documentation, tests, CI or tooling changed, so no scenario evidence is expected."
    head = commits[0][:10] if commits else "the last commit"
    text = evidence_text(body, rules, placeholders)
    if not text:
        return MISSING, (
            f"The description has no filled-in Validation or Evidence section. Add the change's main scenario, "
            f"run on {head}, and what the run returned or showed."
        )
    named = named_revision(text, commits)
    if named is None:
        return NO_REVISION, (
            f"The validation names no commit of this branch, so it does not show the run was on the last commit. "
            f"Name {head} next to the run."
        )
    revision = observed_revision(text, commits, rules)
    if revision is None:
        return NO_RESULT, (
            f"The validation names {named[:10]} but the check recognised no observed result in the same entry. "
            "State what the run returned or showed next to the commit it ran on; the check cannot judge the "
            "wording, so a reviewer will."
        )
    later = [path for path in changed_since(revision) if has_behaviour(path, rules)] if revision != commits[0] else []
    if later:
        touched = surfaces(later, lambda _path: None, rules)
        reach = ", ".join(touched.all()) or "behaviour"
        return STALE, (
            f"The newest run with a result is on {revision[:10]}; later commits change {reach} ({_listed(later)}). Re-run the "
            f"scenarios that go through them on {head} and update the description; the rest of the evidence stands."
        )
    since = "" if revision == commits[0] else " (later commits change no behaviour)"
    return PRESENT, (
        f"The validation shows a run on {revision[:10]}{since} with an observed result. Whether it is the change's "
        "main scenario is the reviewer's call."
    )


def describe(found: Surfaces) -> str:
    lines = []
    if found.by_path:
        reached = "; ".join(f"{surface} ({_listed(paths)})" for surface, paths in found.by_path.items())
        lines.append(f"Surfaces the changed paths reach: {reached}.")
    if found.named:
        named = "; ".join(f"{surface} ({_listed(paths)})" for surface, paths in found.named.items())
        lines.append(f"Surfaces the added changelog or user-doc lines name: {named}.")
    if found.unmapped:
        lines.append(f"Behaviour paths no surface rule covers: {_listed(found.unmapped)}.")
    return "\n".join(lines)


def render(status: str, message: str, found: Surfaces) -> str:
    parts = [f"### Scenario evidence: {status}", ""]
    if found.needed:
        parts += [
            describe(found),
            "",
            "The bar: the change's main scenario run on the last commit, with its observed result, in the "
            "Validation section (CONTRIBUTING.md, Dev workflow). After a fix, only the scenarios that go through "
            "what the fix changed need a new run. Tests follow CONTRIBUTING.md as before.",
            "",
        ]
    parts += [message, "", "Report-only: this check never blocks."]
    return "\n".join(parts) + "\n"


def git(repo: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def _lines(output: str | None) -> list[str]:
    return [line for line in (output or "").splitlines() if line.strip()]


def added_text(repo: Path, base: str, head: str, path: str) -> str:
    diff = git(repo, "diff", "--no-renames", "--unified=0", base, head, "--", path) or ""
    return "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))


def assess(repo: Path, base: str, head: str, body: str | None, rules: dict | None = None) -> tuple[str, str]:
    rules = rules or load_rules()
    merge_base = (git(repo, "merge-base", base, head) or "").strip()
    if not merge_base:
        return (
            NOT_EVALUATED,
            f"### Scenario evidence: {NOT_EVALUATED}\n\nCannot find the merge base of {head} and {base}.\n",
        )
    paths = _lines(git(repo, "diff", "--no-renames", "--name-only", merge_base, head))
    found = surfaces(paths, lambda path: added_text(repo, merge_base, head, path), rules)
    commits = _lines(git(repo, "rev-list", "--topo-order", f"{merge_base}..{head}"))
    if body is None:
        if not found.needed:
            return NOT_NEEDED, render(NOT_NEEDED, "No scenario evidence will be needed.", found)
        message = (
            f"No pull request yet. Its Validation section will need the main scenario run on the last commit "
            f"({head[:10]} now) and what the run returned or showed."
        )
        return BEFORE_PR, render(BEFORE_PR, message, found)

    def changed_since(revision: str) -> list[str]:
        log = git(repo, "log", "--first-parent", "--no-merges", "--format=", "--name-only", f"{revision}..{head}")
        return list(dict.fromkeys(_lines(log)))

    status, message = evaluate(body, found, commits, changed_since, rules, template_placeholders())
    return status, render(status, message, found)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report whether a pull request shows its main scenario run.")
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    status, text = assess(ROOT, args.base, args.head, os.environ.get("PR_BODY", ""))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text)
    print(text)
    if status in REPORTED:
        print(f"::warning title=Scenario evidence::{status}: see the job summary")
    return 0


if __name__ == "__main__":
    sys.exit(main())
