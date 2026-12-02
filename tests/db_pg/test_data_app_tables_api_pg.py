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

import json
import subprocess

import pytest
import yaml

from app.auth.jwt import create_access_token

pytestmark = pytest.mark.pg_only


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
def env(state_backend, seeded_app_both, data_app_table_rebuilds):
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

    # Deploying needs the authoring capability on top of ownership
    # (TEAG-138); these tests are about what a deploy does to the catalog.
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    authors = user_groups_repo().create(name="App authors", description="test")
    user_group_members_repo().add_member("owner1", authors["id"], source="system_seed")
    resource_grants_repo().create(
        group_id=authors["id"],
        resource_type="data_app_authoring",
        resource_id="data_app_authoring",
    )

    return {
        **seeded_app_both,
        "run_owed_rebuilds": data_app_table_rebuilds,
        "owner_token": create_access_token("owner1", "owner@test.local"),
        "other_token": create_access_token("other1", "other@test.local"),
        "app_id": app_id,
        "slug": "survey",
    }


def _service_token(slug: str, owner_id: str = "owner1", owner_email: str = "owner@test.local") -> str:
    from app.api.data_apps import _mint_service_token

    _token_id, jwt_token = _mint_service_token(slug, {"id": owner_id, "email": owner_email})
    return jwt_token


class _FakeRunner:
    """Minimal stand-in for the apps-runner sidecar client — just enough for
    `deploy_data_app`'s `redeploy_current` call to succeed without a real
    Docker socket. Mirrors `tests/test_data_apps_api.py::_FakeRunner`."""

    def __init__(self):
        self.up_calls = []
        self.stop_calls = []

    def up(self, slug, spec, config_json):
        self.up_calls.append((slug, spec, config_json))
        return {"container": "running", "ready": True}

    def stop(self, slug, mode="recreate"):
        self.stop_calls.append((slug, mode))
        return {"container": "stopped", "ready": False}

    def status(self, slug):
        return {"container": "running", "ready": True}


@pytest.fixture
def fake_runner(monkeypatch):
    import app.api.data_apps as data_apps_api

    runner = _FakeRunner()
    monkeypatch.setattr(data_apps_api, "_runner", lambda: runner)
    return runner


def _seed_commit(slug: str, data_dir, files: dict[str, str]) -> None:
    """Materialize `slug`'s bare repo (idempotent) and push one commit
    containing `files` (repo-relative path -> text content) onto `main` —
    the shape a deploy needs to apply `agnes-config/tables.json`. A fresh
    work-tree clone per call so seeding several commits for the same slug
    (e.g. an evolve-then-conflict test) never collides on a leftover
    directory from an earlier call."""
    import uuid

    from src.data_apps.git_repos import init_app_repo

    repo_dir = init_app_repo(slug)
    work = data_dir / f"work-{slug}-{uuid.uuid4().hex[:8]}"
    subprocess.run(["git", "clone", str(repo_dir), str(work)], check=True, capture_output=True)
    for rel_path, content in files.items():
        target = work / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    subprocess.run(["git", "-C", str(work), "add", "."], check=True)
    subprocess.run(
        ["git", "-C", str(work), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "c1"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "-C", str(work), "push", "origin", "HEAD:main"], check=True, capture_output=True)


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
        env["run_owed_rebuilds"]()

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
        env["run_owed_rebuilds"]()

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

    # -- viewer data-identity mode (#2383): the app authenticates the write
    # itself with the viewer data token, which `pat_resolver` resolves to a
    # `DataAppViewerPrincipal`. That is the VERIFIED identity path — no
    # `viewer_assertion` needed, and one supplied alongside never overrides it.

    @staticmethod
    def _viewer_token(slug: str, user_id: str, email: str) -> str:
        from app.auth.data_app_viewer import mint_viewer_data_token
        from src.repositories import data_apps_repo

        data_apps_repo().set_data_identity(slug, "viewer")
        row = data_apps_repo().get_by_slug(slug)
        return mint_viewer_data_token(row, {"id": user_id, "email": email})

    def _declare(self, env):
        resp = env["client"].put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code in (200, 201), resp.text
        env["run_owed_rebuilds"]()

    def test_a_viewer_token_writes_as_the_verified_viewer(self, env):
        client = env["client"]
        self._declare(env)
        # `set_data_identity` above is the deploy-time flip; the runtime row
        # the resolver re-reads needs a service_token_id only for the
        # assertion path, so the principal path works right away.
        token = self._viewer_token(env["slug"], "owner1", "owner@test.local")
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "from-viewer"}], "viewer_assertion": "ignored-when-verified"},
            headers=_auth(token),
        )
        # An invalid assertion alongside a verified viewer token is still a
        # protocol error — never silently accepted.
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"] == "invalid_viewer_assertion"

        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "from-viewer"}]},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["rows_written"] == 1

        q = client.post(
            "/api/query",
            json={"sql": f"SELECT q1, _submitted_by FROM app_{env['slug']}_answers"},
            headers=_auth(env["owner_token"]),
        )
        assert q.status_code == 200, q.text
        assert q.json()["rows"] == [["from-viewer", "owner@test.local"]]

    def test_a_viewer_token_is_pinned_to_its_own_app(self, env):
        from src.repositories import data_apps_repo

        client = env["client"]
        self._declare(env)
        data_apps_repo().create(slug="other-app", name="Other", owner_user_id="owner1")
        foreign = self._viewer_token("other-app", "owner1", "owner@test.local")
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "x"}]},
            headers=_auth(foreign),
        )
        assert resp.status_code == 403, resp.text
        listing = client.get(f"/api/data-apps/{env['slug']}/tables", headers=_auth(foreign))
        assert listing.status_code == 403

    def test_a_viewer_token_only_appends(self, env):
        """Declarations and stats are owner/Admin reads (docs/RBAC.md); a
        viewer-mode app writes AS the viewer but never reads or manages the
        schema under that identity — those go through the app's own service
        token (owner) — and it can never delete."""
        client = env["client"]
        self._declare(env)
        token = self._viewer_token(env["slug"], "owner1", "owner@test.local")
        assert client.get(f"/api/data-apps/{env['slug']}/tables", headers=_auth(token)).status_code == 403
        assert client.get(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(token)).status_code == 403
        assert (
            client.put(
                f"/api/data-apps/{env['slug']}/tables/answers",
                json={"columns": [{"name": "q1", "type": "VARCHAR"}, {"name": "q2", "type": "VARCHAR"}]},
                headers=_auth(token),
            ).status_code
            == 403
        )
        resp = client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(token))
        assert resp.status_code == 403
        # The table is still there for its owner.
        still = client.get(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["owner_token"]))
        assert still.status_code == 200

    def test_no_assertion_leaves_submitted_by_null(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        env["run_owed_rebuilds"]()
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
        assert not (source_dir / "data").exists(), "the table storage must be gone once its last table is dropped"
        assert not (source_dir / "extract.duckdb").exists()
        # `.locks/` deliberately survives: a waiter on the per-app lock holds the
        # old inode, and replacing the lock file would split the lock.

    def test_delete_is_refused_while_the_table_is_in_a_data_package(self, env):
        client = env["client"]
        declare = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        view = declare.json()["view"]

        from src.repositories import data_app_tables_repo, data_packages_repo, table_registry_repo

        pkg = data_packages_repo().create(
            name="Survey", slug="survey", description=None, icon=None, color=None, created_by="admin1"
        )
        data_packages_repo().add_table(pkg, view, added_by="admin1")

        resp = client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["admin_token"]))

        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["error"] == "table_in_data_packages"
        assert [p["slug"] for p in detail["packages"]] == ["survey"]
        assert table_registry_repo().get(view) is not None
        assert data_app_tables_repo().get_by_app_table(env["app_id"], "answers") is not None

        data_packages_repo().remove_table(pkg, view)
        again = client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["admin_token"]))
        assert again.status_code == 204, again.text

    def test_a_soft_deleted_package_does_not_block_the_delete(self, env):
        client = env["client"]
        declare = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        view = declare.json()["view"]

        from src.repositories import data_packages_repo

        pkg = data_packages_repo().create(
            name="Gone", slug="gone", description=None, icon=None, color=None, created_by="admin1"
        )
        data_packages_repo().add_table(pkg, view, added_by="admin1")
        data_packages_repo().delete(pkg)

        resp = client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["admin_token"]))
        assert resp.status_code == 204, resp.text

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


