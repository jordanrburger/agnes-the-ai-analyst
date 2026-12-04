import pytest

from scripts.ci.pr_evidence import (
    MISSING,
    NO_RESULT,
    NO_REVISION,
    NOT_NEEDED,
    PRESENT,
    STALE,
    evaluate,
    load_rules,
    surfaces,
    template_placeholders,
)

RULES = load_rules()
HEAD = "c" * 40
OLDER = "b" * 40
COMMITS = [HEAD, OLDER]
TEMPLATE = (
    "## Change\n\nx\n\n## Validation\n\n"
    "For a behavior change, give the candidate revision, environment, requested scenario and observed result. "
    "Use a local run when it reproduces the relevant conditions, or a test deployment when the behavior depends on "
    "that environment. List other checks run and their results.\n"
)
CHANGELOG = {"changelog.d/x.md": "### Added\n- **Run it from the `agnes ask` command or the MCP tool.**\n"}


def found_for(paths):
    return surfaces(paths, CHANGELOG.get, RULES)


def test_surfaces_come_from_paths_and_from_the_changelog_text():
    found = found_for(["web/src/a.tsx", "app/api/mcp_http.py", "clients/ios/App/x.swift", "changelog.d/x.md"])
    assert list(found.by_path) == ["web", "MCP", "iOS app"]
    assert set(found.named) == {"CLI", "MCP"}
    assert found_for(["docs/a.md", "tests/test_a.py", "scripts/x.py", "changelog.d/x.md"]).needed is False
    assert list(found_for(["scripts/ops/agnes-compose-file.sh"]).by_path) == ["deployment"]


@pytest.mark.parametrize(
    ("body", "since", "status"),
    [
        (TEMPLATE, [], MISSING),
        ("## Validation\n\nOpened the page, it showed the list.\n", [], NO_REVISION),
        (f"## Validation\n\nOn {OLDER[:10]} the page showed the list.\n", ["web/src/a.tsx"], STALE),
        (f"## Validation\n\nOn {OLDER[:10]} the page showed the list.\n", ["docs/a.md"], PRESENT),
        (f"## Validation\n\nRan the page on {HEAD[:7]}.\n", [], NO_RESULT),
        (
            f"## Validation\n\n- On {OLDER[:10]} the endpoint returned HTTP 200.\n- Rerun pending on {HEAD[:10]}.\n",
            ["web/src/a.tsx"],
            STALE,
        ),
        (f"## How it was checked\n\n`agnes ask` on {HEAD[:12]} printed the answer.\n", [], PRESENT),
        (f"## Validation\n\n- The endpoint returned HTTP 200.\n\n  Revision: {HEAD[:10]}.\n", [], PRESENT),
        (f"## Validation\n\nCI status pending on {HEAD[:10]}.\n", [], NO_RESULT),
        (f"## Validation\n\nGET /health on {HEAD[:10]}: HTTP status 200.\n", [], PRESENT),
        (
            f"## Validation\n\n- On {OLDER[:10]} the page showed the list.\n-\n  Rerun on {HEAD[:10]}; expected: 200 OK\n",
            ["web/src/a.tsx"],
            STALE,
        ),
        (f"## Validation\n\nOn {HEAD[:10]}: expected: 200 OK. Actual: 403 Forbidden.\n", [], PRESENT),
        (
            f"## Validation\r\n\r\nOn {OLDER[:10]}, the page showed the list.\r\n\r\n Rerun pending on {HEAD[:10]}.\r\n",
            ["web/src/a.tsx"],
            STALE,
        ),
    ],
)
def test_description_is_judged_against_the_last_commit(body, since, status):
    found = found_for(["web/src/a.tsx"])
    assert evaluate(body, found, COMMITS, lambda _rev: since, RULES, template_placeholders())[0] == status


def test_no_behaviour_change_needs_no_evidence():
    assert evaluate("", found_for(["docs/a.md"]), COMMITS, lambda _rev: [], RULES)[0] == NOT_NEEDED
