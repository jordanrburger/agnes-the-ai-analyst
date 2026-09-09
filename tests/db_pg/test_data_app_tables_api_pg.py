"""App-owned tables — REST surface, on Postgres.

PG-side by necessity, not by preference: ``data_app_tables`` is a
Postgres-only table (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"), so Postgres is the only backend on which any of this can run
at all. There is no DuckDB sibling to parametrize against — the DuckDB
side's contract (feature-gate-first, then a typed ``501
requires_postgres_backend``) is pinned in
``tests/test_data_app_tables_endpoint_duckdb.py``.

Follows ``tests/db_pg/test_semantic_health_mutes_pg.py``'s PG-only shape:
``seeded_app_both`` (parametrized DuckDB/Postgres) skipped down to the
``"pg"`` param inside each test, rather than a bespoke non-parametrized
fixture — that keeps this file honest about which backend it actually needs
without inventing a second app-bootstrap path.
"""

from __future__ import annotations

import pytest
import yaml

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _write_data_apps_config(data_dir, **overrides) -> None:
    from app import instance_config

    cfg = {"enabled": True, **overrides}
    state_dir = data_dir / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": cfg}))
    instance_config._instance_config = None


@pytest.fixture
def env(state_backend, seeded_app_both):
    """``seeded_app_both`` plus data_apps enabled, an owner/other user pair,
    and one seeded app (``survey``) owned by ``owner1``. PG-only: the
    fixture itself skips the DuckDB param — every test that depends on it
    inherits the skip for free.
    """
    if state_backend != "pg":
        pytest.skip("data_app_tables is PG-only — see test_data_app_tables_endpoint_duckdb.py")

    _write_data_apps_config(seeded_app_both["data_dir"])

    from src.repositories import data_apps_repo, users_repo

    users_repo().create(id="owner1", email="owner@test.local", name="Owner")
    users_repo().create(id="other1", email="other@test.local", name="Other")

    app_id = data_apps_repo().create(slug="survey", name="Survey", owner_user_id="owner1")

    return {
        **seeded_app_both,
        "owner_token": create_access_token("owner1", "owner@test.local"),
        "other_token": create_access_token("other1", "other@test.local"),
        "app_id": app_id,
        "slug": "survey",
    }


def _service_token(slug: str, owner_id: str = "owner1", owner_email: str = "owner@test.local") -> str:
    from app.api.data_apps import _mint_service_token

    _token_id, jwt_token = _mint_service_token(slug, {"id": owner_id, "email": owner_email})
    return jwt_token