class TestDeployAppliesTablesFile:
    """Deploy-time `agnes-config/tables.json` (task F) — this is the ONE
    backend where a valid file can actually be applied end-to-end, since
    `data_app_tables` is Postgres-only (A3)."""

    def test_deploy_creates_declared_tables(self, env, fake_runner):
        tables_json = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}})
        _seed_commit(env["slug"], env["data_dir"], {"agnes-config/tables.json": tables_json})

        resp = env["client"].post(f"/api/data-apps/{env['slug']}/deploy", json={}, headers=_auth(env["owner_token"]))
        assert resp.status_code == 200, resp.text
        tables = resp.json()["tables"]
        assert tables["status"] == "applied"
        assert tables["created"] == ["answers"]

        from src.repositories import data_app_tables_repo

        decl = data_app_tables_repo().get_by_app_table(env["app_id"], "answers")
        assert decl is not None
        assert decl["declared_via"] == "repo"

    def test_second_deploy_with_the_same_file_reports_unchanged(self, env, fake_runner):
        tables_json = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}})
        _seed_commit(env["slug"], env["data_dir"], {"agnes-config/tables.json": tables_json})
        first = env["client"].post(f"/api/data-apps/{env['slug']}/deploy", json={}, headers=_auth(env["owner_token"]))
        assert first.status_code == 200, first.text

        second = env["client"].post(f"/api/data-apps/{env['slug']}/deploy", json={}, headers=_auth(env["owner_token"]))
        assert second.status_code == 200, second.text
        tables = second.json()["tables"]
        assert tables["status"] == "applied"
        assert tables["unchanged"] == ["answers"]
        assert tables["created"] == []

    def test_type_conflict_is_reported_without_blocking_the_deploy(self, env, fake_runner):
        first_json = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}})
        _seed_commit(env["slug"], env["data_dir"], {"agnes-config/tables.json": first_json})
        first = env["client"].post(f"/api/data-apps/{env['slug']}/deploy", json={}, headers=_auth(env["owner_token"]))
        assert first.status_code == 200, first.text

        conflicting_json = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "INTEGER"}]}}})
        _seed_commit(env["slug"], env["data_dir"], {"agnes-config/tables.json": conflicting_json})
        second = env["client"].post(f"/api/data-apps/{env['slug']}/deploy", json={}, headers=_auth(env["owner_token"]))
        # The deploy itself still succeeds — a conflicting table.json entry
        # is reported, never a reason to refuse the deploy.
        assert second.status_code == 200, second.text
        tables = second.json()["tables"]
        assert tables["status"] == "applied"
        assert "answers" in tables["type_conflict"]
        assert tables["type_conflict"]["answers"]["conflicts"][0]["name"] == "q1"

        from src.repositories import data_app_tables_repo

        # Never applied — the stored schema keeps the ORIGINAL type.
        decl = data_app_tables_repo().get_by_app_table(env["app_id"], "answers")
        assert decl["columns"][0]["type"] == "VARCHAR"

    def test_invalid_json_is_an_error_but_the_deploy_still_succeeds(self, env, fake_runner):
        _seed_commit(env["slug"], env["data_dir"], {"agnes-config/tables.json": "not json at all"})
        resp = env["client"].post(f"/api/data-apps/{env['slug']}/deploy", json={}, headers=_auth(env["owner_token"]))
        assert resp.status_code == 200, resp.text
        tables = resp.json()["tables"]
        assert tables["status"] == "error"
        assert tables["error"] == "tables_file_invalid_json"

    def test_an_unexpected_failure_reports_its_error_class_and_the_deploy_still_succeeds(self, env, fake_runner):
        tables_json = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}})
        _seed_commit(env["slug"], env["data_dir"], {"agnes-config/tables.json": tables_json})
        extracts = env["data_dir"] / "extracts"
        extracts.mkdir(parents=True, exist_ok=True)
        (extracts / f"data_app_{env['app_id']}").write_text("not a directory")

        resp = env["client"].post(f"/api/data-apps/{env['slug']}/deploy", json={}, headers=_auth(env["owner_token"]))
        assert resp.status_code == 200, resp.text
        assert resp.json()["tables"] == {
            "status": "error",
            "error": "internal_error",
            "error_class": "NotADirectoryError",
        }

    def test_external_repo_is_skipped(self, env, fake_runner):
        from src.repositories import data_apps_repo

        data_apps_repo().create(
            slug="extsurvey",
            name="ExtSurvey",
            owner_user_id="owner1",
            repo_mode="external",
            repo_url="https://example.com/org/app.git",
            repo_branch="main",
        )
        resp = env["client"].post("/api/data-apps/extsurvey/deploy", json={}, headers=_auth(env["owner_token"]))
        assert resp.status_code == 200, resp.text
        assert resp.json()["tables"] == {"status": "skipped", "reason": "external_repo"}

    def test_tables_apply_audit_row_is_written(self, env, fake_runner):
        tables_json = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}})
        _seed_commit(env["slug"], env["data_dir"], {"agnes-config/tables.json": tables_json})
        resp = env["client"].post(f"/api/data-apps/{env['slug']}/deploy", json={}, headers=_auth(env["owner_token"]))
        assert resp.status_code == 200, resp.text

        from src.repositories import audit_repo

        rows, _ = audit_repo().query(action="data_app.tables_apply", resource=f"data_app:{env['slug']}")
        assert rows, "data_app.tables_apply audit row missing"
        assert rows[0]["params"]["created"] == 1
        assert rows[0]["params"]["unchanged"] == 0


