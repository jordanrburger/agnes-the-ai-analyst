"""Tests for LLM table auto-documentation (#399).

The pure core (`src.table_autodoc`) is exercised with a fake extractor — no
live LLM. The CLI command is exercised end-to-end against a seeded system
DuckDB with the extractor monkeypatched, proving the repo + profile wiring.
"""

from __future__ import annotations

import typer
import pytest
from tests._cli import CliRunner

from src.table_autodoc import build_prompt, generate_description


class _FakeExtractor:
    """Stands in for connectors.llm StructuredExtractor."""

    def __init__(self, description="Synthetic test description.", error=None):
        self.description = description
        self.error = error
        self.calls = []

    def extract_json(self, *, prompt, max_tokens, json_schema, schema_name):
        self.calls.append({"prompt": prompt, "schema_name": schema_name, "max_tokens": max_tokens})
        if self.error:
            raise self.error
        return {"description": self.description}


# --------------------------------------------------------------------------- #
# Pure core
# --------------------------------------------------------------------------- #


def test_build_prompt_includes_table_columns_and_samples():
    p = build_prompt(
        "orders",
        [{"name": "id", "type": "STRING"}, {"name": "amount", "type": "NUMERIC"}],
        [{"id": "a1", "amount": "9.99"}],
        source="bigquery",
    )
    assert "orders" in p and "bigquery" in p
    assert "id (STRING)" in p and "amount (NUMERIC)" in p
    assert "9.99" in p  # sample value surfaced


def test_build_prompt_tolerates_missing_metadata():
    p = build_prompt("t", None, None)
    assert "(no column metadata)" in p and "(no sample rows)" in p


def test_generate_description_returns_model_text():
    fx = _FakeExtractor("One row per order.")
    out = generate_description(fx, "orders", [{"name": "id", "type": "STRING"}], [{"id": "x"}])
    assert out == "One row per order."
    assert fx.calls and fx.calls[0]["schema_name"] == "table_description"


def test_generate_description_strips_and_handles_empty():
    assert generate_description(_FakeExtractor("  padded.  "), "t", [], []) == "padded."
    assert generate_description(_FakeExtractor(""), "t", [], []) == ""


def test_generate_description_propagates_llm_error():
    from connectors.llm.exceptions import LLMError

    with pytest.raises(LLMError):
        generate_description(_FakeExtractor(error=LLMError("boom")), "t", [], [])


# --------------------------------------------------------------------------- #
# CLI — agnes admin autodoc-tables
# --------------------------------------------------------------------------- #


def _cli_app():
    """Throwaway Typer hosting just the command (callback prevents Typer from
    hoisting the single command and dropping the verb)."""
    app = typer.Typer()

    @app.callback()
    def _cb() -> None:
        pass

    from cli.commands.admin_autodoc import autodoc_tables

    app.command("autodoc-tables")(autodoc_tables)
    return app


