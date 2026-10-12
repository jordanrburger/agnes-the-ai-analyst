"""Block 6 of #1707 — the semantic-layer CLI collapses to two groups.

Five groups that all read as "the semantic layer" (`agnes semantic-model`,
`agnes admin semantic-model`, `agnes admin semantic-source`, `agnes admin
semantic-layer`, `agnes admin data-semantics`) become two:

  * ``agnes semantic-model``  — anything any authenticated caller may do
  * ``agnes admin semantic``  — anything that needs an admin

Every old invocation was a HIDDEN alias for one release, printing a one-line
stderr notice naming the new path; the aliases are gone. This module is the
contract for the new commands and pins the removal.
"""

from __future__ import annotations

import inspect
import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


_MODEL_ROW = {
    "id": "manual/_/retail",
    "slug": "retail",
    "name": "Retail",
    "description": "Orders and revenue",
    "source": "manual",
    "source_ref": None,
    "status": "valid",
    "spec_version": "0.2.0.dev0",
    "content_hash": "abc123",
}


def _tree() -> dict:
    """`{path: typer command/group}` for the whole registered CLI tree."""
    out: dict = {}

    def walk(node, prefix):
        for g in getattr(node, "registered_groups", []):
            if not g.name:
                continue
            out[f"{prefix}{g.name}"] = g
            walk(g.typer_instance, f"{prefix}{g.name} ")
        for c in getattr(node, "registered_commands", []):
            if c.name:
                out[f"{prefix}{c.name}"] = c

    walk(app, "")
    return out


# ---------------------------------------------------------------------------
# 1. `agnes semantic-model search` — the missing non-admin listing
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 2. `agnes semantic-model show` — non-admin metadata, via the search response
# ---------------------------------------------------------------------------


class TestSemanticModelShow:
    def test_show_ignores_substring_matches_that_are_not_the_slug(self):
        other = dict(_MODEL_ROW, id="manual/_/retail-eu", slug="retail-eu")
        body = {"query": "retail", "models": [other, _MODEL_ROW], "count": 2}
        with patch("cli.commands.semantic_model.api_get", return_value=_resp(200, body)):
            result = runner.invoke(app, ["semantic-model", "show", "retail", "--json"])
        assert json.loads(result.stdout)["slug"] == "retail"

    def test_show_missing_hints_search(self):
        with patch(
            "cli.commands.semantic_model.api_get",
            return_value=_resp(200, {"query": "nope", "models": [], "count": 0}),
        ):
            result = runner.invoke(app, ["semantic-model", "show", "nope"])
        assert result.exit_code == 1
        assert "agnes semantic-model search" in result.output
        assert "cap" not in result.output

    def test_a_miss_past_the_server_cap_does_not_read_as_not_found(self):
        """`show` rides a capped substring search. "No such model" and "your
        model is past page one" are different facts and must not print the
        same sentence."""
        rows = [dict(_MODEL_ROW, id=f"m{i}", slug=f"retail-{i}") for i in range(100)]
        with patch(
            "cli.commands.semantic_model.api_get",
            return_value=_resp(200, {"query": "retail", "models": rows, "count": 100}),
        ):
            result = runner.invoke(app, ["semantic-model", "show", "retail"])
        assert result.exit_code == 1
        assert "cap" in result.output


# ---------------------------------------------------------------------------
# 3. `export` / `validate` moved to the user group (they are not admin ops)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 4. `agnes admin semantic` — one admin group replacing three
# ---------------------------------------------------------------------------


