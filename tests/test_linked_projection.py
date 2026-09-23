"""Unit tests for the linked-app projection reconciler + Keboola adapter.

Hermetic: drives a DuckDB `DataAppsRepository` on a temp system db (no live
Keboola MCP), injected into `project(repo=...)`.
"""

from __future__ import annotations

import duckdb
import pytest

from src.data_apps import keboola_adapter as adapter
from src.data_apps.linked_projection import project


@pytest.fixture
def repo(tmp_path):
    from src.db import _ensure_schema
    from src.repositories.data_apps import DataAppsRepository

    conn = duckdb.connect(str(tmp_path / "sys.duckdb"))
    _ensure_schema(conn)
    yield DataAppsRepository(conn)
    conn.close()


def _rec(app_id, name="N", desc="", url="https://example.com/x"):
    return adapter.LinkedAppRecord(external_app_id=app_id, name=name, description=desc, external_url=url)


def test_map_row_tolerates_column_variants():
    rec = adapter.map_row({"id": "123", "name": "Sales", "url": "https://example.com/s", "description": "d"})
    assert rec.external_app_id == "123"
    assert rec.name == "Sales"
    assert rec.external_url == "https://example.com/s"
    assert rec.description == "d"


def test_slug_is_deterministic_and_unique_across_connections():
    a = adapter.slug_for("conn1", "42")
    assert a == adapter.slug_for("conn1", "42")  # deterministic
    assert a != adapter.slug_for("conn2", "42")  # same app id, different connection


def test_project_create_then_reconcile_hides_missing(repo):
    r1 = project("conn1", [_rec("a1", "A1"), _rec("a2", "A2")], repo=repo)
    assert (r1.created, r1.updated, r1.hidden) == (2, 0, 0)
    assert {x["slug"] for x in repo.list_linked()} == {
        adapter.slug_for("conn1", "a1"),
        adapter.slug_for("conn1", "a2"),
    }

    # second round: a2 gone → hidden; a1 updated; a different connection untouched
    project("conn2", [_rec("b1", "B1")], repo=repo)
    r2 = project("conn1", [_rec("a1", "A1 renamed")], repo=repo)
    assert (r2.created, r2.updated, r2.hidden) == (0, 1, 1)
    active = {x["slug"] for x in repo.list_linked()}
    assert adapter.slug_for("conn1", "a2") not in active  # hidden
    assert adapter.slug_for("conn2", "b1") in active  # other connection kept


def test_project_preserves_description_override(repo):
    project("c", [_rec("a", "A", desc="synced")], repo=repo)
    slug = adapter.slug_for("c", "a")
    repo.set_description_override(slug, "admin desc")

    project("c", [_rec("a", "A", desc="synced-2")], repo=repo)  # re-sync
    row = repo.get_by_slug(slug)
    assert row["description"] == "synced-2"
    assert repo.effective_description(row) == "admin desc"


def _seed_extract(path, rows):
    """Write a keboola_data_apps table into an extract.duckdb file."""
    c = duckdb.connect(str(path))
    c.execute("CREATE TABLE keboola_data_apps (id VARCHAR, name VARCHAR, description VARCHAR, url VARCHAR)")
    for r in rows:
        c.execute(
            "INSERT INTO keboola_data_apps VALUES (?, ?, ?, ?)",
            [r["id"], r["name"], r.get("description", ""), r["url"]],
        )
    c.close()


def test_project_from_extract_creates_linked(tmp_path, repo):
    from src.data_apps.linked_projection import project_from_extract

    path = tmp_path / "extract.duckdb"
    _seed_extract(
        path,
        [
            {"id": "10", "name": "Sales", "url": "https://example.com/10"},
            {"id": "11", "name": "Ops", "url": "https://example.com/11"},
        ],
    )
    res = project_from_extract("srcX", str(path), repo=repo)
    assert res is not None and (res.created, res.hidden) == (2, 0)
    assert {r["name"] for r in repo.list_linked()} == {"Sales", "Ops"}


def test_project_from_extract_skips_rows_without_url(tmp_path, repo):
    from src.data_apps.linked_projection import project_from_extract

    path = tmp_path / "extract.duckdb"
    _seed_extract(
        path,
        [
            {"id": "10", "name": "Sales", "url": "https://example.com/10"},
            {"id": "11", "name": "NoUrl", "url": ""},
        ],
    )
    res = project_from_extract("srcX", str(path), repo=repo)
    assert res is not None and res.created == 1
    assert {r["name"] for r in repo.list_linked()} == {"Sales"}