class TestLifecycleTablesOnPostgres:
    """Draft teardown purges its own declared tables; app delete leaves
    tables in the catalog and records them for audit (task F's lifecycle
    hooks)."""

    def test_draft_teardown_purges_its_declared_tables(self, env, fake_runner):
        tables_json = json.dumps({"tables": {"answers": {"columns": [{"name": "q1", "type": "VARCHAR"}]}}})
        # Seeded onto `main` BEFORE the draft branches off it, so the new
        # branch inherits the file — `ensure_branch` branches from `main`.
        _seed_commit(env["slug"], env["data_dir"], {"agnes-config/tables.json": tables_json})

        draft = (
            env["client"]
            .post(f"/api/data-apps/{env['slug']}/drafts", json={"branch": "init"}, headers=_auth(env["owner_token"]))
            .json()
        )
        deploy = env["client"].post(
            f"/api/data-apps/{draft['slug']}/deploy", json={"mode": "dev"}, headers=_auth(env["owner_token"])
        )
        assert deploy.status_code == 200, deploy.text
        assert deploy.json()["tables"]["created"] == ["answers"]

        from src.data_apps import tables as tables_mod
        from src.data_apps import tables_service
        from src.repositories import data_app_tables_repo, data_apps_repo, table_registry_repo

        draft_row = data_apps_repo().get_by_slug(draft["slug"])
        decl = data_app_tables_repo().get_by_app_table(draft_row["id"], "answers")
        assert decl is not None
        view = decl["view_name"]
        source = tables_mod.source_name_for(draft_row["id"])
        source_dir = tables_service._source_dir(source)
        assert source_dir.exists()

        teardown = env["client"].delete(
            f"/api/data-apps/{env['slug']}/drafts/{draft['slug']}", headers=_auth(env["owner_token"])
        )
        assert teardown.status_code == 204, teardown.text

        assert data_app_tables_repo().get_by_app_table(draft_row["id"], "answers") is None
        assert table_registry_repo().get(view) is None
        assert not (source_dir / "data").exists()
        assert not (source_dir / "extract.duckdb").exists()

    def test_delete_keeps_the_tables_by_default(self, env, fake_runner, monkeypatch):
        client = env["client"]
        columns = {"columns": [{"name": "q1", "type": "VARCHAR"}]}
        declare = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers", json=columns, headers=_auth(env["owner_token"])
        )
        assert declare.status_code == 201, declare.text
        view = declare.json()["view"]

        resp = client.delete(f"/api/data-apps/{env['slug']}", headers=_auth(env["owner_token"]))
        assert resp.status_code == 204, resp.text

        from src.repositories import table_registry_repo

        assert table_registry_repo().get(view) is not None

    def test_delete_with_delete_tables_removes_them_so_the_slug_can_be_reused(self, env, fake_runner):
        client = env["client"]
        declare_url = f"/api/data-apps/{env['slug']}/tables/answers"
        columns = {"columns": [{"name": "q1", "type": "VARCHAR"}]}
        declare = client.put(declare_url, json=columns, headers=_auth(env["owner_token"]))
        assert declare.status_code == 201, declare.text
        view = declare.json()["view"]

        resp = client.delete(f"/api/data-apps/{env['slug']}?delete_tables=true", headers=_auth(env["owner_token"]))
        assert resp.status_code == 204, resp.text

        from src.repositories import data_app_tables_repo, data_apps_repo, table_registry_repo

        assert data_app_tables_repo().get_by_app_table(env["app_id"], "answers") is None
        assert table_registry_repo().get(view) is None

        data_apps_repo().create(slug=env["slug"], name="Survey", owner_user_id="owner1")
        again = client.put(declare_url, json=columns, headers=_auth(env["owner_token"]))
        assert again.status_code == 201, again.text

        from src.repositories import audit_repo

        rows, _ = audit_repo().query(action="data_app.delete", resource=f"data_app:{env['slug']}")
        assert rows[0]["params"]["tables_deleted"] == [view]
        assert rows[0]["params"]["tables_left_in_catalog"] == []


class TestDeclareRobustness:
    """Devin review on #2397: partial-creation repair, metadata-only
    redeclarations, per-app serialization of declarations, the oversized
    `agnes-config/tables.json` outcome, and the request-size cap."""

    @staticmethod
    def _app_row(env) -> dict:
        from src.repositories import data_apps_repo

        return data_apps_repo().get_by_slug(env["slug"])

    @staticmethod
    def _limits(**overrides):
        from dataclasses import replace

        from src.data_apps.tables_service import TableLimits

        return replace(TableLimits.from_config({}), **overrides)

    _COLS = [{"name": "q1", "type": "VARCHAR"}]

    def test_a_failed_registration_is_repaired_on_retry(self, env, monkeypatch):
        """`register` failing after the bootstrap must not strand the table:
        the retry re-registers and reports the table as created, and the
        catalog row exists afterwards."""
        from src.data_apps import tables_service
        from src.repositories import table_registry_repo

        real = table_registry_repo()

        class _Flaky:
            failed = False

            def register(self, **kw):
                if not _Flaky.failed:
                    _Flaky.failed = True
                    raise RuntimeError("registry unavailable")
                return real.register(**kw)

            def __getattr__(self, name):
                return getattr(real, name)

        monkeypatch.setattr(tables_service, "table_registry_repo", lambda: _Flaky())
        app_row = self._app_row(env)
        with pytest.raises(RuntimeError):
            tables_service.declare_table(
                app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
            )
        result = tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        assert result["created"] is True
        assert real.get(result["view"]) is not None
        assert tables_service.get_table(app_row["id"], "answers") is not None

    def test_a_stranded_declaration_gets_its_registry_row_back(self, env):
        """A declaration whose registry row vanished (an earlier partial
        failure, an admin unregister) is repaired by the next declaration
        instead of being reported as already complete."""
        from src.data_apps import tables_service
        from src.repositories import table_registry_repo

        app_row = self._app_row(env)
        first = tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        table_registry_repo().unregister(first["view"])
        assert table_registry_repo().get(first["view"]) is None

        again = tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        assert again["created"] is False
        assert table_registry_repo().get(first["view"]) is not None

    def test_metadata_only_redeclarations_are_applied(self, env):
        from src.data_apps import tables_service
        from src.repositories import table_registry_repo

        app_row = self._app_row(env)
        decl = {"columns": self._COLS, "description": "first"}
        view = tables_service.declare_table(app_row, "answers", decl, actor_id="owner1", limits=self._limits())["view"]

        tables_service.declare_table(
            app_row,
            "answers",
            {"columns": self._COLS, "description": "second"},
            actor_id="owner1",
            limits=self._limits(),
        )
        stored = tables_service.get_table(app_row["id"], "answers")
        assert stored["description"] == "second"
        assert table_registry_repo().get(view)["description"] == "second"

        # Absent key keeps the description; explicit "" clears it.
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        assert tables_service.get_table(app_row["id"], "answers")["description"] == "second"
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS, "description": ""}, actor_id="owner1", limits=self._limits()
        )
        assert tables_service.get_table(app_row["id"], "answers")["description"] == ""

        # primary_key: explicit list sets, absent keeps, explicit [] clears.
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS, "primary_key": ["q1"]}, actor_id="owner1", limits=self._limits()
        )
        assert tables_service.get_table(app_row["id"], "answers")["primary_key"] == ["q1"]
        assert table_registry_repo().get(view).get("primary_key") in (["q1"], "q1", '["q1"]')
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        assert tables_service.get_table(app_row["id"], "answers")["primary_key"] == ["q1"]
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS, "primary_key": []}, actor_id="owner1", limits=self._limits()
        )
        assert not tables_service.get_table(app_row["id"], "answers")["primary_key"]

    def test_concurrent_declarations_respect_the_quota_and_stay_idempotent(self, env):
        from concurrent.futures import ThreadPoolExecutor

        from src.data_apps import tables_service

        app_row = self._app_row(env)
        limits = self._limits(max_tables_per_app=1)

        def declare(name):
            try:
                return tables_service.declare_table(
                    app_row, name, {"columns": self._COLS}, actor_id="owner1", limits=limits
                )
            except tables_service.QuotaExceeded as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(declare, ["t_one", "t_two"]))
        kinds = sorted(type(r).__name__ for r in results)
        assert kinds == ["QuotaExceeded", "dict"], results
        assert tables_service.list_tables(app_row["id"]) and len(tables_service.list_tables(app_row["id"])) == 1

        # Identical concurrent declarations: both succeed, exactly one creates.
        limits2 = self._limits(max_tables_per_app=5)
        with ThreadPoolExecutor(max_workers=2) as pool:
            same = list(pool.map(lambda _: declare_same(app_row, limits2), range(2)))
        assert all(isinstance(r, dict) for r in same), same
        assert sorted(r["created"] for r in same) == [False, True]

    def test_oversized_tables_file_is_reported_not_hidden(self, env, monkeypatch):
        from src.data_apps import tables_service

        monkeypatch.setattr(tables_service, "blob_size", lambda slug, ref, path: 300_000)
        result = tables_service.apply_tables_file(
            self._app_row(env), env["slug"], "main", "owner1", limits=self._limits()
        )
        assert result["status"] == "error"
        assert result["error"] == "tables_file_too_large"
        assert result["detail"]["size_bytes"] == 300_000

    def test_request_byte_cap_covers_the_body_as_received(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": self._COLS},
            headers=_auth(env["owner_token"]),
        )
        _write_data_apps_config(env["data_dir"], tables_max_request_bytes=60)
        padded = b'{"rows": [{"q1": "a"}]' + b" " * 300 + b"}"  # normalized rows are ~13 bytes
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            content=padded,
            headers={**_auth(env["owner_token"]), "Content-Type": "application/json"},
        )
        assert resp.status_code == 413, resp.text
        assert resp.json()["detail"]["error"] == "request_too_large"


