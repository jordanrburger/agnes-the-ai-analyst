"""`POST /api/admin/design-systems/import-examples` against real Postgres.

The design-system tables are Postgres-only (A3 ratchet), so this is the only
backend the import can actually run on end to end. Same shape as
``tests/db_pg/test_artifacts_api_pg.py``: ``state_backend`` /
``seeded_app_both`` parametrize both backends and every test skips on
``duckdb``, whose typed-501 contract is pinned in
``tests/test_design_systems_import_examples.py``.
"""

from __future__ import annotations

import dataclasses

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Design-system tables are Postgres-only (A3 ratchet)")


def test_import_creates_every_starter_system_with_a_head_version(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from app.api.design_systems import load_example_design_systems

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    expected = sorted(e["slug"] for e in load_example_design_systems())

    r = c.post("/api/admin/design-systems/import-examples", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["imported"]) == expected
    assert body["skipped"] == []

    listed = c.get("/api/design-systems", headers=admin).json()["data"]
    assert sorted(d["slug"] for d in listed) == expected
    # A starter system with no version would be unusable from the New
    # artifact dialog, so the bundle must land as v1.
    for d in listed:
        assert d["head_version"] == 1, d["slug"]
        assert d["name"]
    assert len(fake_store.objects) == len(expected)


def test_import_is_idempotent_and_reports_what_it_skipped(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from app.api.design_systems import load_example_design_systems

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    expected = sorted(e["slug"] for e in load_example_design_systems())

    first = c.post("/api/admin/design-systems/import-examples", headers=admin).json()
    assert sorted(first["imported"]) == expected

    second = c.post("/api/admin/design-systems/import-examples", headers=admin)
    assert second.status_code == 200, second.text
    assert second.json() == {"imported": [], "skipped": expected, "upgraded": [], "conflicts": []}
    # Nothing new written the second time round.
    assert len(fake_store.objects) == len(expected)


def test_import_leaves_an_existing_slug_untouched(state_backend, seeded_app_both, fake_store):
    """An admin who already hand-made `tech-docs` keeps THEIR row — the
    bootstrap never overwrites work somebody did."""
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])

    mine = c.post("/api/design-systems", json={"slug": "tech-docs", "name": "Mine, thanks"}, headers=admin)
    assert mine.status_code == 201, mine.text

    body = c.post("/api/admin/design-systems/import-examples", headers=admin).json()
    assert "tech-docs" in body["conflicts"] and "tech-docs" not in body["imported"]
    assert c.get("/api/design-systems/tech-docs", headers=admin).json()["name"] == "Mine, thanks"


