"""Tests for ``scripts/verify_syncmap.py`` — the in-loop sync-map verifier.

The script exists to give an agent (or a human) fast, deterministic feedback on
the ``CONTRIBUTING.md`` sync-map rows that carry **no CI guard**. Rows that are
already guarded (route auth → ``tests/test_route_auth_guard.py``; repo method
parity → ``tests/db_pg/test_repo_method_parity.py``; migration ladder →
``tests/test_db_schema_version.py``) are deliberately NOT reimplemented here —
the verifier's job is to cover the gap, and the wrapping skill runs the
existing guards alongside it.

Each detector is a pure function over text/AST so it is testable without a git
repo; ``main()`` is the only part that shells out to git.
"""

from __future__ import annotations

import json
import textwrap

import pytest

from scripts.verify_syncmap import (
    BLOCKING,
    WARN,
    _is_changelog_fragment,
    check_changelog,
    check_cli_click_imports,
    check_entity_scoped_authz,
    check_label_exemptions,
    check_migration_reparented,
    check_openapi_spa_types,
    check_product_event_attrs,
    check_remote_attach,
    check_remote_suite_contracts,
    check_resource_type_registry,
    check_scope_flags,
    parse_added_lines,
    remote_suite_mentions,
    unreleased_bullets,
)

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _rules(findings) -> set[str]:
    return {f.rule for f in findings}


# ---------------------------------------------------------------------------
# unified-diff parsing
# ---------------------------------------------------------------------------


def test_parse_added_lines_maps_files_to_new_line_numbers():
    diff = textwrap.dedent(
        """\
        diff --git a/cli/commands/foo.py b/cli/commands/foo.py
        index 1111111..2222222 100644
        --- a/cli/commands/foo.py
        +++ b/cli/commands/foo.py
        @@ -10,0 +11,2 @@ def foo():
        +    remote: bool = typer.Option(False, "--remote"),
        +    limit: int = 10,
        """
    )
    added = parse_added_lines(diff)
    assert list(added) == ["cli/commands/foo.py"]
    assert added["cli/commands/foo.py"] == [
        (11, '    remote: bool = typer.Option(False, "--remote"),'),
        (12, "    limit: int = 10,"),
    ]


def test_parse_added_lines_ignores_removed_lines_and_headers():
    diff = textwrap.dedent(
        """\
        diff --git a/a.py b/a.py
        --- a/a.py
        +++ b/a.py
        @@ -1,2 +1,1 @@
        -gone = 1
         kept = 2
        """
    )
    assert parse_added_lines(diff) == {}


def test_parse_added_lines_handles_multiple_files_and_hunks():
    diff = textwrap.dedent(
        """\
        diff --git a/a.py b/a.py
        --- a/a.py
        +++ b/a.py
        @@ -1,0 +2,1 @@
        +first = 1
        diff --git a/b.py b/b.py
        --- a/b.py
        +++ b/b.py
        @@ -5,0 +6,1 @@
        +second = 2
        @@ -20,0 +30,1 @@
        +third = 3
        """
    )
    added = parse_added_lines(diff)
    assert added["a.py"] == [(2, "first = 1")]
    assert added["b.py"] == [(6, "second = 2"), (30, "third = 3")]


def test_parse_added_lines_skips_new_file_marker_of_devnull_deletes():
    """A deleted file has `+++ /dev/null` — it must not become a key."""
    diff = textwrap.dedent(
        """\
        diff --git a/gone.py b/gone.py
        --- a/gone.py
        +++ /dev/null
        @@ -1,1 +0,0 @@
        -x = 1
        """
    )
    assert parse_added_lines(diff) == {}


# ---------------------------------------------------------------------------
# ResourceType ↔ ResourceTypeSpec  (sync-map: "CI guard? NO")
# ---------------------------------------------------------------------------

_RT_CLEAN = textwrap.dedent(
    """\
    class ResourceType(StrEnum):
        TABLE = "table"
        RECIPE = "recipe"

    RESOURCE_TYPES: dict[ResourceType, ResourceTypeSpec] = {
        ResourceType.TABLE: ResourceTypeSpec(key=ResourceType.TABLE),
        ResourceType.RECIPE: ResourceTypeSpec(key=ResourceType.RECIPE),
    }
    """
)


def test_resource_type_registry_clean_source_has_no_findings():
    assert check_resource_type_registry(_RT_CLEAN) == []


def test_resource_type_registry_flags_member_missing_from_registry():
    source = _RT_CLEAN.replace(
        '    RECIPE = "recipe"',
        '    RECIPE = "recipe"\n    DASHBOARD = "dashboard"',
    )
    findings = check_resource_type_registry(source)
    assert len(findings) == 1
    assert findings[0].severity == BLOCKING
    assert "DASHBOARD" in findings[0].message
    # cites the enum member line, and points at the registry as the mirror
    assert findings[0].line == 4
    assert "RESOURCE_TYPES" in findings[0].mirror


def test_resource_type_registry_ignores_non_member_assignments():
    """Dunder/annotation noise inside the enum body must not be treated as a
    member (an enum body may legitimately carry a docstring and helpers)."""
    source = textwrap.dedent(
        """\
        class ResourceType(StrEnum):
            \"\"\"Docstring.\"\"\"

            TABLE = "table"

            def helper(self):
                return 1

        RESOURCE_TYPES: dict[ResourceType, ResourceTypeSpec] = {
            ResourceType.TABLE: ResourceTypeSpec(key=ResourceType.TABLE),
        }
        """
    )
    assert check_resource_type_registry(source) == []