def declare_same(app_row, limits):
    from src.data_apps import tables_service

    return tables_service.declare_table(
        app_row, "same_name", {"columns": [{"name": "q1", "type": "VARCHAR"}]}, actor_id="owner1", limits=limits
    )


class TestAppendRobustness:
    """Devin review on #2397: append vs. concurrent delete, and the per-app byte
    cap across DIFFERENT tables."""

    _COLS = [{"name": "q1", "type": "VARCHAR"}]

    @staticmethod
    def _app_row(env) -> dict:
        from src.repositories import data_apps_repo

        return data_apps_repo().get_by_slug(env["slug"])

    @staticmethod
    def _limits(**overrides):
        from dataclasses import replace

        from src.data_apps.tables_service import TableLimits

        return replace(TableLimits.from_config({}), **overrides)

    def test_an_append_holding_a_stale_declaration_is_refused_after_delete(self, env, monkeypatch):
        from src.data_apps import tables_service
        from src.repositories import data_app_tables_repo

        app_row = self._app_row(env)
        limits = self._limits()
        tables_service.declare_table(app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=limits)
        real_repo = data_app_tables_repo()
        stale = real_repo.get_by_app_table(app_row["id"], "answers")
        source_dir = tables_service._source_dir(stale["source_name"])

        tables_service.delete_table(app_row["id"], "answers", actor_id="owner1")
        assert not (source_dir / "data" / stale["view_name"]).exists()

        # The request read its declaration BEFORE the delete: it must still be
        # refused when it re-reads under the lock, and it must not recreate
        # the table's storage.
        class _Stale:
            def get_by_app_table(self, app_id, table):
                return stale

            def __getattr__(self, name):
                return getattr(real_repo, name)

        monkeypatch.setattr(tables_service, "data_app_tables_repo", lambda: _Stale())
        with pytest.raises(tables_service.TableNotDeclared):
            tables_service.append_rows(
                app_row, "answers", [{"q1": "late"}], submitted_by=None, actor_id="owner1", via="pat", limits=limits
            )
        assert not (source_dir / "data" / stale["view_name"]).exists()

    def test_per_app_byte_cap_holds_across_two_tables_appended_concurrently(self, env):
        from concurrent.futures import ThreadPoolExecutor

        from src.data_apps import tables_service

        app_row = self._app_row(env)
        # One parquet part is several hundred bytes; the JSON estimate of one
        # tiny row is ~30 bytes. Cap 200: the first append passes (0 + 30 <=
        # 200), the second must see the first's recorded part size (> 200) —
        # which only holds if the quota check and the write are one reservation
        # per APP, not per table.
        limits = self._limits(max_bytes_per_app=200)
        for t in ("t_one", "t_two"):
            tables_service.declare_table(app_row, t, {"columns": self._COLS}, actor_id="owner1", limits=limits)

        def append(t):
            try:
                return tables_service.append_rows(
                    app_row, t, [{"q1": "x"}], submitted_by=None, actor_id="owner1", via="pat", limits=limits
                )
            except tables_service.QuotaExceeded as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(append, ["t_one", "t_two"]))
        kinds = sorted(type(r).__name__ for r in results)
        assert kinds == ["QuotaExceeded", "dict"], results


class TestDeleteRobustness:
    """Devin review on #2397 (round 3): delete serializes with declarations via
    the per-app lock, an admin can purge an orphan whose slug was reused, and
    viewer-token appends are audited as such."""

    _COLS = [{"name": "q1", "type": "VARCHAR"}]

    @staticmethod
    def _app_row(env) -> dict:
        from src.repositories import data_apps_repo

        return data_apps_repo().get_by_slug(env["slug"])

    @staticmethod
    def _limits():
        from src.data_apps.tables_service import TableLimits

        return TableLimits.from_config({})

    def test_adding_a_package_member_waits_for_the_table_lock_a_delete_holds(self, env):
        import threading

        from src.data_apps import tables_service, tables_store
        from src.repositories import data_packages_repo

        app_row = self._app_row(env)
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        decl = tables_service.get_table(app_row["id"], "answers")
        source_dir = tables_service._source_dir(decl["source_name"])
        pkg = data_packages_repo().create(
            name="Survey", slug="survey", description=None, icon=None, color=None, created_by="admin1"
        )

        order = []
        holding = threading.Event()
        release = threading.Event()

        def hold_table_lock():
            with tables_store.table_lock(source_dir, decl["view_name"]):
                holding.set()
                release.wait(timeout=10)
                order.append("release")

        threading.Thread(target=hold_table_lock, daemon=True).start()
        assert holding.wait(timeout=5)

        started = threading.Event()

        def add_member():
            started.set()
            with tables_service.table_membership_guard(decl["view_name"]):
                data_packages_repo().add_table(pkg, decl["view_name"], added_by="admin1")
                order.append("added")

        worker = threading.Thread(target=add_member, daemon=True)
        worker.start()
        assert started.wait(timeout=5)
        release.set()
        worker.join(timeout=10)
        assert order == ["release", "added"]

    def test_delete_waits_for_the_app_lock_like_declare_does(self, env):
        import threading

        from src.data_apps import tables_service, tables_store

        app_row = self._app_row(env)
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        decl = tables_service.get_table(app_row["id"], "answers")
        source_dir = tables_service._source_dir(decl["source_name"])

        holding = threading.Event()
        release = threading.Event()

        def hold_app_lock():
            with tables_store.table_lock(source_dir, tables_service._APP_LOCK_NAME):
                holding.set()
                release.wait(timeout=10)

        holder = threading.Thread(target=hold_app_lock, daemon=True)
        holder.start()
        assert holding.wait(timeout=5)

        done = threading.Event()

        def delete():
            tables_service.delete_table(app_row["id"], "answers", actor_id="owner1")
            done.set()

        threading.Thread(target=delete, daemon=True).start()
        assert not done.wait(timeout=1.0), "delete_table must block while a declaration holds the app lock"
        release.set()
        assert done.wait(timeout=10), "delete_table never completed after the lock was released"
        assert tables_service.get_table(app_row["id"], "answers") is None

    def test_admin_can_purge_an_orphan_whose_slug_was_reused(self, env):
        from src.repositories import data_apps_repo, table_registry_repo

        client = env["client"]
        resp = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": self._COLS},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 201
        view = resp.json()["view"]

        # The app is deleted (tables intentionally survive) and the slug reused.
        old_app_id = env["app_id"]
        data_apps_repo().delete(old_app_id)
        new_app_id = data_apps_repo().create(slug=env["slug"], name="Survey v2", owner_user_id="owner1")
        assert new_app_id != old_app_id

        # The new app cannot declare the same table: the orphan owns the view name.
        blocked = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": self._COLS},
            headers=_auth(env["owner_token"]),
        )
        assert blocked.status_code == 409, blocked.text

        # The new app's owner is NOT the orphan's owner: 404, never a purge.
        assert (
            client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["owner_token"])).status_code
            == 404
        )
        # An admin can purge it through the same route ...
        purged = client.delete(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["admin_token"]))
        assert purged.status_code == 204, purged.text
        assert table_registry_repo().get(view) is None
        # ... after which the new app declares it normally.
        again = client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": self._COLS},
            headers=_auth(env["owner_token"]),
        )
        assert again.status_code == 201, again.text

    def test_viewer_token_append_is_audited_as_viewer_token(self, env):
        from app.auth.data_app_viewer import mint_viewer_data_token
        from src.repositories import audit_repo, data_apps_repo

        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": self._COLS},
            headers=_auth(env["owner_token"]),
        )
        data_apps_repo().set_data_identity(env["slug"], "viewer")
        token = mint_viewer_data_token(
            data_apps_repo().get_by_slug(env["slug"]), {"id": "owner1", "email": "owner@test.local"}
        )
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "v"}]},
            headers=_auth(token),
        )
        assert resp.status_code == 200, resp.text
        rows, _ = audit_repo().query(action="data_app.table_rows_append", resource=f"data_app:{env['slug']}")
        assert rows and rows[0]["params"]["submitted_by_source"] == "viewer_token"