def test_project_from_extract_noop_without_table(tmp_path, repo):
    from src.data_apps.linked_projection import project_from_extract

    path = tmp_path / "extract.duckdb"
    c = duckdb.connect(str(path))
    c.execute("CREATE TABLE some_other_table (x INTEGER)")
    c.close()
    assert project_from_extract("srcX", str(path), repo=repo) is None
    assert repo.list_linked() == []


def test_project_from_extract_missing_file_noop(repo):
    from src.data_apps.linked_projection import project_from_extract

    assert project_from_extract("srcX", "/no/such/extract.duckdb", repo=repo) is None


def test_project_reappearance_relinks_same_row(repo):
    project("c", [_rec("a", "A"), _rec("keep", "Keep")], repo=repo)
    slug = adapter.slug_for("c", "a")
    original_id = repo.get_by_slug(slug)["id"]
    # `a` disappears from a NON-empty sync → hidden (an empty sync is a
    # no-op by design — see the empty-result safety valve in project()).
    project("c", [_rec("keep", "Keep")], repo=repo)
    assert {r["slug"] for r in repo.list_linked()} == {adapter.slug_for("c", "keep")}

    r = project("c", [_rec("a", "A back")], repo=repo)  # returns
    assert (r.created, r.updated) == (0, 1)  # reactivated, not a new row
    row = repo.get_by_slug(slug)
    assert row["id"] == original_id
    assert row["state"] == "linked"


def test_map_row_rejects_non_http_url_schemes():
    """external_url is untrusted upstream data rendered as a raw href — only
    http(s) may survive ingest; anything else empties the field so the row is
    skipped by the linkable filter (review team on #1116)."""
    from src.data_apps.keboola_adapter import map_row

    for bad in ("javascript:alert(1)", "data:text/html,x", "vbscript:x", "file:///etc/passwd"):
        assert map_row({"id": "a1", "name": "x", "url": bad}).external_url == ""
    assert map_row({"id": "a1", "url": "https://example.com/app"}).external_url == "https://example.com/app"
    assert map_row({"id": "a1", "url": "  http://example.com  "}).external_url == "http://example.com"


def test_v107_to_v108_alter_path_on_migrated_db(tmp_path):
    """The upgrade ladder must work on a REAL pre-v108 database — fresh
    installs no-op (DDL already has the columns), so only this path exercises
    the ALTERs. DuckDB rejects ADD COLUMN with a NOT NULL constraint, which a
    fresh-DB-only CI run never notices (review team on #1116)."""
    import duckdb

    from src.db import _v107_to_v108

    conn = duckdb.connect(str(tmp_path / "old.duckdb"))
    conn.execute("CREATE TABLE data_apps (slug VARCHAR, repo_mode VARCHAR, state VARCHAR)")
    conn.execute("CREATE TABLE schema_version (version INTEGER)")
    conn.execute("INSERT INTO schema_version VALUES (107)")
    conn.execute("INSERT INTO data_apps VALUES ('a', 'git', 'ready')")

    _v107_to_v108(conn)

    cols = {r[1] for r in conn.execute("PRAGMA table_info('data_apps')").fetchall()}
    assert {"external_url", "source_ref", "managed", "description_override"} <= cols
    assert conn.execute("SELECT managed FROM data_apps").fetchone()[0] is False
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 108

    _v107_to_v108(conn)  # idempotent re-run must not raise


def test_project_from_extract_custom_table_name(tmp_path, repo):
    """The extractor names tables after the tool's exposed_name — a targeted
    (only_tool_id) materialize passes that name explicitly, so the projection
    must read it instead of the literal keboola_data_apps (Devin Review on
    #1116)."""
    from src.data_apps.linked_projection import project_from_extract

    path = tmp_path / "extract.duckdb"
    c = duckdb.connect(str(path))
    c.execute("CREATE TABLE keboola_list_data_apps (id VARCHAR, name VARCHAR, url VARCHAR)")
    c.execute("INSERT INTO keboola_list_data_apps VALUES ('10', 'Sales', 'https://example.com/10')")
    c.close()

    # Default contract name absent -> no-op...
    assert project_from_extract("srcX", str(path), repo=repo) is None
    # ...but the designated table projects.
    res = project_from_extract("srcX", str(path), repo=repo, table_name="keboola_list_data_apps")
    assert res is not None and res.created == 1
    assert {r["name"] for r in repo.list_linked()} == {"Sales"}


