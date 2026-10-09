from __future__ import annotations

import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRIES_DIR = REPO_ROOT / "docs" / "ux-principles"
RULES_FILE = REPO_ROOT / ".claude" / "rules" / "ux-principles.md"
EXEMPTIONS_FILE = REPO_ROOT / "web" / "ux-exemptions.json"

STATUSES = ("accepted", "proposed", "retired")
SLUG = re.compile(r"^[a-z]+(-[a-z]+)*$")
LABEL = re.compile(r"^\*\*([A-Za-z ]+):\*\*[ \t]*(.*)$")
INDEX_LINE = re.compile(r"^- \[([^\]]+)\]\(\.\./\.\./docs/ux-principles/([^)]+)\.md\) — (.+)$")
BACKTICKED = re.compile(r"`([^`\s]+)`")
TEST_FILE = re.compile(r"(^|/)(test_[^/]+\.py|[^/]+\.test\.tsx?)$")
REQUIRED_LABELS = ("Status", "Rule", "Applies to", "Not for", "Why", "Enforcement", "Known gaps")
SURFACES = ("spa", "jinja")


def parse_entry(path: Path) -> dict:
    lines = path.read_text().splitlines()
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else ""
    fields: dict[str, str] = {}
    current: str | None = None
    for line in lines[1:]:
        match = LABEL.match(line)
        if match:
            current = match.group(1)
            fields[current] = match.group(2).strip()
        elif current is not None:
            fields[current] = (fields[current] + "\n" + line).strip()
    return {"title": title, "fields": fields, "slug": path.stem}


def load_entries(directory: Path) -> dict[str, dict]:
    return {path.stem: parse_entry(path) for path in sorted(directory.glob("*.md"))}


def enforcement_bullets(enforcement: str) -> dict[str, str]:
    bullets: dict[str, str] = {}
    for line in enforcement.splitlines():
        match = re.match(r"^- (spa|jinja):\s*(.*)$", line.strip())
        if match:
            bullets[match.group(1)] = match.group(2)
    return bullets


def enforcement_paths(bullet: str) -> list[str]:
    return [token for token in BACKTICKED.findall(bullet) if TEST_FILE.search(token)]


def entry_problems(directory: Path, repo_root: Path) -> list[str]:
    problems: list[str] = []
    for slug, entry in load_entries(directory).items():
        fields = entry["fields"]
        if not SLUG.match(slug):
            problems.append(f"{slug}: the slug must be kebab-case words with no numbers")
        if entry["title"] != slug:
            problems.append(f"{slug}: the H1 is '{entry['title']}' but must equal the file name '{slug}'")
        for label in REQUIRED_LABELS:
            if not fields.get(label, "").strip():
                problems.append(f"{slug}: missing or empty **{label}:**")
        status = fields.get("Status", "").strip()
        if status and status not in STATUSES:
            problems.append(f"{slug}: Status '{status}' must be one of {', '.join(STATUSES)}")
        if status == "retired" and not (fields.get("Retired", "").strip() or fields.get("Superseded by", "").strip()):
            problems.append(f"{slug}: a retired principle needs **Retired:** with a reason or **Superseded by:**")
        bullets = enforcement_bullets(fields.get("Enforcement", ""))
        for surface in SURFACES:
            if surface not in bullets:
                problems.append(f"{slug}: Enforcement has no '- {surface}:' bullet")
                continue
            bullet = bullets[surface]
            paths = enforcement_paths(bullet)
            if "review only" not in bullet and not paths:
                problems.append(f"{slug}: Enforcement {surface} names no test path and does not say 'review only'")
            for rel in paths:
                target = repo_root / rel
                if not target.is_file():
                    problems.append(f"{slug}: Enforcement {surface} names {rel}, which does not exist")
                elif slug not in target.read_text():
                    problems.append(f"{slug}: {rel} never mentions '{slug}', so it is not tied to the principle")
    return problems


def index_problems(directory: Path, rules_file: Path) -> list[str]:
    entries = load_entries(directory)
    live = {slug: e for slug, e in entries.items() if e["fields"].get("Status", "").strip() != "retired"}
    problems: list[str] = []
    indexed: dict[str, str] = {}
    for line in rules_file.read_text().splitlines():
        if not line.startswith("- ["):
            continue
        match = INDEX_LINE.match(line)
        if not match or match.group(1) != match.group(2):
            problems.append(f"index line is malformed: {line[:80]}")
            continue
        slug, sentence = match.group(1), match.group(3)
        if slug in indexed:
            problems.append(f"{slug}: listed twice in the index")
        indexed[slug] = sentence
    for slug in sorted(set(live) - set(indexed)):
        problems.append(f"{slug}: not listed in the index")
    for slug in sorted(set(indexed) - set(live)):
        problems.append(f"{slug}: listed in the index but has no non-retired entry")
    for slug in sorted(set(live) & set(indexed)):
        rule = live[slug]["fields"].get("Rule", "").strip()
        if indexed[slug] != rule:
            problems.append(f"{slug}: the index sentence differs from the entry's Rule")
    return problems