class TestAppendBodyShape:
    def test_a_non_object_row_is_the_typed_invalid_row_error(self, env):
        client = env["client"]
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        resp = client.post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "ok"}, 42]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 422, resp.text
        detail = resp.json()["detail"]
        assert detail["error"] == "invalid_row"
        assert detail["row_index"] == 1


class TestApplyTablesFileRobustness:
    """Devin review on #2397 (round 5): malformed entries are isolated per
    table, metadata-only redeclarations are reported as applied, and deleting
    the last table keeps the per-app lock inode."""

    @staticmethod
    def _app_row(env) -> dict:
        from src.repositories import data_apps_repo

        return data_apps_repo().get_by_slug(env["slug"])

    @staticmethod
    def _limits():
        from src.data_apps.tables_service import TableLimits

        return TableLimits.from_config({})

    def _apply(self, env, monkeypatch, tables_json: str) -> dict:
        from src.data_apps import tables_service

        monkeypatch.setattr(tables_service, "blob_size", lambda slug, ref, path: len(tables_json.encode()))
        monkeypatch.setattr(tables_service, "read_blob", lambda slug, ref, path, *, max_bytes: tables_json)
        return tables_service.apply_tables_file(
            self._app_row(env), env["slug"], "main", "owner1", limits=self._limits()
        )

    def test_a_malformed_entry_is_isolated_and_later_tables_still_apply(self, env, monkeypatch):
        result = self._apply(
            env,
            monkeypatch,
            json.dumps(
                {
                    "tables": {
                        "broken": {"columns": 7},
                        "pk_broken": {"columns": [{"name": "q1", "type": "VARCHAR"}], "primary_key": 7},
                        "fine": {"columns": [{"name": "q1", "type": "VARCHAR"}]},
                    }
                }
            ),
        )
        assert result["status"] == "applied", result
        assert result["created"] == ["fine"]
        assert result["invalid"]["broken"]["code"] == "invalid_columns"
        assert result["invalid"]["pk_broken"]["code"] == "invalid_primary_key"
        # (A scalar where a declaration object belongs is a file-shape error
        # `parse_tables_file` rejects up front — status "error", nothing applied.)

    def test_metadata_only_changes_are_reported_as_applied_not_unchanged(self, env, monkeypatch):
        from src.data_apps import tables_service

        cols = [{"name": "q1", "type": "VARCHAR"}]
        first = self._apply(
            env, monkeypatch, json.dumps({"tables": {"answers": {"columns": cols, "description": "one"}}})
        )
        assert first["created"] == ["answers"]
        second = self._apply(
            env, monkeypatch, json.dumps({"tables": {"answers": {"columns": cols, "description": "two"}}})
        )
        assert second["metadata_updated"] == ["answers"] and second["unchanged"] == []
        assert tables_service.get_table(self._app_row(env)["id"], "answers")["description"] == "two"
        third = self._apply(
            env, monkeypatch, json.dumps({"tables": {"answers": {"columns": cols, "description": "two"}}})
        )
        assert third["unchanged"] == ["answers"] and third["metadata_updated"] == []

    def test_data_packages_key_is_applied_to_the_registry_row(self, env, monkeypatch):
        """The deploy hook's `data_packages` key (issue #2554) lands on the
        app's `data_package_ids` column — declarative, sourced from the same
        file as `tables`, applied by the same call."""
        from src.data_apps.packages import declared_package_ids_of
        from src.repositories import data_apps_repo

        result = self._apply(env, monkeypatch, json.dumps({"tables": {}, "data_packages": ["pkg_aaa", "pkg_bbb"]}))
        assert result["status"] == "applied", result
        row = data_apps_repo().get_by_slug(env["slug"])
        assert declared_package_ids_of(row) == ["pkg_aaa", "pkg_bbb"]

    def test_data_packages_key_absent_leaves_prior_declaration_untouched(self, env, monkeypatch):
        from src.repositories import data_apps_repo

        self._apply(env, monkeypatch, json.dumps({"tables": {}, "data_packages": ["pkg_aaa"]}))
        # A later deploy whose file doesn't mention data_packages at all must
        # not silently clear the earlier declaration.
        result = self._apply(env, monkeypatch, json.dumps({"tables": {}}))
        assert result["status"] == "applied", result
        row = data_apps_repo().get_by_slug(env["slug"])
        assert row["data_package_ids"] == ["pkg_aaa"]

    def test_data_packages_key_explicit_empty_list_clears_declaration(self, env, monkeypatch):
        from src.repositories import data_apps_repo

        self._apply(env, monkeypatch, json.dumps({"tables": {}, "data_packages": ["pkg_aaa"]}))
        result = self._apply(env, monkeypatch, json.dumps({"tables": {}, "data_packages": []}))
        assert result["status"] == "applied", result
        row = data_apps_repo().get_by_slug(env["slug"])
        assert row["data_package_ids"] == []

    def test_data_packages_key_wrong_shape_errors_without_applying_tables(self, env, monkeypatch):
        cols = [{"name": "q1", "type": "VARCHAR"}]
        result = self._apply(
            env, monkeypatch, json.dumps({"tables": {"fine": {"columns": cols}}, "data_packages": "not-a-list"})
        )
        assert result["status"] == "error"
        assert result["error"] == "tables_file_invalid_shape"

    def test_deploy_logs_missing_package_grant_independent_of_identity(self, env, monkeypatch):
        """A viewer-mode app declaring a package its existing audience has no
        grant on must still surface the warning — `broad_share_risk` alone
        never fires in viewer mode, so this is a SEPARATE, identity-
        independent check (Devin Review on #2599, round 5)."""
        from app.services.library_sharing import set_shares
        from src.data_apps import tables_service
        from src.repositories import data_apps_repo, user_group_members_repo, user_groups_repo

        data_apps_repo().set_data_identity(env["slug"], "viewer")
        groups = user_groups_repo()
        grp = groups.create(name="deploy-grant-test-grp", description="test", created_by="test")
        user_group_members_repo().add_member("owner1", grp["id"], source="admin", added_by="test")
        set_shares(
            resource_type="data_app", resource_id=env["slug"], group_ids=[grp["id"]], actor_id="owner1", is_admin=True
        )

        logged: list[dict] = []
        monkeypatch.setattr(
            tables_service,
            "log_safe",
            lambda **kwargs: logged.append(kwargs),
        )
        result = self._apply(env, monkeypatch, json.dumps({"tables": {}, "data_packages": ["pkg_no_grant"]}))
        assert result["status"] == "applied", result

        actions = [entry["action"] for entry in logged]
        assert "data_app.missing_package_grant_on_deploy" in actions
        entry = next(e for e in logged if e["action"] == "data_app.missing_package_grant_on_deploy")
        assert entry["params"]["missing_package_grants"] == {"pkg_no_grant": [grp["id"]]}

    def test_deleting_the_last_table_keeps_the_app_lock_inode(self, env):
        from src.data_apps import tables_service

        app_row = self._app_row(env)
        tables_service.declare_table(
            app_row,
            "answers",
            {"columns": [{"name": "q1", "type": "VARCHAR"}]},
            actor_id="owner1",
            limits=self._limits(),
        )
        decl = tables_service.get_table(app_row["id"], "answers")
        source_dir = tables_service._source_dir(decl["source_name"])
        lock_path = source_dir / ".locks" / f"{tables_service._APP_LOCK_NAME}.lock"
        inode_before = lock_path.stat().st_ino

        tables_service.delete_table(app_row["id"], "answers", actor_id="owner1")

        assert not (source_dir / "data").exists() and not (source_dir / "extract.duckdb").exists()
        assert lock_path.exists(), "the per-app lock file must survive the last-table delete"
        assert lock_path.stat().st_ino == inode_before, "same inode — a blocked waiter still holds a valid lock"
        # ...and the app can be declared into again from scratch.
        again = tables_service.declare_table(
            app_row,
            "answers",
            {"columns": [{"name": "q1", "type": "VARCHAR"}]},
            actor_id="owner1",
            limits=self._limits(),
        )
        assert again["created"] is True