def test_project_keeps_present_but_unlinkable_rows(repo):
    """A row present upstream whose URL went missing/unusable in one sync must
    NOT be pruned — present upstream is present, even with one broken field.
    Only genuinely absent apps get hidden (Devin Review on #1116)."""
    project("c", [_rec("a", "A"), _rec("b", "B")], repo=repo)
    assert {r["slug"] for r in repo.list_linked()} == {
        adapter.slug_for("c", "a"),
        adapter.slug_for("c", "b"),
    }

    # `b` still listed upstream but its URL column came back blank this round;
    # `a` is fine. Nothing is dropped.
    r = project("c", [_rec("a", "A")], repo=repo, keep_external_ids=["b"])
    assert r.hidden == 0
    assert {x["slug"] for x in repo.list_linked()} == {
        adapter.slug_for("c", "a"),
        adapter.slug_for("c", "b"),
    }

    # ...but a genuinely absent `b` (not in the listing at all) still hides.
    r2 = project("c", [_rec("a", "A")], repo=repo)
    assert r2.hidden == 1
    assert {x["slug"] for x in repo.list_linked()} == {adapter.slug_for("c", "a")}


def test_project_from_extract_keeps_row_with_blank_url(tmp_path, repo):
    """End-to-end: the blank-URL row is skipped for upsert but exempt from the
    prune, so a live app doesn't vanish over a one-field glitch."""
    from src.data_apps.linked_projection import project_from_extract

    path = tmp_path / "extract.duckdb"
    _seed_extract(
        path,
        [
            {"id": "10", "name": "Sales", "url": "https://example.com/10"},
            {"id": "11", "name": "Ops", "url": "https://example.com/11"},
        ],
    )
    project_from_extract("srcX", str(path), repo=repo)
    assert len(repo.list_linked()) == 2

    path2 = tmp_path / "extract2.duckdb"
    _seed_extract(
        path2,
        [
            {"id": "10", "name": "Sales", "url": "https://example.com/10"},
            {"id": "11", "name": "Ops", "url": ""},  # URL glitched away
        ],
    )
    res = project_from_extract("srcX", str(path2), repo=repo)
    assert res is not None and res.hidden == 0
    assert len(repo.list_linked()) == 2


def test_zero_row_lister_table_does_not_mass_hide_apps(tmp_path, repo):
    """An emptied lister must NOT revoke every linked app of the source.

    A lister whose upstream went empty now materializes a ZERO-ROW table instead
    of erroring, so the projection runs where it used to be skipped — but the
    empty-result safety valve holds: zero linkable rows while active apps exist
    skips the prune. Pinned because the empty-upstream reset newly routes traffic
    through that valve (raised as a possible access-revoking regression by Devin
    Review on #1123).
    """
    from src.data_apps.linked_projection import project_from_extract

    path = tmp_path / "extract.duckdb"
    _seed_extract(
        path,
        [
            {"id": "10", "name": "Sales", "url": "https://example.com/10"},
            {"id": "11", "name": "Ops", "url": "https://example.com/11"},
        ],
    )
    project_from_extract("srcX", str(path), repo=repo)
    assert len(repo.list_linked()) == 2

    empty = tmp_path / "extract_empty.duckdb"
    _seed_extract(empty, [])  # zero-row table, same columns
    res = project_from_extract("srcX", str(empty), repo=repo)
    assert res is not None and (res.created, res.updated, res.hidden) == (0, 0, 0)
    assert {r["name"] for r in repo.list_linked()} == {"Sales", "Ops"}


# ---------------------------------------------------------------------------
# projection_map (v119): the admin names the columns, so a lister whose shape
# the alias guesses do not fit still links.
# ---------------------------------------------------------------------------

# The shape a Keboola data-app lister actually returns, copied from a live
# materialize run. Note what is NOT here: no `id`, no `name` — the columns the
# alias guesses were written against. Every row was dropped for want of an id
# while the wizard reported a successful fetch.
_LIVE_KEBOOLA_ROW = {
    "component_id": "keboola.data-apps",
    "configuration_id": "01kn1zzecd34r2ga6ykywa8cka",
    "data_app_id": "41997754",
    "project_id": "4451",
    "branch_id": "11297",
    "config_version": "13",
    "state": "stopped",
    "type": "python-js",
    "deployment_url": "https://semantic-layer-ui-41997754.hub.example.com",
    "auto_suspend_after_seconds": 1800,
    "repo_url": None,
}