def exemption_problems(directory: Path, exemptions_file: Path) -> list[str]:
    entries = load_entries(directory)
    web_src = exemptions_file.parent / "src"
    problems: list[str] = []
    for slug, paths in json.loads(exemptions_file.read_text()).items():
        entry = entries.get(slug)
        if entry is None:
            problems.append(f"{slug}: exemptions name a principle that has no entry")
        elif entry["fields"].get("Status", "").strip() == "retired":
            problems.append(f"{slug}: exemptions name a retired principle")
        for rel in paths:
            if not (web_src / rel).exists():
                problems.append(f"{slug}: exempted path web/src/{rel} does not exist")
    return problems


def _entry(
    *,
    slug: str = "sample-rule",
    title: str | None = None,
    status: str = "accepted",
    rule: str = "A list offers a filter.",
    spa: str = "review only",
    jinja: str = "review only",
    extra: str = "",
    drop: str = "",
) -> str:
    lines = [
        f"# {title or slug}",
        "",
        f"**Status:** {status}",
        f"**Rule:** {rule}",
        "**Applies to:** lists.",
        "**Not for:** menus.",
        "**Why:** an incident.",
        "**Enforcement:**",
        f"- spa: {spa}",
        f"- jinja: {jinja}",
        "**Known gaps:** none yet.",
        extra,
    ]
    return "\n".join(line for line in lines if not (drop and line.startswith(f"**{drop}:**"))) + "\n"


def _write(directory: Path, slug: str, text: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{slug}.md").write_text(text)


def _index(path: Path, lines: list[str]) -> Path:
    path.write_text("# UX principles\n\n" + "\n".join(lines) + "\n")
    return path


def _index_line(slug: str, rule: str) -> str:
    return f"- [{slug}](../../docs/ux-principles/{slug}.md) — {rule}"


class TestRepositoryRegistry:
    def test_every_entry_is_well_formed_and_enforced(self) -> None:
        assert entry_problems(ENTRIES_DIR, REPO_ROOT) == []

    def test_the_agent_index_lists_exactly_the_live_entries(self) -> None:
        assert index_problems(ENTRIES_DIR, RULES_FILE) == []

    def test_every_exemption_names_a_live_principle_and_an_existing_file(self) -> None:
        assert exemption_problems(ENTRIES_DIR, EXEMPTIONS_FILE) == []

    def test_the_seed_principle_is_registered(self) -> None:
        assert "list-quick-filter" in load_entries(ENTRIES_DIR)


class TestEntryGuard:
    def test_a_complete_entry_passes(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry())
        assert entry_problems(tmp_path / "entries", tmp_path) == []

    def test_a_missing_field_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(drop="Not for"))
        assert any("**Not for:**" in p for p in entry_problems(tmp_path / "entries", tmp_path))

    def test_an_unknown_status_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(status="maybe"))
        assert any("Status 'maybe'" in p for p in entry_problems(tmp_path / "entries", tmp_path))

    def test_an_h1_that_differs_from_the_file_name_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(title="other-rule"))
        assert any("H1" in p for p in entry_problems(tmp_path / "entries", tmp_path))

    def test_a_numbered_slug_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "rule-07", _entry(slug="rule-07"))
        assert any("kebab-case" in p for p in entry_problems(tmp_path / "entries", tmp_path))

    def test_a_retired_entry_needs_a_reason(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(status="retired"))
        assert any("retired" in p for p in entry_problems(tmp_path / "entries", tmp_path))
        _write(
            tmp_path / "entries", "sample-rule", _entry(status="retired", extra="**Retired:** replaced by a pattern.")
        )
        assert entry_problems(tmp_path / "entries", tmp_path) == []

    def test_a_surface_without_a_bullet_is_reported(self, tmp_path: Path) -> None:
        text = _entry().replace("- jinja: review only\n", "")
        _write(tmp_path / "entries", "sample-rule", text)
        assert any("'- jinja:' bullet" in p for p in entry_problems(tmp_path / "entries", tmp_path))

    def test_a_surface_that_neither_names_a_test_nor_says_review_only_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(spa="the pattern does it"))
        assert any("names no test path" in p for p in entry_problems(tmp_path / "entries", tmp_path))

    def test_a_missing_test_path_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(spa="`web/src/gone.test.ts`"))
        assert any("does not exist" in p for p in entry_problems(tmp_path / "entries", tmp_path))

    def test_a_test_that_does_not_mention_the_slug_is_reported(self, tmp_path: Path) -> None:
        target = tmp_path / "web" / "src" / "x.test.ts"
        target.parent.mkdir(parents=True)
        target.write_text("describe('something else', () => {})\n")
        _write(tmp_path / "entries", "sample-rule", _entry(spa="`web/src/x.test.ts`"))
        assert any("never mentions 'sample-rule'" in p for p in entry_problems(tmp_path / "entries", tmp_path))

    def test_a_test_that_mentions_the_slug_passes(self, tmp_path: Path) -> None:
        target = tmp_path / "web" / "src" / "x.test.ts"
        target.parent.mkdir(parents=True)
        target.write_text("describe('sample-rule: x', () => {})\n")
        _write(tmp_path / "entries", "sample-rule", _entry(spa="`web/src/x.test.ts`"))
        assert entry_problems(tmp_path / "entries", tmp_path) == []

    def test_a_non_test_file_in_enforcement_is_not_taken_for_a_test(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(spa="`web/src/helper.ts`"))
        assert any("names no test path" in p for p in entry_problems(tmp_path / "entries", tmp_path))