class TestRebuildDurability:
    """Devin review on #2397 (round 6): a rebuild the platform still OWES after
    a declare/delete whose refresh failed is recorded durably, reported as
    `"rebuild": "pending"`, and retried by the next declaration on the app
    and by the nightly compaction sweep — never silently dropped."""

    _COLS = [{"name": "q1", "type": "VARCHAR"}]

    @staticmethod
    def _app_row(env) -> dict:
        from src.repositories import data_apps_repo

        return data_apps_repo().get_by_slug(env["slug"])

    @staticmethod
    def _limits():
        from src.data_apps.tables_service import TableLimits

        return TableLimits.from_config({})

    @staticmethod
    def _flaky_rebuild(monkeypatch, outcomes: list[bool]) -> list[tuple[str, bool]]:
        from src.data_apps import tables_service

        calls: list[tuple[str, bool]] = []
        script = list(outcomes)

        def fake(source, *, full=False):
            ok = script.pop(0) if script else True
            calls.append((source, full))
            return ok

        monkeypatch.setattr(tables_service, "_best_effort_rebuild", fake)
        return calls

    def test_a_failed_owed_rebuild_stays_pending_and_an_unchanged_redeclare_queues_it_again(self, env, monkeypatch):
        from src.data_apps import tables, tables_service

        app_row = self._app_row(env)
        calls = self._flaky_rebuild(monkeypatch, [False, True])
        source = tables.source_name_for(app_row["id"])

        first = tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        assert first["created"] is True and first["rebuild"] == "pending"
        env["run_owed_rebuilds"]()
        assert tables_service.pending_rebuild_sources() == [source]
        assert tables_service.get_table(app_row["id"], "answers")["rebuild"] == "pending"

        second = tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        assert second["created"] is False and second["columns_added"] == []
        assert second["rebuild"] == "pending"
        env["run_owed_rebuilds"]()
        assert [c[0] for c in calls] == [source, source]
        assert tables_service.pending_rebuild_sources() == []

        third = tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        assert third["rebuild"] == "ok"
        assert env["run_owed_rebuilds"]() == 0

    def test_a_failed_delete_rebuild_is_pending_and_the_sweep_recovers_it(self, env, monkeypatch):
        from src.data_apps import tables, tables_service
        from src.repositories import audit_repo

        app_row = self._app_row(env)
        source = tables.source_name_for(app_row["id"])
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        env["run_owed_rebuilds"]()

        calls = self._flaky_rebuild(monkeypatch, [False])
        result = tables_service.delete_table(app_row["id"], "answers", actor_id="owner1")
        assert result["rebuild"] == "pending"
        env["run_owed_rebuilds"]()
        assert calls == [(source, True)], "a delete asks for the full rebuild"
        assert tables_service.pending_rebuild_sources() == [source]
        rows, _ = audit_repo().query(action="data_app.table_delete", resource=f"data_app:{env['slug']}")
        assert rows and rows[0]["params"]["rebuild"] == "pending", "the audit row must not read as a clean success"

        resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["compacted"] == []
        assert body["rebuilt"] is True
        assert body["rebuild_pending"] == []
        assert tables_service.pending_rebuild_sources() == []

    def test_the_sweep_reports_a_rebuild_it_could_not_run_instead_of_success(self, env, monkeypatch):
        import src.orchestrator as orch
        from src.data_apps import tables, tables_service

        app_row = self._app_row(env)
        source = tables.source_name_for(app_row["id"])
        tables_service._stamp_rebuild_owed(source)

        class _Boom:
            def rebuild(self):
                raise RuntimeError("lake unavailable")

        monkeypatch.setattr(orch, "SyncOrchestrator", _Boom)
        resp = env["client"].post("/api/data-apps/compact-tables", headers=_auth(env["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["rebuilt"] is False
        assert body["rebuild_pending"] == [source], "still owed — kept for the next pass"


class TestDeclareDoesNotWaitForARebuild:
    @staticmethod
    def _rebuild_lock_held():
        import threading

        from src.orchestrator import rebuild_mutex

        held, release = threading.Event(), threading.Event()

        def hold():
            with rebuild_mutex():
                held.set()
                release.wait(timeout=60)

        thread = threading.Thread(target=hold, daemon=True)
        thread.start()
        assert held.wait(timeout=10)
        return release, thread

    @staticmethod
    def _declare_in_thread(env, table: str, results: dict):
        import threading

        def call():
            results[table] = env["client"].put(
                f"/api/data-apps/{env['slug']}/tables/{table}",
                json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
                headers=_auth(env["owner_token"]),
            )

        thread = threading.Thread(target=call, daemon=True)
        thread.start()
        return thread

    def test_declares_return_while_a_rebuild_holds_the_lock(self, env):
        release, holder = self._rebuild_lock_held()
        results: dict = {}
        try:
            threads = [self._declare_in_thread(env, t, results) for t in ("answers", "scores")]
            for thread in threads:
                thread.join(timeout=20)
            assert not any(t.is_alive() for t in threads), "a declaration waited for the rebuild lock"
        finally:
            release.set()
            holder.join(timeout=10)
        for table in ("answers", "scores"):
            assert results[table].status_code == 201, results[table].text
            assert results[table].json()["rebuild"] == "pending"

    def test_an_owed_rebuild_is_queued_durably_and_lands_when_a_worker_runs_it(self, env):
        from src.data_apps import tables, tables_service
        from src.repositories import jobs_repo

        resp = env["client"].put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 201, resp.text
        view = resp.json()["view"]
        source = tables.source_name_for(env["app_id"])

        queued = jobs_repo().list(status="queued", kind=tables_service.REBUILD_JOB_KIND)
        assert [j["payload_json"]["source"] for j in queued] == [source]
        assert tables_service.pending_rebuild_sources() == [source]
        shown = (
            env["client"].get(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["owner_token"])).json()
        )
        assert shown["rebuild"] == "pending"
        appended = env["client"].post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "before-the-view"}]},
            headers=_auth(env["owner_token"]),
        )
        assert appended.status_code == 200, appended.text

        assert env["run_owed_rebuilds"]() == 1
        assert tables_service.pending_rebuild_sources() == []
        q = env["client"].post("/api/query", json={"sql": f"SELECT q1 FROM {view}"}, headers=_auth(env["admin_token"]))
        assert q.status_code == 200, q.text
        assert q.json()["rows"] == [["before-the-view"]]
        shown = (
            env["client"].get(f"/api/data-apps/{env['slug']}/tables/answers", headers=_auth(env["owner_token"])).json()
        )
        assert shown["rebuild"] == "ok"