def test_resource_type_registry_tolerates_absent_enum():
    """Parsing a file that does not define the enum is a no-op, not a crash."""
    assert check_resource_type_registry("x = 1\n") == []


def test_resource_type_registry_reports_every_missing_member():
    source = textwrap.dedent(
        """\
        class ResourceType(StrEnum):
            A = "a"
            B = "b"

        RESOURCE_TYPES: dict[ResourceType, ResourceTypeSpec] = {}
        """
    )
    findings = check_resource_type_registry(source)
    assert {f.message.split()[0] for f in findings} == {"ResourceType.A", "ResourceType.B"}


# ---------------------------------------------------------------------------
# CHANGELOG [Unreleased] bullet  (sync-map: "CI guard? NO")
# ---------------------------------------------------------------------------

_CL_EMPTY = textwrap.dedent(
    """\
    # Changelog

    ## [Unreleased]

    ### Added

    ### Fixed

    ## [0.1.0] - 2026-01-01

    ### Added

    - old thing
    """
)

_CL_WITH_BULLET = _CL_EMPTY.replace(
    "### Added\n\n### Fixed",
    "### Added\n\n- a new user-visible thing\n\n### Fixed",
)


def test_unreleased_bullets_extracts_only_the_unreleased_section():
    assert unreleased_bullets(_CL_EMPTY) == []
    assert unreleased_bullets(_CL_WITH_BULLET) == ["- a new user-visible thing"]


def test_unreleased_bullets_stops_at_the_next_version_heading():
    """Bullets under the previous release must never count as Unreleased."""
    assert "- old thing" not in unreleased_bullets(_CL_WITH_BULLET)


def test_changelog_flags_code_change_without_a_new_bullet():
    findings = check_changelog(
        base_changelog=_CL_EMPTY,
        head_changelog=_CL_EMPTY,
        changed_paths=["app/api/foo.py"],
        version_bumped=False,
    )
    assert len(findings) == 1
    assert findings[0].severity == BLOCKING
    assert findings[0].file == "CHANGELOG.md"


def test_changelog_passes_when_a_new_bullet_was_added():
    findings = check_changelog(
        base_changelog=_CL_EMPTY,
        head_changelog=_CL_WITH_BULLET,
        changed_paths=["app/api/foo.py"],
        version_bumped=False,
    )
    assert findings == []


_FRAG = "### Added\n- a new user-visible thing\n"


def _check_with_fragments(changed: list[str], added: dict[str, str]):
    """``changed`` = every fragment path git lists (added, modified or deleted);
    ``added`` = only the NEW files, path -> working-tree text."""
    return check_changelog(
        base_changelog=_CL_EMPTY,
        head_changelog=_CL_EMPTY,
        changed_paths=["app/api/foo.py", *changed],
        version_bumped=False,
        added_fragments=added,
    )


def test_changelog_passes_when_a_fragment_was_added():
    """The post-#2295 shape: CHANGELOG.md untouched, one NEW changelog.d/ file."""
    assert _check_with_fragments(["changelog.d/foo-endpoint.md"], {"changelog.d/foo-endpoint.md": _FRAG}) == []


def test_changelog_added_fragment_without_a_bullet_does_not_count():
    findings = _check_with_fragments(["changelog.d/empty.md"], {"changelog.d/empty.md": "### Added\n"})
    assert len(findings) == 1


def test_changelog_fragment_bullet_needs_the_marker_and_a_space():
    """Same contract as release_cut.parse_fragment: `-not a bullet` is prose. A
    local pass here for a fragment CI's format guard rejects would mislead."""
    prose = {"changelog.d/prose.md": "### Added\n-not a bullet\n*nor this\n"}
    assert len(_check_with_fragments(["changelog.d/prose.md"], prose)) == 1
    assert (
        _check_with_fragments(["changelog.d/ok.md"], {"changelog.d/ok.md": "### Added\n* star bullets are fine\n"})
        == []
    )


def test_changelog_deleted_fragment_does_not_count():
    """`git diff --name-only` lists deletions too; a deleted fragment is no entry."""
    findings = _check_with_fragments(["changelog.d/old.md"], {})
    assert len(findings) == 1
    assert "changelog.d/<slug>.md" in findings[0].message


def test_changelog_modified_fragment_does_not_count_even_when_it_grows():
    """Appending to a fragment that already exists at the base is the shared-file
    edit that recreated the CHANGELOG conflict on every merge — one file per
    PR is enforced, not just documented (changelog.d/README.md)."""
    findings = _check_with_fragments(["changelog.d/theirs.md"], {})
    assert len(findings) == 1
    assert "appending to another PR's fragment does not count" in findings[0].message


def test_changelog_fragment_path_alone_is_not_enough():
    """The path list is not evidence — only the fragment texts are."""
    findings = check_changelog(
        base_changelog=_CL_EMPTY,
        head_changelog=_CL_EMPTY,
        changed_paths=["app/api/foo.py", "changelog.d/foo-endpoint.md"],
        version_bumped=False,
    )
    assert len(findings) == 1