@pytest.fixture
def seeded(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    from src.db import get_system_db
    from src.repositories.profiles import ProfileRepository
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    reg = TableRegistryRepository(conn)
    prof = ProfileRepository(conn)

    # A: empty description + profile -> a target.
    reg.register(id="orders", name="Orders", source_type="bigquery")
    prof.save(
        "orders",
        {
            "columns": [{"name": "id", "type": "STRING"}, {"name": "amount", "type": "NUMERIC"}],
            "sample_rows": [{"id": "a1", "amount": "9.99"}],
        },
    )
    # B: already described + profile -> must be left untouched.
    reg.register(id="users", name="Users", source_type="bigquery", description="Already described.")
    prof.save("users", {"columns": [{"name": "uid", "type": "STRING"}], "sample_rows": [{"uid": "u1"}]})
    # C: empty description, NO profile -> skipped.
    reg.register(id="events", name="Events", source_type="bigquery")
    return tmp_path


def _reg():
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    return TableRegistryRepository(get_system_db())


def test_cli_fills_empty_description_and_respects_existing(seeded, monkeypatch):
    import cli.commands.admin_autodoc as m

    monkeypatch.setattr(m, "_build_extractor", lambda: _FakeExtractor("One row per order."))
    r = CliRunner().invoke(_cli_app(), ["autodoc-tables"])
    assert r.exit_code == 0, r.output

    reg = _reg()
    assert reg.get("orders")["description"] == "One row per order."  # filled
    assert reg.get("users")["description"] == "Already described."  # not clobbered
    assert (reg.get("events")["description"] or "") == ""  # skipped (no profile)


def test_cli_dry_run_saves_nothing(seeded, monkeypatch):
    import cli.commands.admin_autodoc as m

    monkeypatch.setattr(m, "_build_extractor", lambda: _FakeExtractor("Would be saved."))
    r = CliRunner().invoke(_cli_app(), ["autodoc-tables", "--dry-run"])
    assert r.exit_code == 0, r.output
    assert "Would be saved." in r.output
    assert (_reg().get("orders")["description"] or "") == ""  # nothing persisted


def test_cli_table_filter_targets_one(seeded, monkeypatch):
    import cli.commands.admin_autodoc as m

    monkeypatch.setattr(m, "_build_extractor", lambda: _FakeExtractor("Just orders."))
    r = CliRunner().invoke(_cli_app(), ["autodoc-tables", "--table", "orders"])
    assert r.exit_code == 0, r.output
    assert _reg().get("orders")["description"] == "Just orders."


def test_cli_unknown_table_errors(seeded, monkeypatch):
    import cli.commands.admin_autodoc as m

    monkeypatch.setattr(m, "_build_extractor", lambda: _FakeExtractor())
    r = CliRunner().invoke(_cli_app(), ["autodoc-tables", "--table", "nope"])
    assert r.exit_code == 1


def test_the_description_call_names_the_table_it_documents():
    """An autodoc sweep is one call per table — the record says which."""
    from src.observability.llm_context import current_llm_context

    seen = {}

    class _RecordingExtractor(_FakeExtractor):
        def extract_json(self, **kwargs):
            seen["context"] = current_llm_context()
            return super().extract_json(**kwargs)

    generate_description(_RecordingExtractor(), "orders", None, None)

    ctx = seen["context"]
    assert (ctx.workload, ctx.purpose) == ("semantic_layer", "table_autodoc")
    assert ctx.subject_id == "orders"


def _register_materialized_bigquery() -> None:
    from src.db import get_system_db
    from src.repositories.profiles import ProfileRepository
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    TableRegistryRepository(conn).register(
        id="mat", name="Mat", source_type="bigquery", query_mode="materialized", source_query="SELECT 1"
    )
    ProfileRepository(conn).save("mat", {"columns": [{"name": "email"}], "sample_rows": [{"email": "a@example.com"}]})


@pytest.mark.parametrize(("passthrough", "described"), [(True, False), (False, True)])
def test_cli_skips_a_materialized_bigquery_table_in_passthrough(seeded, monkeypatch, passthrough, described):
    import cli.commands.admin_autodoc as m
    from tests.helpers.bigquery_mode import set_bigquery_connection_mode

    _register_materialized_bigquery()
    set_bigquery_connection_mode("passthrough" if passthrough else "service")
    monkeypatch.setattr(m, "_build_extractor", lambda: _FakeExtractor("From service rows."))

    r = CliRunner().invoke(_cli_app(), ["autodoc-tables", "--table", "mat"])

    assert r.exit_code == 0, r.output
    assert (_reg().get("mat")["description"] == "From service rows.") is described
    assert ("skip mat: BigQuery reads as each person" in r.output) is passthrough


def test_an_unresolvable_bigquery_mode_skips_only_the_bigquery_target(seeded, monkeypatch):
    import cli.commands.admin_autodoc as m
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    from src.db import get_system_db
    from src.repositories.profiles import ProfileRepository
    from src.repositories.table_registry import TableRegistryRepository

    _register_materialized_bigquery()
    conn = get_system_db()
    TableRegistryRepository(conn).register(id="kb_orders", name="KB Orders", source_type="keboola")
    ProfileRepository(conn).save("kb_orders", {"columns": [{"name": "id"}], "sample_rows": [{"id": "1"}]})

    def _unavailable(*_a, **_k):
        raise EnforcementUnresolvable("registry_unreadable")

    monkeypatch.setattr(modes, "current_snapshot", _unavailable)
    monkeypatch.setattr(m, "_build_extractor", lambda: _FakeExtractor("Described."))

    local = CliRunner().invoke(_cli_app(), ["autodoc-tables", "--table", "kb_orders"])
    bigquery = CliRunner().invoke(_cli_app(), ["autodoc-tables", "--table", "mat"])

    assert local.exit_code == 0, local.output
    assert _reg().get("kb_orders")["description"] == "Described."
    assert bigquery.exit_code == 0, bigquery.output
    assert "skip mat: BigQuery read mode is unresolvable (registry_unreadable)" in bigquery.output
    assert (_reg().get("mat")["description"] or "") == ""


def test_a_table_with_an_access_policy_is_skipped_and_its_rows_reach_no_prompt(seeded, monkeypatch):
    import cli.commands.admin_autodoc as m
    from src.db import get_system_db
    from src.repositories.profiles import ProfileRepository
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    TableRegistryRepository(conn).register(id="ruled", name="Ruled", source_type="keboola")
    TableRegistryRepository(conn).set_access_policy(
        "ruled", "SELECT * FROM ruled WHERE owner = $user_email", None, "admin@example.com"
    )
    ProfileRepository(conn).save("ruled", {"columns": [{"name": "owner"}], "sample_rows": [{"owner": "SECRET_ROW"}]})
    fake = _FakeExtractor("Described.")
    monkeypatch.setattr(m, "_build_extractor", lambda: fake)

    r = CliRunner().invoke(_cli_app(), ["autodoc-tables"])

    assert r.exit_code == 0, r.output
    assert "skip ruled: has an access policy" in r.output
    assert (_reg().get("ruled")["description"] or "") == ""
    assert _reg().get("orders")["description"] == "Described."
    assert fake.calls
    assert not any("SECRET_ROW" in call["prompt"] for call in fake.calls)