class TestIndexGuard:
    def test_a_matching_index_passes(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry())
        rules = _index(tmp_path / "rules.md", [_index_line("sample-rule", "A list offers a filter.")])
        assert index_problems(tmp_path / "entries", rules) == []

    def test_a_missing_index_line_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry())
        rules = _index(tmp_path / "rules.md", [])
        assert any("not listed" in p for p in index_problems(tmp_path / "entries", rules))

    def test_a_stale_index_line_is_reported(self, tmp_path: Path) -> None:
        rules = _index(tmp_path / "rules.md", [_index_line("gone-rule", "A list offers a filter.")])
        _write(tmp_path / "entries", "sample-rule", _entry())
        problems = index_problems(tmp_path / "entries", rules)
        assert any("gone-rule" in p and "no non-retired entry" in p for p in problems)

    def test_a_retired_entry_must_not_stay_in_the_index(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(status="retired", extra="**Retired:** replaced."))
        rules = _index(tmp_path / "rules.md", [_index_line("sample-rule", "A list offers a filter.")])
        assert any("no non-retired entry" in p for p in index_problems(tmp_path / "entries", rules))

    def test_an_index_sentence_that_drifted_from_the_rule_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry())
        rules = _index(tmp_path / "rules.md", [_index_line("sample-rule", "A list offers a different filter.")])
        assert any("differs from the entry's Rule" in p for p in index_problems(tmp_path / "entries", rules))


class TestExemptionGuard:
    def test_valid_exemptions_pass(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry())
        (tmp_path / "web" / "src" / "routes").mkdir(parents=True)
        (tmp_path / "web" / "src" / "routes" / "a.tsx").write_text("")
        exemptions = tmp_path / "web" / "ux-exemptions.json"
        exemptions.write_text(json.dumps({"sample-rule": {"routes/a.tsx": {"kind": "debt", "reason": "x"}}}))
        assert exemption_problems(tmp_path / "entries", exemptions) == []

    def test_an_unknown_principle_is_reported(self, tmp_path: Path) -> None:
        (tmp_path / "entries").mkdir()
        (tmp_path / "web" / "src").mkdir(parents=True)
        exemptions = tmp_path / "web" / "ux-exemptions.json"
        exemptions.write_text(json.dumps({"ghost-rule": {}}))
        assert any("no entry" in p for p in exemption_problems(tmp_path / "entries", exemptions))

    def test_a_retired_principle_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry(status="retired", extra="**Retired:** replaced."))
        (tmp_path / "web" / "src").mkdir(parents=True)
        exemptions = tmp_path / "web" / "ux-exemptions.json"
        exemptions.write_text(json.dumps({"sample-rule": {}}))
        assert any("retired" in p for p in exemption_problems(tmp_path / "entries", exemptions))

    def test_a_missing_exempted_file_is_reported(self, tmp_path: Path) -> None:
        _write(tmp_path / "entries", "sample-rule", _entry())
        (tmp_path / "web" / "src").mkdir(parents=True)
        exemptions = tmp_path / "web" / "ux-exemptions.json"
        exemptions.write_text(json.dumps({"sample-rule": {"routes/gone.tsx": {"kind": "debt", "reason": "x"}}}))
        assert any("does not exist" in p for p in exemption_problems(tmp_path / "entries", exemptions))