def test_live_keboola_row_links_without_a_mapping():
    """The zero-configuration guesses fit the upstream this adapter is named
    after. A Keboola lister keys its apps by ``configuration_id`` — the id
    every Keboola data-app tool takes — and carries no ``id`` at all, so
    before this every row was dropped for want of an id and the read reported
    "listed no apps" over a project full of them (#1373 pinned the gap and
    added the mapping as the override; the mapping still wins, below)."""
    from src.data_apps import keboola_adapter

    rec = keboola_adapter.map_row(dict(_LIVE_KEBOOLA_ROW))
    assert rec.external_app_id == "01kn1zzecd34r2ga6ykywa8cka"
    # The URL was never the problem — `deployment_url` is one of the guesses.
    assert rec.external_url == "https://semantic-layer-ui-41997754.hub.example.com"


def test_data_app_id_is_the_guess_when_configuration_id_is_absent():
    """The data-science app id is the other identity a Keboola row carries."""
    from src.data_apps import keboola_adapter

    raw = {"data_app_id": "41997754", "deployment_url": "https://example.com/a"}
    assert keboola_adapter.map_row(raw).external_app_id == "41997754"


def test_configuration_id_outranks_data_app_id_as_a_guess():
    """One identity per row, chosen deterministically — the slug is derived
    from it, so flipping between the two on a re-read would re-create every
    linked row under a new slug and orphan its grants."""
    from src.data_apps import keboola_adapter

    raw = {"data_app_id": "41997754", "configuration_id": "cfg-1", "deployment_url": "https://example.com/a"}
    assert keboola_adapter.map_row(raw).external_app_id == "cfg-1"


def test_mapping_names_the_id_column_and_the_row_links():
    from src.data_apps import keboola_adapter

    rec = keboola_adapter.map_row(
        dict(_LIVE_KEBOOLA_ROW),
        {"id": "data_app_id", "url": "deployment_url"},
    )
    assert rec.external_app_id == "41997754"
    assert rec.external_url == "https://semantic-layer-ui-41997754.hub.example.com"


def test_mapping_wins_over_a_guessable_column():
    """An explicit choice is authoritative, or the admin cannot override a guess."""
    from src.data_apps import keboola_adapter

    raw = {"id": "guessed", "data_app_id": "chosen", "url": "https://example.com/a"}
    rec = keboola_adapter.map_row(raw, {"id": "data_app_id"})
    assert rec.external_app_id == "chosen"


def test_named_but_empty_column_does_not_fall_back_to_a_guess():
    """Falling through would make the mapping look applied while a guess supplied
    the value — the admin would be debugging a column they did not choose."""
    from src.data_apps import keboola_adapter

    raw = {"id": "guessed", "data_app_id": "", "url": "https://example.com/a"}
    rec = keboola_adapter.map_row(raw, {"id": "data_app_id"})
    assert rec.external_app_id == ""


def test_partial_mapping_leaves_other_fields_on_the_guesses():
    from src.data_apps import keboola_adapter

    raw = {"data_app_id": "42", "url": "https://example.com/a", "name": "Sales"}
    rec = keboola_adapter.map_row(raw, {"id": "data_app_id"})
    assert rec.external_app_id == "42"
    assert rec.name == "Sales"
    assert rec.external_url == "https://example.com/a"


# ---------------------------------------------------------------------------
# name: a Keboola lister carries none, so the hosted URL is the only label
# ---------------------------------------------------------------------------


def test_name_is_derived_from_the_hosted_url_when_the_lister_carries_none():
    """Keboola serves a data app at ``https://<slug>-<data_app_id>.hub.<stack>``
    and its lister summary has no ``name`` column at all, so every linked row
    landed nameless and every surface fell back to the slug
    (``kbc-<configuration_id>-<hash>``). The host label is the app's own name
    slugified, and the row carries the id to strip off its tail."""
    from src.data_apps import keboola_adapter

    assert keboola_adapter.map_row(dict(_LIVE_KEBOOLA_ROW)).name == "Semantic layer ui"


def test_a_name_column_outranks_the_derived_name():
    from src.data_apps import keboola_adapter

    raw = dict(_LIVE_KEBOOLA_ROW, name="Semantic Layer UI")
    assert keboola_adapter.map_row(raw).name == "Semantic Layer UI"