class TestAdminSemanticGroup:
    def test_admin_semantic_carries_every_promised_command(self):
        tree = _tree()
        for path in (
            "admin semantic list",
            "admin semantic show",
            "admin semantic import",
            "admin semantic delete",
            "admin semantic source add",
            "admin semantic source list",
            "admin semantic source sync",
            "admin semantic source rm",
            "admin semantic coverage",
            "admin semantic coverage tables",
            "admin semantic keboola-import",
            "admin semantic health",
            "admin semantic mute",
            "admin semantic mutes",
            "admin semantic unmute",
        ):
            assert path in tree, f"missing {path}"

    def test_source_add_help_enumerates_exactly_the_registered_adapters(self):
        """The `--adapter` help used to be a hand-maintained literal and had
        already drifted: it recommended `databricks_semantic`, which is not a
        registered adapter, so anyone who copied it got a 400. The enumeration
        is now generated from the registry; this guards both directions so it
        cannot drift again."""
        from cli.commands.admin_semantic import add_source
        from src.semantic.adapters import adapter_names

        help_text = inspect.signature(add_source).parameters["adapter"].default.help
        enumeration = help_text.split("Adapter:", 1)[1].split("(default:", 1)[0]
        advertised = {name.strip() for name in enumeration.split("|") if name.strip()}

        registered = set(adapter_names())
        assert advertised == registered, (
            f"help advertises {sorted(advertised - registered)} that are not registered; "
            f"registry has {sorted(registered - advertised)} the help omits"
        )

    def test_source_add_help_shows_the_generated_enumeration_to_the_user(self):
        """The generated string must actually reach `--help` output, not just
        live in the signature."""
        from src.semantic.adapters import adapter_names

        result = runner.invoke(app, ["admin", "semantic", "source", "add", "--help"], env={"COLUMNS": "200"})
        rendered = " ".join(result.output.split())
        for name in adapter_names():
            assert name in rendered, f"--help does not mention the registered adapter {name}"

    def test_the_two_coverage_reports_explain_which_question_they_answer(self):
        """Both reviews flagged that `coverage` and `coverage tables` read as
        the same report. The helps must name the different question AND the
        different endpoint."""
        grid = runner.invoke(app, ["admin", "semantic", "coverage", "--help"]).output
        tables = runner.invoke(app, ["admin", "semantic", "coverage", "tables", "--help"]).output
        assert "/api/admin/semantic-model/coverage" in grid
        assert "/api/admin/semantic-coverage" in tables
        assert "keboola-import" in grid or "keboola-import" in tables


# ---------------------------------------------------------------------------
# 4b. `feedback` obeys the same placement rule as everything else
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 5. The old spellings are gone
# ---------------------------------------------------------------------------


class TestRemovedAliases:
    """The one-release hidden aliases are gone: an old spelling fails the way
    any unknown command does. The old → new table lives in
    docs/semantic-layer.md and the CHANGELOG."""

    REMOVED = (
        "admin semantic-model",
        "admin semantic-source",
        "admin semantic-layer",
        "semantic-model coverage",
        "semantic-model health",
        "semantic-model mute",
        "semantic-model mutes",
        "semantic-model unmute",
        "semantic-model feedback list",
        "semantic-model feedback resolve",
    )

    def test_no_old_spelling_is_registered(self):
        tree = _tree()
        for path in self.REMOVED:
            assert path not in tree, f"{path} was removed and must not come back as an alias"


# ---------------------------------------------------------------------------
# 6. `agnes admin data-semantics` is gone outright — no alias
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 7. The stdio MCP server stops being an advertised end-user surface
# ---------------------------------------------------------------------------


def test_the_mcp_group_stays_visible_for_its_user_commands():
    """Only the SERVER is internal, not the group it happens to live in.

    `connect` / `disconnect` / `my-secret` are supported end-user commands —
    `app/api/mcp_policy.py` tells a user to run `agnes mcp my-secret set …` by
    name — so hiding the whole group would hide the remedy the server prints.
    """
    tree = _tree()
    assert "mcp" in tree
    assert tree["mcp"].hidden is not True
    for path in ("mcp connect", "mcp disconnect", "mcp my-secret", "mcp my-secret set"):
        assert path in tree, f"{path} must stay a documented user command"
        assert tree[path].hidden is not True, f"{path} must stay discoverable in --help"


def test_the_bare_invocation_is_hidden_but_still_starts_the_server():
    """Retired as a *documented surface*, not as a program: the hosted chat
    sandbox spawns `agnes mcp` per session (app/chat/runner.py) and
    `agnes global enable` wires it into Claude Code's user scope. Removing it
    would break both."""
    pytest.importorskip("mcp", reason="mcp package not installed")
    tree = _tree()
    assert "mcp serve" in tree
    assert tree["mcp serve"].hidden is True, "the server invocation stays unadvertised"

    with patch("cli.mcp.server.run") as run:
        result = runner.invoke(app, ["mcp"])
    assert result.exit_code == 0
    run.assert_called_once()