def test_import_is_admin_only(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    r = c.post("/api/admin/design-systems/import-examples", headers=_auth(seeded_app_both["analyst_token"]))
    assert r.status_code == 403, r.text


def test_import_writes_one_audit_row_per_created_design_system(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from app.api.design_systems import load_example_design_systems
    from src.repositories import audit_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post("/api/admin/design-systems/import-examples", headers=admin)

    rows, _cursor = audit_repo().query(action="design_system.create", limit=500)
    assert len(rows) == len(load_example_design_systems())


def _changed_examples(slug: str):
    import copy

    from app.api.design_systems import load_example_design_systems

    examples = copy.deepcopy(load_example_design_systems())
    for example in examples:
        if example["slug"] == slug:
            example["bundle"]["guidance"] = example["bundle"]["guidance"] + "\n\nA newer starter.\n"
    return examples


def _shipped_now() -> dict:
    from app.api.design_systems import _limits, bundle_digest, load_example_design_systems
    from src.artifacts.designs import validate_bundle

    return {
        e["slug"]: [bundle_digest(validate_bundle(e["bundle"], limits=_limits())[0])]
        for e in load_example_design_systems()
    }


def test_an_unchanged_earlier_starter_is_upgraded_to_a_new_version(
    state_backend, seeded_app_both, fake_store, monkeypatch
):
    _skip_unless_pg(state_backend)
    import app.api.design_systems as ds_api

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post("/api/admin/design-systems/import-examples", headers=admin)
    shipped = _shipped_now()
    monkeypatch.setattr(ds_api, "load_shipped_digests", lambda: shipped)
    changed = _changed_examples("tech-docs")
    monkeypatch.setattr(ds_api, "load_example_design_systems", lambda: changed)

    body = c.post("/api/admin/design-systems/import-examples", headers=admin).json()
    assert body["upgraded"] == ["tech-docs"]
    assert "tech-docs" not in body["skipped"] and body["conflicts"] == []
    assert c.get("/api/design-systems/tech-docs", headers=admin).json()["head_version"] == 2
    again = c.post("/api/admin/design-systems/import-examples", headers=admin).json()
    assert again["upgraded"] == [] and "tech-docs" in again["skipped"]


def test_a_starter_edited_since_it_shipped_is_a_conflict(state_backend, seeded_app_both, fake_store, monkeypatch):
    _skip_unless_pg(state_backend)
    import app.api.design_systems as ds_api
    from app.api.design_systems import load_example_design_systems

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post("/api/admin/design-systems/import-examples", headers=admin)
    edited = next(e for e in load_example_design_systems() if e["slug"] == "tech-docs")["bundle"]
    edited = {**edited, "guidance": edited["guidance"] + "\n\nOur own tweak.\n"}
    pushed = c.post("/api/design-systems/tech-docs/versions", json={"bundle": edited}, headers=admin)
    assert pushed.status_code in (200, 201), pushed.text
    shipped = _shipped_now()
    monkeypatch.setattr(ds_api, "load_shipped_digests", lambda: shipped)
    changed = _changed_examples("tech-docs")
    monkeypatch.setattr(ds_api, "load_example_design_systems", lambda: changed)

    body = c.post("/api/admin/design-systems/import-examples", headers=admin).json()
    assert body["conflicts"] == ["tech-docs"] and body["upgraded"] == []
    assert c.get("/api/design-systems/tech-docs", headers=admin).json()["head_version"] == 2


def test_a_rejected_import_upgrades_nothing(state_backend, seeded_app_both, fake_store, monkeypatch):
    _skip_unless_pg(state_backend)
    import app.api.design_systems as ds_api

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post("/api/admin/design-systems/import-examples", headers=admin)
    c.delete("/api/design-systems/board-deck", headers=admin)
    shipped = _shipped_now()
    changed = _changed_examples("tech-docs")
    monkeypatch.setattr(ds_api, "load_shipped_digests", lambda: shipped)
    monkeypatch.setattr(ds_api, "load_example_design_systems", lambda: changed)
    real_limits = ds_api._limits()
    monkeypatch.setattr(ds_api, "_limits", lambda: dataclasses.replace(real_limits, max_per_owner=1))
    resp = c.post("/api/admin/design-systems/import-examples", headers=admin)
    assert resp.status_code == 429, resp.text
    assert c.get("/api/design-systems/tech-docs", headers=admin).json()["head_version"] == 1


def test_an_upgrade_that_would_pass_the_version_cap_is_a_conflict(
    state_backend, seeded_app_both, fake_store, monkeypatch
):
    _skip_unless_pg(state_backend)
    import app.api.design_systems as ds_api

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post("/api/admin/design-systems/import-examples", headers=admin)
    shipped = _shipped_now()
    changed = _changed_examples("tech-docs")
    monkeypatch.setattr(ds_api, "load_shipped_digests", lambda: shipped)
    monkeypatch.setattr(ds_api, "load_example_design_systems", lambda: changed)
    real_limits = ds_api._limits()
    monkeypatch.setattr(ds_api, "_limits", lambda: dataclasses.replace(real_limits, max_versions=1))
    body = c.post("/api/admin/design-systems/import-examples", headers=admin).json()
    assert "tech-docs" in body["conflicts"] and body["upgraded"] == []


def test_the_list_previews_each_published_system_and_not_an_empty_one(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post("/api/admin/design-systems/import-examples", headers=admin)
    c.post("/api/design-systems", headers=admin, json={"slug": "blank-pack", "name": "Blank pack"})

    listed = {d["slug"]: d for d in c.get("/api/design-systems", headers=admin).json()["data"]}
    memo = listed["oldschool-memo"]["swatches"]
    assert memo["background"].startswith("#") and memo["accent"].startswith("#")
    assert "Georgia" in memo["font_heading"]
    assert isinstance(memo["chart_palette"], list)
    assert "swatches" not in listed["blank-pack"]


def test_the_list_links_each_systems_fonts_from_allowed_hosts_only(
    state_backend, seeded_app_both, fake_store, monkeypatch
):
    _skip_unless_pg(state_backend)
    import json

    import app.api.design_systems as ds_api

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    bundle = json.loads((ds_api.EXAMPLE_DESIGN_SYSTEMS_DIR / "tech-docs.json").read_text())["bundle"]
    playfair = "https://fonts.googleapis.com/css2?family=Playfair+Display&display=swap"
    smuggled = "https://fonts.googleapis.com/css2?family=A\nhttps://evil.example.com/x.css"
    bundle["fonts"] = [{"href": "/_static/fonts/fonts.css"}, {"href": playfair}, {"href": smuggled}]
    c.post("/api/design-systems", headers=admin, json={"slug": "serif-pack", "name": "Serif pack"})
    r = c.post("/api/design-systems/serif-pack/versions", headers=admin, json={"bundle": bundle})
    assert r.status_code == 201, r.text

    def links() -> list[str]:
        listed = {d["slug"]: d for d in c.get("/api/design-systems", headers=admin).json()["data"]}
        return listed["serif-pack"]["font_links"]

    assert links() == ["/static/artifacts/fonts/fonts.css", playfair]

    real_limits = ds_api._limits()
    monkeypatch.setattr(ds_api, "_limits", lambda: dataclasses.replace(real_limits, font_hosts=()))
    assert links() == ["/static/artifacts/fonts/fonts.css"]