def test_a_mapped_name_column_is_authoritative_even_when_empty():
    """The mapping rule holds for the derived name too: an admin who named a
    column chose it, and a derived label would make the choice look applied."""
    from src.data_apps import keboola_adapter

    raw = dict(_LIVE_KEBOOLA_ROW, label="")
    assert keboola_adapter.map_row(raw, {"name": "label"}).name == ""


def test_no_name_is_invented_for_a_url_that_is_not_a_hosted_app():
    """A plain URL says nothing about the app's name; '' stays ''."""
    from src.data_apps import keboola_adapter

    assert keboola_adapter.map_row({"id": "a1", "url": "https://example.com/app"}).name == ""
    assert keboola_adapter.map_row({"id": "a1", "url": "https://sales-dash.example.com"}).name == ""


def test_a_hub_host_without_the_row_id_still_drops_its_numeric_tail():
    from src.data_apps import keboola_adapter

    raw = {"id": "a1", "url": "https://sales-dash-12345.hub.example.com"}
    assert keboola_adapter.map_row(raw).name == "Sales dash"


@pytest.mark.parametrize(
    "host",
    [
        "analytics.hub.example.com",  # a hub host, but no id on the label
        "41997754.hub.example.com",  # the id alone is not a name
        "41997754-sales.hub.example.com",  # an id in front is not the trailing id
        "12-43699154.hub.example.com",  # a stem with no letters is not a name
    ],
)
def test_a_hub_host_that_is_not_slug_dash_id_yields_no_name(host):
    """The docstring promises a name only from a host shaped
    ``<slug>-<data_app_id>.hub.<stack>``. The hub branch used to strip a
    numeric tail if there was one and take the label as the name if there was
    not, so ``41997754.hub…`` became the name "41997754"."""
    from src.data_apps import keboola_adapter

    raw = {"id": "a1", "data_app_id": "43699154", "url": f"https://{host}"}
    assert keboola_adapter.map_row(raw).name == ""


def test_a_host_whose_id_is_not_the_rows_own_id_yields_no_name():
    """When the row names its ``data_app_id`` the host has to end in it. A host
    that ends in a DIFFERENT id is not this app's host, and a name taken from it
    would be somebody else's."""
    from src.data_apps import keboola_adapter

    raw = {"id": "a1", "data_app_id": "7", "url": "https://sales-dash-99.hub.example.com"}
    assert keboola_adapter.map_row(raw).name == ""
    # with no data_app_id on the row the trailing digits are all there is to go on
    raw = {"id": "a1", "url": "https://sales-dash-99.hub.example.com"}
    assert keboola_adapter.map_row(raw).name == "Sales dash"


def test_an_id_suffix_alone_does_not_make_a_hosted_url():
    """The row's own id on the end of a host's first label is not proof of a
    Keboola-hosted app: only ``<slug>-<data_app_id>.hub.<stack>`` is that shape.
    ``sales-7.example.com`` with ``data_app_id`` 7 used to become "Sales"."""
    from src.data_apps import keboola_adapter

    raw = {"id": "a1", "data_app_id": "7", "url": "https://sales-7.example.com"}
    assert keboola_adapter.map_row(raw).name == ""
    raw = {"id": "a1", "data_app_id": "7", "url": "https://sales-7.hub.example.com"}
    assert keboola_adapter.map_row(raw).name == "Sales"


def test_new_id_guesses_never_outrank_the_old_ones():
    """A row that resolved an id before ``configuration_id`` / ``data_app_id`` became
    guesses must resolve the SAME id after: the slug is derived from the id and
    grants are keyed by slug, so a different id re-keys the app and orphans them.
    The two new guesses only reach rows the OLD aliases could not read. In the
    zero-configuration path those were skipped, so nothing was linked or granted for
    them; an instance that mapped ``data_app_id`` by hand keeps that mapping, and it
    still wins."""
    from src.data_apps import keboola_adapter

    old_in_order = ["external_app_id", "id", "app_id", "config_id"]
    for i, alias in enumerate(old_in_order):
        # this alias and every lower-priority old one present, plus BOTH new ones
        raw = {a: f"old-{a}" for a in old_in_order[i:]}
        raw.update({"configuration_id": "new-cfg", "data_app_id": "new-dai", "url": "https://example.com/a"})
        assert keboola_adapter.map_row(raw).external_app_id == f"old-{alias}", alias
    only_new = {"configuration_id": "new-cfg", "data_app_id": "new-dai", "url": "https://example.com/a"}
    assert keboola_adapter.map_row(only_new).external_app_id == "new-cfg"
