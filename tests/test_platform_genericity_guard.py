"""Agnes ships only generic platform capabilities; everything specific to the
Power BI sync lives in the separate sync app. This guard fails when a Power BI
word appears in any tracked file (symlinks and binary files aside) outside ALLOWED_FILES / ALLOWED_LINES, or a
Microsoft-only word appears in one of the generic capability modules that the
sync app builds on. Generated files (web/src/api/schema.d.ts,
tests/snapshots/openapi.json) are never allowlisted: they fail together with
the code they are generated from."""

from __future__ import annotations

import re
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

POWER_BI_WORDS: dict[str, re.Pattern[str]] = {
    "power": re.compile(r"power\s?bi", re.IGNORECASE),
    "pbi": re.compile(r"(?<![a-z])pbi(?![a-z])|\.pbix", re.IGNORECASE),
    "owns_sync_groups": re.compile(r"owns_sync_groups"),
    "/api/sync/groups": re.compile(r"/api/sync/groups"),
    "write:sync-groups": re.compile(r"write:sync-groups"),
    "role_left_out": re.compile(r"role_left_out"),
    "model guid": re.compile(r"model GUID"),
    "rls role": re.compile(r"RLS role"),
    "api.fabric.microsoft.com": re.compile(r"api\.fabric\.microsoft\.com"),
    "getdefinition": re.compile(r"\bgetDefinition\b"),
    "scanner api": re.compile(r"Scanner API"),
}

MICROSOFT_WORDS: dict[str, re.Pattern[str]] = {
    "entra": re.compile(r"(?<![a-z])entra(?![a-z])", re.IGNORECASE),
    "microsoft": re.compile(r"microsoft", re.IGNORECASE),
    "oid": re.compile(r"(?<![A-Za-z])oid(?![A-Za-z])"),
}

GENERIC_CAPABILITY_MODULES = (
    "src/policy_required_identity.py",
    "app/api/own_groups.py",
    "src/owned_groups.py",
    "src/repositories/owned_groups_pg.py",
    "src/repositories/user_lookup_pg.py",
    "app/auth/group_write_policy.py",
    "app/auth/token_scopes.py",
    "app/api/service_problems.py",
    "app/services/service_problems.py",
    "app/services/data_app_jobs.py",
    "src/data_apps/jobs.py",
    "src/workflows/exposure.py",
)

ALLOWED_FILES: dict[str, str] = {
    "tests/test_platform_genericity_guard.py": "this guard names the words it forbids",
    "docs/power-bi-access-inventory.md": "Power BI access inventory, a Power BI feature by design",
    "scripts/pbi_access_inventory.py": "Power BI access inventory runbook script",
    "tests/test_pbi_access_inventory.py": "tests of the Power BI access inventory",
    "tests/fixtures/*": "recorded API payloads, among them a Power BI scan for the inventory",
    "src/ingest/convert.py": "names .pbix among the formats document conversion skips",
    "connectors/sharepoint/crawler.py": "names .pbix among the file types the crawler meets",
    "app/api/admin_extraction.py": "names Power BI among the formats extraction skips",
    "config/instance.yaml.example": "names .pbix in the conversion settings example",
    "app/user_docs/admin-sharepoint.md": "names .pbix among the skipped SharePoint file types",
    "tests/test_ingest_convert.py": "tests the .pbix conversion skip",
    "tests/test_sharepoint_crawler.py": "tests the .pbix crawler handling",
    "src/mcp_catalog_data.json": "third-party MCP server catalogue, Power BI is one listed server",
    "docs/adr/*": "decision records are history and keep the words of their time",
    "CHANGELOG.md": "released history",
    "migrations/versions/0517_*": "migration history: the removed sync-groups schema",
    "migrations/versions/0530_owned_groups.py": "migration history: the migration that removes it",
    "migrations/renumbered/*": "migration history: renumbering ledgers name old revision ids",
    "migrations/shipped/*": "migration history: shipped revision ledger",
    ".claude/skills/powerbi-test-tenant/*": "dev-only skill for the Power BI test tenant",
    ".codex/generated-files.txt": "dev-only checksum list, names the Power BI test tenant skill files",
    "docs/superpowers/*": "dev-only research briefs",
    "scripts/eval/corpus_helpers/vocab.py": "dev-only evaluation corpus vocabulary",
    "tests/remote/corpus/*": "dev-only evaluation corpus documents",
    ".test_durations": "generated test runtime record, names test ids",
    "app/web/static/vendor/*": "third-party minified code",
}