def test_changelog_readme_in_changelog_d_is_not_a_fragment():
    assert _is_changelog_fragment("changelog.d/foo.md") is True
    assert _is_changelog_fragment("changelog.d/README.md") is False
    assert _is_changelog_fragment("docs/changelog.d/foo.md") is False


def test_changelog_ignores_test_docs_and_tooling_only_changes():
    for path in (
        "tests/test_foo.py",
        "docs/architecture.md",
        "scripts/verify_syncmap.py",
        ".claude/skills/foo/SKILL.md",
        "README.md",
        ".github/workflows/ci.yml",
    ):
        assert (
            check_changelog(
                base_changelog=_CL_EMPTY,
                head_changelog=_CL_EMPTY,
                changed_paths=[path],
                version_bumped=False,
            )
            == []
        ), path


def test_changelog_skips_the_check_on_a_release_cut():
    """A release-cut moves [Unreleased] content under the new version, leaving
    [Unreleased] empty. That is the one legitimate 'code changed, no new
    Unreleased bullet' shape — detected via the pyproject version bump."""
    findings = check_changelog(
        base_changelog=_CL_WITH_BULLET,
        head_changelog=_CL_EMPTY,
        changed_paths=["app/api/foo.py", "pyproject.toml"],
        version_bumped=True,
    )
    assert findings == []


def test_changelog_flags_a_reordered_but_unchanged_bullet_set():
    """Re-indenting or reordering existing bullets is not a new bullet."""
    reordered = _CL_WITH_BULLET.replace("- a new user-visible thing", "-   a new user-visible thing")
    findings = check_changelog(
        base_changelog=_CL_WITH_BULLET,
        head_changelog=reordered,
        changed_paths=["src/db.py"],
        version_bumped=False,
    )
    assert len(findings) == 1


# ---------------------------------------------------------------------------
# command-UX: no NEW boolean scope flag  (sync-map: "CI guard? NO")
# ---------------------------------------------------------------------------


def _cli_source(params: str) -> str:
    return f"import typer\n\n\ndef cmd(\n{params}\n):\n    pass\n"


def _added_for(source: str, path: str = "cli/commands/foo.py") -> dict:
    """Treat every line of `source` as added (a brand-new command module)."""
    return {path: list(enumerate(source.splitlines(), start=1))}


def test_scope_flags_rejects_a_new_boolean_scope_flag():
    src = _cli_source('    server: bool = typer.Option(False, "--server", help="run"),')
    findings = check_scope_flags(_added_for(src), {"cli/commands/foo.py": src})
    assert len(findings) == 1
    assert findings[0].severity == BLOCKING
    assert findings[0].line == 5
    assert "--scope" in findings[0].message


def test_scope_flags_rejects_new_remote_and_local_aliases():
    """`--remote`/`--local` are FROZEN aliases on the two commands that already
    have them — a NEW command may not add one."""
    for flag in ("--remote", "--local"):
        src = _cli_source(f'    x: bool = typer.Option(False, "{flag}"),')
        assert len(check_scope_flags(_added_for(src), {"cli/commands/foo.py": src})) == 1, flag


def test_scope_flags_catches_the_multi_line_typer_style():
    """The repo's dominant style wraps typer.Option across lines, so the `bool`
    annotation and the flag literal land on DIFFERENT lines (see
    cli/commands/search.py:27, cli/commands/snapshot.py:199). A line-by-line
    substring match passes these silently — the exact shape that must block."""
    src = _cli_source(
        "    local: bool = typer.Option(\n"
        "        False,\n"
        '        "--local",\n'
        '        help="Shorthand for --scope local",\n'
        "    ),"
    )
    findings = check_scope_flags(_added_for(src), {"cli/commands/foo.py": src})
    assert len(findings) == 1
    assert findings[0].severity == BLOCKING
    # cites the parameter, not the buried flag literal
    assert findings[0].line == 5


def test_scope_flags_catches_flag_on_a_continuation_line():
    src = _cli_source('    expired: bool = typer.Option(\n        False, "--server",\n    ),')
    assert len(check_scope_flags(_added_for(src), {"cli/commands/foo.py": src})) == 1


def test_scope_flags_allows_the_scope_option_itself():
    src = _cli_source('    scope: str = typer.Option("auto", "--scope", help="auto|local"),')
    assert check_scope_flags(_added_for(src), {"cli/commands/foo.py": src}) == []


def test_scope_flags_allows_a_non_boolean_option_named_remote():
    """The rule bans a boolean *scope* flag, not the substring 'remote'."""
    src = _cli_source(
        "\n".join(
            [
                '    remote_url: str = typer.Option(None, "--remote-url"),',
                '    limit: int = typer.Option(10, "--limit"),',
            ]
        )
    )
    assert check_scope_flags(_added_for(src), {"cli/commands/foo.py": src}) == []


def test_scope_flags_handles_optional_bool_annotations():
    src = _cli_source('    remote: bool | None = typer.Option(None, "--remote"),')
    assert len(check_scope_flags(_added_for(src), {"cli/commands/foo.py": src})) == 1


def test_scope_flags_only_inspects_cli_command_modules():
    src = _cli_source('    remote: bool = typer.Option(False, "--remote"),')
    assert check_scope_flags(_added_for(src, "app/api/foo.py"), {"app/api/foo.py": src}) == []