class TestRecoveredCompactionStats:
    """Devin review on #2397 (round 6): when an append finishes a compaction
    that crashed after publishing its merged part, the durable counters must be
    recounted before `record_append` increments them — otherwise `part_count`
    (and the sizes) keep describing the pre-merge part set forever."""

    _COLS = [{"name": "q1", "type": "VARCHAR"}]

    @staticmethod
    def _app_row(env) -> dict:
        from src.repositories import data_apps_repo

        return data_apps_repo().get_by_slug(env["slug"])

    @staticmethod
    def _limits():
        from src.data_apps.tables_service import TableLimits

        return TableLimits.from_config({})

    @staticmethod
    def _craft_interrupted_merge(source_dir, view) -> None:
        """Post-rename crash state by hand: a 'merged' part already in the live
        dir (a copy of one input stands in for it) plus the manifest naming the
        two inputs it replaced — exactly what `_reconcile_compaction` finishes."""
        import json as _json

        from src.data_apps import tables_store as ts

        table_dir = source_dir / "data" / view
        parts = sorted(ts.list_parts(source_dir, view))
        merged = table_dir / "compact-20260101T000000Z-deadbeef.parquet"
        merged.write_bytes(parts[0].read_bytes())
        staging = table_dir / ts._STAGING_DIR_NAME
        staging.mkdir(exist_ok=True)
        (staging / f"{merged.name}{ts._MANIFEST_SUFFIX}").write_text(
            _json.dumps({"merged": merged.name, "candidates": [parts[0].name, parts[1].name]})
        )

    def test_an_append_that_finishes_an_interrupted_merge_resyncs_the_counters(self, env):
        from src.data_apps import tables_service, tables_store

        app_row = self._app_row(env)
        limits = self._limits()
        tables_service.declare_table(app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=limits)
        for v in ("a", "b", "c"):
            tables_service.append_rows(
                app_row, "answers", [{"q1": v}], submitted_by=None, actor_id="owner1", via="pat", limits=limits
            )
        decl = tables_service.get_table(app_row["id"], "answers")
        assert decl["part_count"] == 3 and decl["row_count"] == 3
        source_dir = tables_service._source_dir(decl["source_name"])
        self._craft_interrupted_merge(source_dir, decl["view_name"])

        tables_service.append_rows(
            app_row, "answers", [{"q1": "d"}], submitted_by=None, actor_id="owner1", via="pat", limits=limits
        )

        # merged(1 row, replacing a+b) + c + d
        row_count, size_bytes, part_count = tables_store.recount(source_dir, decl["view_name"])
        assert (row_count, part_count) == (3, 3)
        after = tables_service.get_table(app_row["id"], "answers")
        assert after["part_count"] == part_count, "without the resync this would read 4 (3 + 1)"
        assert after["row_count"] == row_count
        assert after["size_bytes"] == size_bytes