ALLOWED_LINES: dict[tuple[str, str], str] = {
    ("docs/README.md", "(power-bi-access-inventory.md)"): "index line of the Power BI access inventory",
    ("migrations/versions/0518_teams_threads.py", "down_revision"): "points at the 0517 revision id",
    (
        "src/policy_required_identity.py",
        '_PROVIDER_TYPE = "entra_oidc"',
    ): "pending decision on W03 required identity (Tomáš, 2026-11-11)",
    (
        "src/policy_required_identity.py",
        "<Entra tenant GUID>",
    ): "pending decision on W03 required identity (Tomáš, 2026-11-11)",
    ("app/auth/group_write_policy.py", '"system:microsoft-sync": ('): "provider table of sync origins",
    ("app/auth/group_write_policy.py", '"microsoft_managed_readonly",'): "provider table of sync origins",
    ("app/auth/group_write_policy.py", '"Microsoft Entra ID group sync",'): "provider table of sync origins",
    ("app/auth/group_write_policy.py", '"the Entra admin center",'): "provider table of sync origins",
}


def _tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True)
    paths = [path for path in out.stdout.decode().split("\0") if path]
    return [path for path in paths if (REPO / path).is_file() and not (REPO / path).is_symlink()]


def _file_allowed(path: str) -> bool:
    return any(fnmatchcase(path, pattern) for pattern in ALLOWED_FILES)


def _line_allowed(path: str, line: str) -> bool:
    return any(path == allowed and needle in line for allowed, needle in ALLOWED_LINES)


def _hits(path: str, words: dict[str, re.Pattern[str]]) -> list[str]:
    raw = (REPO / path).read_bytes()
    lowered = raw.lower()
    candidates = [word for needle, word in words.items() if needle.encode() in lowered]
    if not candidates:
        return []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return []
    return [
        f"{path}:{lineno}: {line.strip()[:160]}"
        for lineno, line in enumerate(text.splitlines(), 1)
        if any(word.search(line) for word in candidates) and not _line_allowed(path, line)
    ]


def test_no_power_bi_words_outside_the_allowlist():
    hits = [hit for path in _tracked_files() if not _file_allowed(path) for hit in _hits(path, POWER_BI_WORDS)]
    assert not hits, (
        "Power BI words in generic Agnes code. Move the Power BI specific part to the sync app, "
        "use a generic word, or add an entry with a reason to ALLOWED_FILES in this file:\n" + "\n".join(hits)
    )


def test_no_microsoft_words_in_generic_capability_modules():
    hits = [hit for path in GENERIC_CAPABILITY_MODULES for hit in _hits(path, MICROSOFT_WORDS)]
    assert not hits, (
        "Microsoft-only words in a generic capability module. Keep the module provider-neutral; "
        "a provider table entry goes to ALLOWED_LINES in this file:\n" + "\n".join(hits)
    )


def test_every_allowlist_entry_still_matches():
    tracked = _tracked_files()
    stale = [pattern for pattern in ALLOWED_FILES if not any(fnmatchcase(path, pattern) for path in tracked)]
    for path, needle in ALLOWED_LINES:
        source = REPO / path
        if not source.is_file() or needle not in source.read_text(encoding="utf-8"):
            stale.append(f"{path}: {needle}")
    stale += [path for path in GENERIC_CAPABILITY_MODULES if not (REPO / path).is_file()]
    assert not stale, "allowlist entries or module paths that match nothing, remove them:\n" + "\n".join(stale)