class TestDeclare:
    def test_owner_can_declare_and_it_lands_in_the_catalog(self, env):
        client = env["client"]
        resp = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}], "primary_key": ["q1"]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["created"] is True
        view = body["view"]
        assert view == body["table_registry_id"]

        cat = client.get("/api/catalog/tables", headers=_auth(env["admin_token"]))
        assert cat.status_code == 200, cat.text
        entry = next((t for t in cat.json()["tables"] if t["id"] == view), None)
        assert entry is not None, "declared table missing from the catalog"
        assert entry["source_type"] == "data_app"

    def test_redeclaring_the_identical_schema_is_a_200_noop(self, env):
        client = env["client"]
        payload = {"columns": [{"name": "q1", "type": "VARCHAR"}]}
        first = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers", json=payload, headers=_auth(env["owner_token"])
        )
        assert first.status_code == 201

        second = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers", json=payload, headers=_auth(env["owner_token"])
        )
        assert second.status_code == 200, second.text
        assert second.json()["created"] is False
        assert second.json()["columns_added"] == []

    def test_additive_evolve_is_a_200_with_columns_added(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        resp = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["columns_added"] == ["score"]

    def test_a_type_change_is_refused(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        resp = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "INTEGER"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["error"] == "schema_incompatible"
        assert detail["conflicts"][0]["name"] == "q1"

    def test_a_colliding_view_name_owned_by_someone_else_is_refused(self, env):
        from src.repositories import table_registry_repo

        view = "app_survey_answers"
        table_registry_repo().register(
            id=view,
            name=view,
            source_type="collection",
            bucket="some-unrelated-bucket",
            registered_by="nobody",
        )

        resp = env["client"].put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["error"] == "table_id_taken"

    def test_the_per_app_table_quota_is_enforced(self, env):
        _write_data_apps_config(env["data_dir"], tables_max_tables_per_app=1)
        client = env["client"]
        first = client.put(
            f"/api/data-apps/{env['slug']}/tables/one",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        assert first.status_code == 201

        second = client.put(
            f"/api/data-apps/{env['slug']}/tables/two",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        assert second.status_code == 409, second.text
        assert second.json()["detail"]["error"] == "tables_quota_exceeded"

    def test_a_non_owner_non_admin_is_refused_everywhere(self, env):
        client = env["client"]
        other = _auth(env["other_token"])
        assert client.get(f"/api/data-apps/{env['slug']}/tables", headers=other).status_code == 403
        assert (
            client.put(
                f"/api/data-apps/{env['slug']}/tables/answers",
                json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
                headers=other,
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/data-apps/{env['slug']}/tables/answers/rows", json={"rows": [{"q1": "a"}]}, headers=other
            ).status_code
            == 403
        )
        assert client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=other).status_code == 403

    def test_a_data_app_resource_grant_alone_does_not_reach_this_surface(self, env):
        """This surface manages the app's OWN data, not read access to the
        app — a caller who can merely *view* the app (a resource_grants row,
        the same predicate `GET /{slug}` uses) is still refused here."""
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

        gid = user_groups_repo().create(name="viewers", description="", created_by="admin1")["id"]
        user_group_members_repo().add_member("other1", gid, source="test")
        resource_grants_repo().create(group_id=gid, resource_type="data_app", resource_id=env["slug"])

        # Sanity: the grant really does let `other1` view the app itself.
        detail = env["client"].get(f"/api/data-apps/{env['slug']}", headers=_auth(env["other_token"]))
        assert detail.status_code == 200, detail.text

        resp = env["client"].get(f"/api/data-apps/{env['slug']}/tables", headers=_auth(env["other_token"]))
        assert resp.status_code == 403, resp.text


class TestServiceToken:
    def test_own_slug_service_token_can_declare_and_append(self, env):
        client = env["client"]
        token = _service_token(env["slug"])
        declare = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(token),
        )
        assert declare.status_code == 201, declare.text

        append = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "hello"}]},
            headers=_auth(token),
        )
        assert append.status_code == 200, append.text
        assert append.json()["rows_written"] == 1

    def test_service_token_refused_against_a_foreign_slug(self, env):
        from src.repositories import data_apps_repo

        data_apps_repo().create(slug="other-app", name="Other App", owner_user_id="owner1")
        token = _service_token(env["slug"])
        resp = env["client"].get("/api/data-apps/other-app/tables", headers=_auth(token))
        assert resp.status_code == 403

    def test_service_token_cannot_delete_its_own_table(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        token = _service_token(env["slug"])
        resp = client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(token))
        assert resp.status_code == 403
        assert resp.json()["detail"] == "service_token_cannot_delete"