class TestAppendRetrySafety:
    """Devin review on #2397 (round 9): an append whose Postgres counter update
    fails must not leave its parquet part live (a retry would duplicate every
    submission), and a client `idempotency_key` makes a retry replay the earlier
    write instead of appending again."""

    _COLS = [{"name": "q1", "type": "VARCHAR"}]

    @staticmethod
    def _app_row(env) -> dict:
        from src.repositories import data_apps_repo

        return data_apps_repo().get_by_slug(env["slug"])

    @staticmethod
    def _limits():
        from src.data_apps.tables_service import TableLimits

        return TableLimits.from_config({})

    def _declared(self, env):
        from src.data_apps import tables_service

        app_row = self._app_row(env)
        tables_service.declare_table(
            app_row, "answers", {"columns": self._COLS}, actor_id="owner1", limits=self._limits()
        )
        decl = tables_service.get_table(app_row["id"], "answers")
        return app_row, decl, tables_service._source_dir(decl["source_name"])

    def test_a_failed_counter_update_withdraws_the_published_part(self, env, monkeypatch):
        from src.data_apps import tables_service, tables_store
        from src.repositories import data_app_tables_repo

        app_row, decl, source_dir = self._declared(env)
        real_repo = data_app_tables_repo()

        class _Flaky:
            failed = False

            def record_append(self, *a, **k):
                if not _Flaky.failed:
                    _Flaky.failed = True
                    raise RuntimeError("postgres went away")
                return real_repo.record_append(*a, **k)

            def __getattr__(self, name):
                return getattr(real_repo, name)

        monkeypatch.setattr(tables_service, "data_app_tables_repo", lambda: _Flaky())
        with pytest.raises(RuntimeError):
            tables_service.append_rows(
                app_row,
                "answers",
                [{"q1": "alice"}],
                submitted_by=None,
                actor_id="owner1",
                via="pat",
                limits=self._limits(),
            )
        assert tables_store.list_parts(source_dir, decl["view_name"]) == [], "the failed request left nothing behind"

        # The client's plain retry now writes the submission exactly once.
        tables_service.append_rows(
            app_row,
            "answers",
            [{"q1": "alice"}],
            submitted_by=None,
            actor_id="owner1",
            via="pat",
            limits=self._limits(),
        )
        assert tables_store.recount(source_dir, decl["view_name"])[0] == 1

    def test_the_same_idempotency_key_replays_instead_of_appending_again(self, env):
        from src.data_apps import tables_store
        from src.repositories import audit_repo

        _app_row, decl, source_dir = self._declared(env)
        client = env["client"]
        url = f"/api/data-apps/{env['slug']}/tables/answers/rows"
        body = {"rows": [{"q1": "alice"}], "idempotency_key": "form-7f3a"}

        first = client.post(url, json=body, headers=_auth(env["owner_token"]))
        assert first.status_code == 200, first.text
        assert first.json()["replayed"] is False and first.json()["rows_written"] == 1

        second = client.post(url, json=body, headers=_auth(env["owner_token"]))
        assert second.status_code == 200, second.text
        assert second.json() == {**first.json(), "replayed": True}
        assert tables_store.recount(source_dir, decl["view_name"])[:1] == (1,), "one row, not two"
        assert len(tables_store.list_parts(source_dir, decl["view_name"])) == 1

        # A different key is a different submission.
        third = client.post(url, json={**body, "idempotency_key": "form-9c21"}, headers=_auth(env["owner_token"]))
        assert third.status_code == 200 and third.json()["replayed"] is False
        assert tables_store.recount(source_dir, decl["view_name"])[0] == 2

        rows, _ = audit_repo().query(action="data_app.table_rows_append", resource=f"data_app:{env['slug']}")
        assert sorted(r["params"]["replayed"] for r in rows) == [False, False, True]

    def test_the_same_idempotency_key_with_another_payload_conflicts(self, env):
        client = env["client"]
        url = f"/api/data-apps/{env['slug']}/tables/answers/rows"
        client.put(
            f"/api/data-apps/{env['slug']}/tables/answers",
            json={"columns": [{"name": "q1", "type": "VARCHAR"}]},
            headers=_auth(env["owner_token"]),
        )
        first = client.post(
            url, json={"rows": [{"q1": "alice"}], "idempotency_key": "form-1"}, headers=_auth(env["owner_token"])
        )
        assert first.status_code == 200, first.text
        conflict = client.post(
            url, json={"rows": [{"q1": "bob"}], "idempotency_key": "form-1"}, headers=_auth(env["owner_token"])
        )
        assert conflict.status_code == 409
        assert conflict.json()["detail"] == {"error": "idempotency_key_conflict"}
        replay = client.post(
            url, json={"rows": [{"q1": "alice"}], "idempotency_key": "form-1"}, headers=_auth(env["owner_token"])
        )
        assert replay.status_code == 200 and replay.json()["replayed"] is True

    def test_an_invalid_idempotency_key_is_the_typed_422(self, env):
        self._declared(env)
        resp = env["client"].post(
            f"/api/data-apps/{env['slug']}/tables/answers/rows",
            json={"rows": [{"q1": "x"}], "idempotency_key": "has spaces"},
            headers=_auth(env["owner_token"]),
        )
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"]["error"] == "invalid_idempotency_key"


class TestAgentAppend:
    def _agent(self, agent_id: str = "ag1", caller: str = "owner1"):
        from app.auth.session_principal import AgentPrincipal

        return AgentPrincipal(
            session_id="s1",
            agent_id=agent_id,
            owner_user_id="owner1",
            owner_email="owner@test.local",
            intersection={},
            caller_user_id=caller,
            caller_email=f"{caller}@test.local",
        )

    def _switch(self, env, on: bool) -> None:
        from app import instance_config

        (env["data_dir"] / "state" / "instance.yaml").write_text(
            yaml.dump({"data_apps": {"enabled": True}, "features": {"agent_data_app_access": on}})
        )
        instance_config._instance_config = None

    def test_only_an_agent_on_the_write_list_appends_and_nothing_else(self, env):
        from app.auth.dependencies import get_current_user
        from src.repositories import audit_repo, data_app_agent_access_repo, data_apps_repo

        client = env["client"]
        base = f"/api/data-apps/{env['slug']}/tables/answers"
        declared = client.put(
            base, json={"columns": [{"name": "q1", "type": "VARCHAR"}]}, headers=_auth(env["owner_token"])
        )
        assert declared.status_code == 201, declared.text
        view = declared.json()["view"]
        env["run_owed_rebuilds"]()
        access = data_app_agent_access_repo()
        self._switch(env, True)

        current = {"user": self._agent()}
        client.app.dependency_overrides[get_current_user] = lambda: current["user"]
        try:
            access.set_access(env["app_id"], enabled=True, agent_ids=["ag1"], set_agents=True, updated_by="owner1")
            assert client.post(f"{base}/rows", json={"rows": [{"q1": "x"}]}).status_code == 403

            access.set_access(
                env["app_id"],
                enabled=None,
                agent_ids=None,
                set_agents=False,
                updated_by="owner1",
                append_agent_ids=["ag1"],
                set_append=True,
            )
            assert client.post(f"{base}/rows", json={"rows": [{"q1": "x"}]}).status_code == 403

            data_apps_repo().record_deploy(env["app_id"], "sha1")
            access.set_access(env["app_id"], enabled=False, agent_ids=[], set_agents=True, updated_by="owner1")
            ok = client.post(f"{base}/rows", json={"rows": [{"q1": "from agent"}]})
            assert ok.status_code == 200, ok.text
            assert ok.json()["rows_written"] == 1

            assert client.put(base, json={"columns": [{"name": "q2", "type": "VARCHAR"}]}).status_code == 403
            assert client.delete(base).status_code == 403
            assert client.get(f"/api/data-apps/{env['slug']}/tables").status_code == 403

            current["user"] = self._agent(agent_id="ag2")
            assert client.post(f"{base}/rows", json={"rows": [{"q1": "x"}]}).status_code == 403

            current["user"] = self._agent(caller="other1")
            assert client.post(f"{base}/rows", json={"rows": [{"q1": "x"}]}).status_code == 403

            current["user"] = self._agent()
            stored = access.set_access(
                env["app_id"],
                enabled=None,
                agent_ids=None,
                set_agents=False,
                updated_by="owner1",
                append_agent_ids=[],
                set_append=True,
            )
            assert stored["append_agent_ids"] == []
            assert client.post(f"{base}/rows", json={"rows": [{"q1": "x"}]}).status_code == 403

            access.set_access(
                env["app_id"],
                enabled=None,
                agent_ids=None,
                set_agents=False,
                updated_by="owner1",
                append_agent_ids=["ag1"],
                set_append=True,
            )
            self._switch(env, False)
            assert client.post(f"{base}/rows", json={"rows": [{"q1": "x"}]}).status_code == 403
        finally:
            client.app.dependency_overrides.pop(get_current_user, None)

        rows, _ = audit_repo().query(action="data_app.table_rows_append", resource=f"data_app:{env['slug']}")
        assert len(rows) == 1
        assert rows[0]["user_id"] == "owner1"
        assert rows[0]["params"]["agent_id"] == "ag1"
        assert rows[0]["params"]["via"] == "agent"
        env["run_owed_rebuilds"]()
        q = client.post(
            "/api/query", json={"sql": f"SELECT q1, _submitted_by FROM {view}"}, headers=_auth(env["admin_token"])
        )
        assert q.status_code == 200, q.text
        assert q.json()["rows"] == [["from agent", "agent:ag1"]]