def test_scope_flags_ignores_untouched_parameters():
    """Diff-scoped: an existing frozen alias must not be re-reported just
    because some other line in the file changed."""
    src = _cli_source('    remote: bool = typer.Option(False, "--remote"),')
    added = {"cli/commands/foo.py": [(7, "    pass")]}
    assert check_scope_flags(added, {"cli/commands/foo.py": src}) == []


def test_scope_flags_ignores_unparseable_sources():
    added = {"cli/commands/foo.py": [(1, "x")]}
    assert check_scope_flags(added, {"cli/commands/foo.py": "def (:\n"}) == []


def test_scope_flags_live_cli_commands_are_clean():
    """Frozen aliases already in cli/commands/ must not trip the guard when
    their lines are not part of the diff."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for name in ("search.py", "snapshot.py", "query.py", "explore.py"):
        path = root / "cli" / "commands" / name
        if not path.is_file():
            continue
        rel = f"cli/commands/{name}"
        assert check_scope_flags({rel: [(1, "import typer")]}, {rel: path.read_text()}) == [], name


# ---------------------------------------------------------------------------
# query_mode='remote' ⇒ _remote_attach  (sync-map: "CI guard? NO")
# ---------------------------------------------------------------------------


def test_remote_attach_flags_remote_query_mode_without_the_table(tmp_path):
    conn = tmp_path / "connectors" / "acme"
    conn.mkdir(parents=True)
    (conn / "extractor.py").write_text("query_mode = 'remote'\n")
    added = {"connectors/acme/extractor.py": [(4, "    query_mode = 'remote'")]}
    findings = check_remote_attach(added, repo_root=tmp_path)
    assert len(findings) == 1
    assert findings[0].severity == BLOCKING
    assert "_remote_attach" in findings[0].message


def test_remote_attach_satisfied_by_a_sibling_module_in_the_connector(tmp_path):
    conn = tmp_path / "connectors" / "acme"
    conn.mkdir(parents=True)
    (conn / "extractor.py").write_text("query_mode = 'remote'\n")
    (conn / "extract_init.py").write_text("CREATE TABLE _remote_attach (...)\n")
    added = {"connectors/acme/extractor.py": [(4, "    query_mode = 'remote'")]}
    assert check_remote_attach(added, repo_root=tmp_path) == []


def test_remote_attach_ignores_local_query_modes(tmp_path):
    conn = tmp_path / "connectors" / "acme"
    conn.mkdir(parents=True)
    (conn / "extractor.py").write_text("query_mode = 'local'\n")
    added = {"connectors/acme/extractor.py": [(4, "    query_mode = 'local'")]}
    assert check_remote_attach(added, repo_root=tmp_path) == []


def test_remote_attach_ignores_files_outside_connectors(tmp_path):
    added = {"src/orchestrator.py": [(4, "query_mode = 'remote'")]}
    assert check_remote_attach(added, repo_root=tmp_path) == []


# ---------------------------------------------------------------------------
# entity-scoped endpoint authz  (WARN — complements test_route_auth_guard.py,
# which proves a route has *some* auth but cannot judge authz depth)
# ---------------------------------------------------------------------------

_AUTHN_ONLY = textwrap.dedent(
    """\
    @router.get("/{slug}")
    async def get_thing(slug: str, user: dict = Depends(get_current_user)):
        return {"slug": slug}
    """
)


# ---------------------------------------------------------------------------
# check: OpenAPI snapshot ↔ generated SPA API types
# ---------------------------------------------------------------------------


def _snapshot(*, version: str = "0.1", schema: str = "string", **extra: object) -> str:
    return json.dumps(
        {
            "openapi": "3.1.0",
            "info": {"title": "Agnes", "version": version},
            "paths": {"/api/thing": {"get": {"responses": {}}}},
            "components": {"schemas": {"Thing": {"type": schema}}},
            **extra,
        }
    )


def test_openapi_snapshot_without_regenerated_spa_types_is_blocking():
    findings = check_openapi_spa_types(
        ["app/api/chat.py", "tests/snapshots/openapi.json"],
        _snapshot(),
        _snapshot(schema="integer"),
    )
    assert len(findings) == 1
    assert findings[0].severity == BLOCKING
    assert findings[0].mirror == "web/src/api/schema.d.ts"
    assert "gen:api" in findings[0].message


def test_openapi_snapshot_with_regenerated_spa_types_is_clean():
    assert (
        check_openapi_spa_types(
            ["app/api/chat.py", "tests/snapshots/openapi.json", "web/src/api/schema.d.ts"],
            _snapshot(),
            _snapshot(schema="integer"),
        )
        == []
    )


def test_spa_types_regenerated_alone_is_clean():
    """A regeneration catching up with an earlier snapshot change is the fix, not a finding."""
    assert check_openapi_spa_types(["web/src/api/schema.d.ts"], "", "") == []


def test_openapi_check_ignores_a_diff_touching_neither():
    assert check_openapi_spa_types(["app/api/chat.py"], "", "") == []


def test_openapi_metadata_only_refresh_needs_no_regeneration():
    """`openapi-typescript` reads `paths` and `components`; a version bump moves
    neither, so demanding a regenerated file would be a finding no command clears."""
    assert (
        check_openapi_spa_types(
            ["tests/snapshots/openapi.json"],
            _snapshot(version="0.1"),
            _snapshot(version="0.2"),
        )
        == []
    )


def _agent_snapshot(field_type: str, *, title: str = "Agent", closed: bool = False) -> str:
    agent = {"title": title, "type": "object", "properties": {"scope": {"type": field_type}}}
    if closed:
        agent["additionalProperties"] = False
    body = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Agent"}}}}
    operation = {"requestBody": body, "responses": {}}
    plain = {"responses": {}}
    return json.dumps(
        {
            "openapi": "3.1.0",
            "paths": {
                "/api/v1/agents": {"get": operation},
                "/api/v1/agents/{agent_id}": {"get": plain},
                "/api/v1/agents/{agent_id}/execution-profile": {"put": operation},
                "/api/v1/jobs/{job_id}": {"get": operation},
                "/api/v1/jobs/templates": {"get": plain},
            },
            "components": {"schemas": {"Agent": agent}},
        }
    )


def _remote_sources() -> dict[str, str]:
    return {
        "tests/remote/test_content_agents.py": textwrap.dedent(
            """
            owner.put(f"/api/v1/agents/{agent['id']}/execution-profile", json={})
            owner.get("/api/v1/jobs/0b7f6a52-5b0e-4f0e-9a51-0d6a1c3e9f10")
            owner.get("/api/v1/jobs/templates")
            """
        )
    }


def test_changed_contract_the_remote_suite_mentions_warns_until_the_suite_moves():
    changed = ["app/api/agents.py", "tests/snapshots/openapi.json"]
    findings = check_remote_suite_contracts(
        changed, _agent_snapshot("string"), _agent_snapshot("array"), _remote_sources
    )
    assert [f.severity for f in findings] == [WARN]
    message = findings[0].message
    assert "PUT /api/v1/agents/{agent_id}/execution-profile (tests/remote/test_content_agents.py)" in message
    assert "GET /api/v1/jobs/{job_id} (tests/remote/test_content_agents.py)" in message
    assert "GET /api/v1/agents " not in message
    with_suite = [*changed, "tests/remote/test_content_agents.py"]
    assert (
        check_remote_suite_contracts(with_suite, _agent_snapshot("string"), _agent_snapshot("array"), _remote_sources)
        == []
    )
    assert (
        check_remote_suite_contracts(
            changed, _agent_snapshot("string"), _agent_snapshot("string", title="Renamed"), _remote_sources
        )
        == []
    )
    closed = check_remote_suite_contracts(
        changed, _agent_snapshot("string"), _agent_snapshot("string", closed=True), _remote_sources
    )
    assert [f.severity for f in closed] == [WARN]


def test_remote_suite_mentions_match_each_path_to_its_best_template():
    templates = {
        "/api/v1/jobs/{job_id}",
        "/api/v1/jobs/templates",
        "/api/semantic-models/{slug}.yaml",
        "/cli/wheel/{name}",
        "/api/issues/mine",
    }
    sources = {
        "tests/remote/a.py": 'get("/api/v1/jobs/0b7f6a52-5b0e-4f0e-9a51-0d6a1c3e9f10")',
        "tests/remote/b.py": 'get("/api/v1/jobs/templates")',
        "tests/remote/c.py": 'get("/api/semantic-models/no-extension")',
        "tests/remote/d.py": 'get(f"{base_url}/cli/wheel/{name}")',
        "tests/remote/e.py": 'ISSUES = "/api/issues"\nget(f"{ISSUES}/mine")',
    }
    assert remote_suite_mentions(sources, templates) == {
        "/api/v1/jobs/{job_id}": ["tests/remote/a.py"],
        "/api/v1/jobs/templates": ["tests/remote/b.py"],
        "/cli/wheel/{name}": ["tests/remote/d.py"],
        "/api/issues/mine": ["tests/remote/e.py"],
    }


def _bounded_snapshot(**bounds: object) -> str:
    param = {"name": "offset", "in": "query", "schema": {"type": "integer", "default": 0, **bounds}}
    return json.dumps({"openapi": "3.1.0", "paths": {"/api/thing": {"get": {"parameters": [param]}}}})


def test_openapi_bound_only_refresh_needs_no_regeneration():
    assert (
        check_openapi_spa_types(
            ["tests/snapshots/openapi.json"], _bounded_snapshot(), _bounded_snapshot(minimum=0, maximum=9)
        )
        == []
    )


def _closed_snapshot(**closed: object) -> str:
    return _snapshot(components={"schemas": {"Thing": {"type": "object", "properties": {}, **closed}}})


def test_openapi_closed_object_refresh_needs_no_regeneration():
    assert (
        check_openapi_spa_types(
            ["tests/snapshots/openapi.json"], _closed_snapshot(), _closed_snapshot(additionalProperties=False)
        )
        == []
    )


def test_openapi_open_object_refresh_still_needs_regeneration():
    assert check_openapi_spa_types(
        ["tests/snapshots/openapi.json"], _closed_snapshot(), _closed_snapshot(additionalProperties=True)
    )


def test_openapi_closed_enum_refresh_still_needs_regeneration():
    def enum(**closed: object) -> str:
        return _snapshot(components={"schemas": {"Kind": {"type": "string", "enum": ["a", "b"], **closed}}})

    assert check_openapi_spa_types(["tests/snapshots/openapi.json"], enum(), enum(additionalProperties=False))


def _described_snapshot(description: str) -> str:
    schema = {"type": "object", "properties": {"flag": {"type": "boolean", "description": description}}}
    return _snapshot(components={"schemas": {"Thing": schema}})


def test_openapi_description_only_refresh_needs_no_regeneration():
    assert (
        check_openapi_spa_types(
            ["tests/snapshots/openapi.json"], _described_snapshot("before"), _described_snapshot("after")
        )
        == []
    )


def test_openapi_description_of_a_property_named_like_a_keyword_needs_no_regeneration():
    def described(description: str) -> str:
        field = {"type": "string", "description": description}
        schema = {"type": "object", "properties": {"default": field, "title": dict(field)}}
        return _snapshot(components={"schemas": {"Prompt": schema}})

    assert check_openapi_spa_types(["tests/snapshots/openapi.json"], described("before"), described("after")) == []


def test_openapi_discriminator_mapping_keyed_title_still_blocks():
    def mapped(target: str) -> str:
        union = {"oneOf": [], "discriminator": {"propertyName": "kind", "mapping": {"title": target}}}
        return _snapshot(components={"schemas": {"Thing": union}})

    findings = check_openapi_spa_types(
        ["tests/snapshots/openapi.json"], mapped("#/components/schemas/A"), mapped("#/components/schemas/B")
    )
    assert len(findings) == 1


@pytest.mark.parametrize(("name", "field_type"), [("maximum", "integer"), ("description", "string")])
def test_openapi_property_named_like_a_bound_still_blocks(name: str, field_type: str):
    before = _snapshot(components={"schemas": {"Range": {"type": "object", "properties": {}}}})
    after = _snapshot(components={"schemas": {"Range": {"type": "object", "properties": {name: {"type": field_type}}}}})
    assert len(check_openapi_spa_types(["tests/snapshots/openapi.json"], before, after)) == 1


@pytest.mark.parametrize("section", ["webhooks", "$defs"])
def test_openapi_section_outside_paths_and_components_still_blocks(section: str):
    """`openapi-typescript` emits a declaration for these too, so a snapshot that
    grows one has regenerated types to commit even though `paths` never moved."""
    findings = check_openapi_spa_types(
        ["tests/snapshots/openapi.json"],
        _snapshot(),
        _snapshot(**{section: {"thingHappened": {"post": {"responses": {}}}}}),
    )
    assert len(findings) == 1
    assert findings[0].severity == BLOCKING


@pytest.mark.parametrize("section", ["servers", "tags", "externalDocs", "security"])
def test_openapi_sections_the_generator_ignores_need_no_regeneration(section: str):
    assert check_openapi_spa_types(["tests/snapshots/openapi.json"], _snapshot(), _snapshot(**{section: []})) == []


@pytest.mark.parametrize("before", ["", "{ truncated", "[]"])
def test_openapi_unreadable_previous_snapshot_still_blocks(before: str):
    """Fail closed: unable to prove the refresh was metadata-only is not proof it was."""
    findings = check_openapi_spa_types(["tests/snapshots/openapi.json"], before, _snapshot(schema="integer"))
    assert len(findings) == 1
    assert findings[0].severity == BLOCKING


def test_entity_scoped_authz_warns_on_authn_only_parameterised_route():
    added = {"app/api/things.py": [(1, '@router.get("/{slug}")')]}
    findings = check_entity_scoped_authz(added, {"app/api/things.py": _AUTHN_ONLY})
    assert len(findings) == 1
    assert findings[0].severity == WARN
    assert "require_resource_access" in findings[0].message


def test_entity_scoped_authz_quiet_when_require_resource_access_present():
    source = _AUTHN_ONLY.replace(
        "Depends(get_current_user)",
        'Depends(require_resource_access(ResourceType.THING, "{slug}"))',
    )
    added = {"app/api/things.py": [(1, '@router.get("/{slug}")')]}
    assert check_entity_scoped_authz(added, {"app/api/things.py": source}) == []


def test_entity_scoped_authz_quiet_when_the_decorator_carries_the_dependency():
    source = textwrap.dedent(
        """\
        @router.get(
            "/{slug}",
            dependencies=[Depends(require_resource_access(ResourceType.THING, "default"))],
        )
        async def get_thing(slug: str, user: dict = Depends(get_current_user)):
            return {}
        """
    )
    added = {"app/api/things.py": [(1, "@router.get(")]}
    assert check_entity_scoped_authz(added, {"app/api/things.py": source}) == []


def test_entity_scoped_authz_quiet_when_require_admin_present():
    source = _AUTHN_ONLY.replace("Depends(get_current_user)", "Depends(require_admin)")
    added = {"app/api/things.py": [(1, '@router.get("/{slug}")')]}
    assert check_entity_scoped_authz(added, {"app/api/things.py": source}) == []


def test_entity_scoped_authz_quiet_on_collection_routes_without_a_path_param():
    source = textwrap.dedent(
        """\
        @router.get("")
        async def list_things(user: dict = Depends(get_current_user)):
            return []
        """
    )
    added = {"app/api/things.py": [(1, '@router.get("")')]}
    assert check_entity_scoped_authz(added, {"app/api/things.py": source}) == []


def test_entity_scoped_authz_quiet_when_body_calls_an_authorization_helper():
    """Several handlers authorize inside the body rather than via Depends —
    that is a legitimate shape and must not produce noise."""
    source = textwrap.dedent(
        """\
        @router.get("/{slug}")
        async def get_thing(slug: str, user: dict = Depends(get_current_user)):
            require_resource_access(ResourceType.THING, slug)
            return {}
        """
    )
    added = {"app/api/things.py": [(1, '@router.get("/{slug}")')]}
    assert check_entity_scoped_authz(added, {"app/api/things.py": source}) == []


def test_entity_scoped_authz_ignores_unparseable_sources():
    added = {"app/api/things.py": [(1, '@router.get("/{slug}")')]}
    assert check_entity_scoped_authz(added, {"app/api/things.py": "def (:\n"}) == []


# ---------------------------------------------------------------------------
# meta: the live repo satisfies the full-sweep invariants
# ---------------------------------------------------------------------------


def test_live_resource_types_module_is_clean():
    """Full sweep (not diff-scoped): every ResourceType member is registered."""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "resource_types.py").read_text()
    findings = check_resource_type_registry(src)
    assert findings == [], [f.message for f in findings]


@pytest.mark.parametrize("module", ["scripts.verify_syncmap"])
def test_script_is_importable_without_optional_deps(module):
    """The verifier runs in the edit loop before any venv work — it must import
    with nothing but the stdlib."""
    import importlib
    import sys

    mod = importlib.import_module(module)
    third_party = {name.split(".")[0] for name in getattr(mod, "__annotations__", {})}
    assert "typer" not in third_party
    assert sys.modules[module] is mod


def _added_all(source: str) -> list[tuple[int, str]]:
    return [(i + 1, line) for i, line in enumerate(source.split("\n"))]


def _read_guard(path: str, source: str, *, numstat: str = "", sp_models: str | None = None):
    from scripts.verify_syncmap import check_sharepoint_read_guards

    return check_sharepoint_read_guards({path: _added_all(source)}, {path: source}, numstat, sp_models)


SP_MODELS = 'class Dep(Base):\n    __tablename__ = "sp_content_dependencies"\n\nclass Other(Base):\n    __tablename__ = "users"\n'


@pytest.mark.parametrize(
    "sql",
    [
        'q = "SELECT * FROM corpus_files WHERE id = 1"',
        'q = ("SELECT 1 "\n     "FROM "\n     "corpus_chunks c")',
        'q = """\n  SELECT 1\n  JOIN\n   claims c ON c.id = 1\n"""',
        "rows = s.execute(select(CorpusFile)).all()",
    ],
)
def test_read_guard_flags_knowledge_table_reads(sql):
    findings = _read_guard("app/api/new_surface.py", sql)
    assert [f.severity for f in findings] == [BLOCKING]
    assert "ReadScope" in findings[0].message


@pytest.mark.parametrize(
    "path",
    ["src/sharepoint_access/scope.py", "migrations/versions/0001_x.py", "tests/test_x.py"],
)
def test_read_guard_allows_paved_and_exempt_paths(path):
    assert _read_guard(path, 'q = "SELECT 1 FROM claims"') == []


def test_read_guard_allows_registered_function_only():
    path = "src/repositories/sharepoint_collection_consolidation_pg.py"
    source = (
        "class SharePointCollectionConsolidationPgRepository:\n"
        "    def preview(self):\n"
        '        return "SELECT 1 FROM claims"\n'
        "    def other(self):\n"
        '        return "SELECT 1 FROM claims"\n'
    )
    findings = _read_guard(path, source)
    assert [f.line for f in findings] == [5]


def test_read_guard_flags_only_added_lines():
    from scripts.verify_syncmap import check_sharepoint_read_guards

    source = 'a = "SELECT 1 FROM claims"\nb = 2\n'
    assert check_sharepoint_read_guards({"app/x.py": [(2, "b = 2")]}, {"app/x.py": source}, "", None) == []


def test_read_guard_switch_name_outside_read_model():
    assert _read_guard("app/api/x.py", 'v = get_value("sharepoint", "read_model")')
    assert _read_guard("app/switches.py", 'Switch(name="sharepoint_read_model")') == []


def test_read_guard_sp_tables_come_from_models_file():
    source = 'q = "SELECT 1 FROM sp_content_dependencies"'
    assert [f.severity for f in _read_guard("app/api/x.py", source, sp_models=SP_MODELS)] == [BLOCKING]
    assert _read_guard("src/sharepoint_access/dependencies.py", source, sp_models=SP_MODELS) == []
    assert _read_guard("app/api/x.py", source, sp_models=None) == []
    assert _read_guard("app/api/x.py", 'q = "SELECT 1 FROM users"', sp_models=SP_MODELS) == []


def test_read_guard_frozen_files_may_not_grow():
    grew = "5\t1\tconnectors/sharepoint/crawler.py\n"
    shrank = "1\t5\tconnectors/sharepoint/crawler.py\n"
    other = "50\t1\tapp/api/other.py\n"
    assert [f.severity for f in _read_guard("x.py", "", numstat=grew)] == [BLOCKING]
    assert _read_guard("x.py", "", numstat=shrank + other) == []


def _labels_with(exempt: str | None, *, prefix: str = '"feedback-"', pattern: bool = True) -> str:
    lines = ["prefixes:", f"  - prefix: {prefix}"]
    if pattern:
        lines.append('    name_pattern: "^feedback-[a-z]{3}[0-9]{2}$"')
    if exempt is not None:
        lines.append(f"    predates_pattern: {exempt}")
    lines += ['  - prefix: "sr:"', "labels:"]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize(
    ("base", "head", "blocked"),
    [
        (
            _labels_with('{"feedback-jun26": "aa"}'),
            _labels_with('{"feedback-jun26": "aa", "feedback-oct26": "bb"}'),
            True,
        ),
        (_labels_with('{"feedback-jun26": "aa"}'), _labels_with('{"feedback-jun26": "cc"}'), True),
        (_labels_with('{"feedback-jun26": "aa"}'), _labels_with('["feedback-jun26"]'), True),
        (_labels_with(None), _labels_with('{"feedback-oct26": "bb"}'), True),
        (
            _labels_with('{"feedback-jun26": "aa"}'),
            _labels_with('{"feedback-jun26": "aa", "feedback-oct26": "bb"}', prefix="'feedback-'"),
            True,
        ),
        (
            _labels_with('{"feedback-jun26": "aa", "feedback-jul24": "bb"}'),
            _labels_with('{"feedback-jun26": "aa"}'),
            False,
        ),
        (_labels_with(None, pattern=False), _labels_with('{"feedback-jun26": "aa"}'), False),
    ],
    ids=[
        "new-exemption",
        "changed-description",
        "not-a-mapping",
        "added-after-the-pattern",
        "single-quoted-prefix",
        "shrinks",
        "introduced-with-the-pattern",
    ],
)
def test_label_exemptions_only_shrink(base: str, head: str, blocked: bool):
    findings = check_label_exemptions(base, head)
    assert bool(findings) == blocked
    assert all(f.severity == BLOCKING and f.rule == "label-pattern-exemptions-only-shrink" for f in findings)


_ATTR_SCHEMA = 'ATTR_KEYS = frozenset({"outcome", "model"})\n'


def test_product_event_attrs_rejects_a_key_outside_the_closed_list():
    src = (
        "from src.product_events.emit import record\n\n"
        'record("chat.answer_ended", attrs={"outcome": "x", "prompt": "y"})\n'
    )
    findings = check_product_event_attrs(_added_for(src, "app/api/foo.py"), {"app/api/foo.py": src}, _ATTR_SCHEMA)
    assert [(f.line, f.severity) for f in findings] == [(3, BLOCKING)]
    assert "prompt" in findings[0].message


def test_product_event_attrs_ignores_known_keys_dynamic_dicts_tests_and_untouched_lines():
    src = textwrap.dedent(
        """\
        record("a", attrs={"outcome": "x", "model": None})
        record("b", attrs=extra)
        record("c", attrs={**extra})
        emit.record("d", attrs={"prompt": 1})
        """
    )
    path = "app/api/foo.py"
    assert check_product_event_attrs({path: [(1, ""), (2, ""), (3, "")]}, {path: src}, _ATTR_SCHEMA) == []
    assert check_product_event_attrs(_added_for(src, "tests/t.py"), {"tests/t.py": src}, _ATTR_SCHEMA) == []
    assert len(check_product_event_attrs(_added_for(src, path), {path: src}, _ATTR_SCHEMA)) == 1
    unreadable = check_product_event_attrs(_added_for(src, path), {path: src}, "ATTR_KEYS = build()\n")
    assert unreadable and {f.severity for f in unreadable} == {BLOCKING}


def test_cli_click_import_is_blocking_in_every_form():
    src = textwrap.dedent(
        """\
        import click
        import click.exceptions
        from click import Choice
        from click.exceptions import Exit
        import os, click
        """
    )
    findings = check_cli_click_imports(_added_for(src), {"cli/commands/foo.py": src})
    assert [f.line for f in findings] == [1, 2, 3, 4, 5]
    assert {f.severity for f in findings} == {BLOCKING}
    assert "typer.Exit" in findings[0].message


def test_cli_click_import_ignores_typer_click_other_paths_and_untouched_lines():
    src = "from typer import _click\nfrom typer._click import Choice\nimport clicker\n# import click\n"
    assert check_cli_click_imports(_added_for(src), {"cli/commands/foo.py": src}) == []
    legacy = "import click\nimport typer\n"
    path = "cli/commands/foo.py"
    assert check_cli_click_imports({path: [(2, "import typer")]}, {path: legacy}) == []
    outside = "scripts/cli_help_lint.py"
    assert check_cli_click_imports(_added_for(legacy, outside), {outside: legacy}) == []


def _revision(revision: str, down: str) -> str:
    return f'revision: str = "{revision}"\ndown_revision: str | None = {down}\n'


@pytest.mark.parametrize(
    ("revision", "new_parents", "blocked"),
    [
        ("f", '"sibling"', True),
        ("f", '("p", "sibling")', True),
        ("f", '"r"', False),
        ("c", '("p", "f")', False),
        ("new_in_this_change", '"sibling"', False),
    ],
)
def test_a_revision_on_the_base_never_gains_a_parent(revision, new_parents, blocked):
    base = [
        _revision(name, down)
        for name, down in (("r", "None"), ("p", '"r"'), ("f", '"p"'), ("c", '"f"'), ("sibling", '"r"'))
    ]
    findings = check_migration_reparented(
        base, {f"migrations/versions/{revision}.py": _revision(revision, new_parents)}
    )
    assert _rules(findings) == ({"migration-reparented"} if blocked else set())