class TestAppendAndQuery:
    def test_appended_rows_are_immediately_queryable(self, env):
        client = env["client"]
        declare = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        view = declare.json()["view"]

        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "hello"}, {"q1": "world"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["rows_written"] == 2

        q = client.post("/api/query", json={"sql": f"SELECT * FROM {view}"}, headers=_auth(env["admin_token"]))
        assert q.status_code == 200, q.text
        body = q.json()
        assert body["row_count"] == 2
        assert "_submitted_at" in body["columns"]
        assert "_submission_id" in body["columns"]

    def test_unknown_column_is_a_422(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"nope": "x"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"]["error"] == "unknown_column"

    def test_too_many_rows_is_a_413(self, env):
        _write_data_apps_config(env["data_dir"], tables_max_rows_per_request=2)
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "a"}, {"q1": "b"}, {"q1": "c"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 413, resp.text
        assert resp.json()["detail"]["error"] == "too_many_rows"

    def test_a_value_that_does_not_cast_is_a_row_cast_error(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "score", "type": "INTEGER"}]},
            headers=_auth(env["owner_token"]),
        )
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"score": "not-a-number"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert detail["error"] == "row_cast_failed"
        assert detail["row_index"] == 0
        assert detail["column"] == "score"

    def test_appending_to_an_undeclared_table_is_a_404(self, env):
        resp = env["client"].post(
            f"/api/data-apps/{env['slug']}/tables/ghost/rows",
            json={"rows": [{"q1": "a"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "table_not_declared"

    def test_inline_compaction_reduces_part_count(self, env):
        _write_data_apps_config(env["data_dir"], tables_inline_compact_threshold=4, tables_max_parts_per_table=1000)
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        for i in range(6):
            resp = client.post(
                f"/api/data-apps/{env['slug']}/tables/answers/rows",
                json={"rows": [{"q1": f"row-{i}"}]},
                headers=_auth(env["owner_token"]),
            )
            assert resp.status_code == 200, resp.text

        show = client.get(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["owner_token"]))
        assert show.status_code == 200, show.text
        assert show.json()["part_count"] < 6, "inline compaction never fired"
        assert show.json()["row_count"] == 6, "compaction must never lose rows"


class TestViewerAssertion:
    def test_a_valid_assertion_fills_submitted_by(self, env, monkeypatch):
        import app.api.data_apps_tables as mod

        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )

        monkeypatch.setattr(mod, "verify_viewer_assertion", lambda row, token: {"email": "viewer@test.local"})
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "a"}], "viewer_assertion": "sometoken"},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 200, resp.text

        view = "app_survey_answers"
        q = client.post(
            "/api/query",
            json={"sql": f"SELECT _submitted_by FROM {view} WHERE q1 = 'a'"},
            headers=_auth(env["admin_token"]),
        )
        assert q.json()["rows"][0][0] == "viewer@test.local"

    def test_an_invalid_assertion_is_a_422(self, env, monkeypatch):
        import app.api.data_apps_tables as mod

        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        monkeypatch.setattr(mod, "verify_viewer_assertion", lambda row, token: None)
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "a"}], "viewer_assertion": "bad"},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 422
        assert resp.json()["detail"] == "invalid_viewer_assertion"

    def test_a_supplied_assertion_with_no_verifier_is_a_501(self, env, monkeypatch):
        import app.api.data_apps_tables as mod

        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        monkeypatch.setattr(mod, "verify_viewer_assertion", None)
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "a"}], "viewer_assertion": "sometoken"},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 501
        assert resp.json()["detail"] == "viewer_identity_unavailable"

    def test_no_assertion_leaves_submitted_by_null(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "a"}]},
            headers=_auth(env["owner_token"]),
        )
        view = "app_survey_answers"
        q = client.post(
            "/api/query",
            json={"sql": f"SELECT _submitted_by FROM {view} WHERE q1 = 'a'"},
            headers=_auth(env["admin_token"]),
        )
        assert q.json()["rows"][0][0] is None


class TestDelete:
    def test_delete_removes_the_registry_row_parquet_and_declaration(self, env):
        client = env["client"]
        declare = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        view = declare.json()["view"]

        resp = client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["owner_token"]))
        assert resp.status_code == 204, resp.text

        from src.repositories import data_app_tables_repo, table_registry_repo

        assert table_registry_repo().get(view) is None
        assert data_app_tables_repo().get_by_app_table(env["app_id"], "answers") is None

        from src.data_apps import tables as tables_mod
        from src.data_apps import tables_service

        source = tables_mod.source_name_for(env["app_id"])
        source_dir = tables_service._source_dir(source)
        assert not source_dir.exists(), "the whole source dir must be gone once its last table is dropped"

    def test_an_admin_can_purge_an_orphaned_declaration(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )

        from src.repositories import data_apps_repo

        data_apps_repo().delete(env["app_id"])

        # The app row is gone — an ordinary owner call now 404s "app not found".
        as_owner = client.get(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["owner_token"]))
        assert as_owner.status_code == 404

        resp = client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["admin_token"]))
        assert resp.status_code == 204, resp.text

    def test_deleting_an_undeclared_table_is_a_404(self, env):
        resp = env["client"].delete(f"/api/data-apps/{env['slug']}/tables/ghost", headers=_auth(env["owner_token"]))
        assert resp.status_code == 404
        assert resp.json()["detail"] == "table_not_declared"
