from __future__ import annotations

import base64
import hashlib
import re
import time
import uuid
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute

from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

pytestmark = pytest.mark.pg_only

MARKER = "PRIVATE-PLAN-MARKER"
ROUTE_PARAM = re.compile(r"\{(\w+)(?::\w+)?\}")


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr("src.artifacts.access_request_notify.notify_owner", lambda request_id: None)
    monkeypatch.setattr("src.artifacts.share_notify.notify_new_grantees", lambda artifact, diff, *, sharer: None)


def _admin_pat(surface: str) -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token("admin1", "admin@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id="admin1",
        name=f"{surface}-pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return _auth(token)


def _issued_token(claims: dict) -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import oauth_clients_repo

    token = create_access_token(
        "admin1",
        "admin@test.com",
        expires_delta=timedelta(hours=1),
        token_id=uuid.uuid4().hex,
        typ="session",
        extra_claims=claims,
    )
    oauth_clients_repo().save_access_token(
        token=token,
        client_id="test-connector",
        scopes=[],
        expires_at=int(time.time()) + 3600,
        subject="admin1",
    )
    return _auth(token)


def _connector_token() -> dict:
    return _issued_token({"scope": "mcp-oauth"})


def _kai_engine_token() -> dict:
    return _issued_token({"scope": "mcp-oauth", "chat_session_id": "session-1"})


def _closed_sandbox_token() -> dict:
    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM

    return _issued_token({"scope": "chat", "chat_session_id": "session-2", ADMIN_GATE_CLOSED_CLAIM: True})


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    client = seeded_app_both["client"]
    owner = _auth(seeded_app_both["analyst_token"])
    created = client.post(
        "/api/artifacts",
        json={"markdown": f"# {MARKER}\n\nbody", "title": MARKER},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    return {
        "client": client,
        "owner": owner,
        "session": _auth(seeded_app_both["admin_token"]),
        "other": _auth(_other_user(state_backend)),
        "artifact": created.json(),
    }


@pytest.mark.parametrize(
    "credential",
    [lambda: _admin_pat("stack"), _connector_token, _kai_engine_token, _closed_sandbox_token],
    ids=["stack_pat", "connector", "kai_engine", "closed_sandbox"],
)
def test_stack_admin_cannot_read_or_change_someone_elses_private_artifact(env, credential):
    client, artifact_id = env["client"], env["artifact"]["id"]
    stack = credential()

    assert client.get(f"/api/artifacts/{artifact_id}", headers=stack).status_code == 404
    assert client.get(f"/api/artifacts/{artifact_id}/content", headers=stack).status_code == 404
    refused_list = client.get("/api/artifacts", params={"view": "instance"}, headers=stack)
    assert refused_list.status_code == 403
    assert refused_list.json()["detail"]["error"] == "admin_required"
    assert MARKER not in client.get("/api/artifacts", headers=stack).text
    assert (
        client.patch(f"/api/artifacts/{artifact_id}", json={"readership_enabled": True}, headers=stack).status_code
        == 404
    )
    share = client.put(f"/api/sharing/artifact/{artifact_id}", json={"group_ids": ["everyone"]}, headers=stack)
    assert share.status_code == 404
    assert client.get(f"/api/sharing/artifact/{artifact_id}", headers=env["owner"]).json()["group_ids"] == []


def test_stack_pat_cannot_see_or_approve_access_requests(env):
    client, artifact = env["client"], env["artifact"]
    stack = _admin_pat("stack")

    request = client.post(
        "/api/artifacts/access-requests",
        json={"share_id": artifact["share_id"], "message": "please"},
        headers=stack,
    )
    assert request.status_code == 201, request.text
    assert MARKER not in client.get("/api/artifacts/access-requests", headers=stack).text
    decision = client.post(
        f"/api/artifacts/access-requests/{request.json()['id']}/decision",
        json={"decision": "approve"},
        headers=stack,
    )
    assert decision.status_code == 404
    assert client.get(f"/api/sharing/artifact/{artifact['id']}", headers=env["owner"]).json()["users"] == []


@pytest.mark.parametrize("credential", ["session", "full_pat"])
def test_full_admin_credential_keeps_the_admin_level(env, credential):
    client, artifact_id = env["client"], env["artifact"]["id"]
    admin = env["session"] if credential == "session" else _admin_pat("all")

    assert client.get(f"/api/artifacts/{artifact_id}/content", headers=admin).status_code == 200
    assert MARKER in client.get("/api/artifacts", params={"view": "instance"}, headers=admin).text
    assert (
        client.patch(f"/api/artifacts/{artifact_id}", json={"readership_enabled": True}, headers=admin).status_code
        == 200
    )
    share = client.put(f"/api/sharing/artifact/{artifact_id}", json={"group_ids": ["everyone"]}, headers=admin)
    assert share.status_code == 200, share.text


def test_every_artifact_route_treats_a_stack_admin_like_a_person_without_access(env, shared_app, monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda *args, **kwargs: True)
    client, artifact_id = env["client"], env["artifact"]["id"]
    stack = _admin_pat("stack")
    routes = sorted(
        (method, route.path)
        for route in shared_app.routes
        if isinstance(route, APIRoute)
        and route.path.startswith("/api/")
        and not route.path.startswith("/api/admin/")
        and ("artifact_id" in route.param_convertors or route.path.startswith("/api/sharing/{resource_type}/"))
        for method in route.methods - {"HEAD", "OPTIONS"}
    )
    assert ("GET", "/api/artifacts/{artifact_id}") in routes
    fill = {"artifact_id": artifact_id, "resource_id": artifact_id, "resource_type": "artifact"}

    wider = []
    for method, path in routes:
        url = ROUTE_PARAM.sub(lambda m: fill.get(m[1], "1"), path)
        as_person = client.request(method, url, json={}, headers=env["other"])
        as_stack_admin = client.request(method, url, json={}, headers=stack)
        if as_stack_admin.status_code != as_person.status_code or MARKER in as_stack_admin.text:
            wider.append((method, path, as_person.status_code, as_stack_admin.status_code))
    assert wider == []


def _public(env) -> dict:
    created = env["client"].post(
        "/api/artifacts",
        json={"markdown": "# public\n\nbody", "title": "Public plan", "visibility": "public"},
        headers=env["owner"],
    )
    assert created.status_code == 201, created.text
    return created.json()


def _audit_params(action: str, key: str) -> list[dict]:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action)
    return [params for params in (row.get("params") or {} for row in rows) if key in params]


def test_overview_sections_answer_admins_only_and_match_usage(env):
    from app.services.artifacts_overview import SECTIONS, reset_cache

    reset_cache()
    client = env["client"]
    _public(env)
    assert client.get("/api/admin/artifacts/overview", headers=env["owner"]).status_code == 403
    assert client.get("/api/admin/artifacts/overview", params={"window": 5}, headers=env["session"]).status_code == 422
    bodies = {}
    for section in SECTIONS:
        response = client.get(
            "/api/admin/artifacts/overview", params={"section": section, "window": 30}, headers=env["session"]
        )
        assert response.status_code == 200, (section, response.text)
        bodies[section] = response.json()
        assert bodies[section]["section"] == section and bodies[section]["as_of"]
    usage = client.get("/api/admin/artifacts/usage", headers=env["session"]).json()["instance"]
    tiles = bodies["usage"]["tiles"]
    assert (tiles["artifacts"], tiles["versions"], tiles["recorded_version_bytes"]) == (
        usage["artifacts"],
        usage["versions"],
        usage["bytes"],
    )
    assert bodies["exposure"]["tiles"]["public_link_active"]["without_password"] == 1
    conditions = {row["id"]: row for row in bodies["attention"]["conditions"]}
    assert conditions["public_links_without_password"]["count"] == 1


def test_admin_turns_off_a_public_link_without_widening_access(env):
    from app.services.artifacts_overview import reset_cache
    from src.repositories import artifacts_repo

    reset_cache()
    client = env["client"]
    artifact = _public(env)
    path = f"/api/admin/artifacts/{artifact['id']}/public-link/off"
    before = artifacts_repo().get(artifact["id"])
    assert client.post(path, json={"reason": "leaked"}, headers=env["owner"]).status_code == 403
    assert client.post(path, json={"reason": "   "}, headers=env["session"]).status_code == 422

    reason = "Shared outside by mistake"
    response = client.post(path, json={"reason": reason}, headers=env["session"])
    assert response.status_code == 200, response.text
    assert response.json()["public_link_active"] is False

    after = artifacts_repo().get(artifact["id"])
    assert (after["visibility"], after["instance_audience"]) == ("instance", "shared")
    assert after["share_id"] != before["share_id"]
    [params] = _audit_params("artifact.public_link.admin_off", "reason_chars")
    assert params["reason_chars"] == len(reason) and params["reason_ref"]
    assert reason not in str(params)
    again = client.post(path, json={"reason": reason}, headers=env["session"])
    assert again.status_code == 409


def test_admin_retries_failed_previews_of_current_versions(env):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import artifact_previews_repo

    artifact = env["artifact"]
    previews = artifact_previews_repo()
    previews.enqueue(artifact["id"], 1, "new_version")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_previews SET status = 'failed', attempts = 3 WHERE artifact_id = :a"),
            {"a": artifact["id"]},
        )
    client = env["client"]
    path = "/api/admin/artifacts/previews/retry-failed"
    assert client.post(path, json={"reason": "stuck"}, headers=env["owner"]).status_code == 403

    response = client.post(path, json={"reason": "stuck renders"}, headers=env["session"])
    assert response.status_code == 200, response.text
    assert response.json() == {"requeued": 1, "remaining": 0, "cap": 500}
    row = previews.get(artifact["id"], 1)
    assert (row["status"], row["attempts"]) == ("queued", 0)
    assert client.post(path, json={"reason": "again"}, headers=env["session"]).json()["requeued"] == 0
    assert [p["requeued"] for p in _audit_params("artifact.preview.admin_retry", "requeued")] in ([0, 1], [1, 0])


INVENTORY = "/api/admin/artifacts/inventory"


def _sql(statement: str, **params) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text(statement), params)


def _create(env, title: str, markdown: str | None = None, **extra) -> dict:
    created = env["client"].post(
        "/api/artifacts",
        json={"markdown": markdown or f"# {title}\n\nbody", "title": title, **extra},
        headers=env["owner"],
    )
    assert created.status_code == 201, created.text
    return created.json()


def _inventory(env, headers=None, **params) -> dict:
    response = env["client"].get(INVENTORY, params={"limit": 200, **params}, headers=headers or env["session"])
    assert response.status_code == 200, response.text
    return response.json()


def _rows(body: dict) -> dict[str, dict]:
    return {row["artifact_id"]: row for row in body["data"]}


def _csv(env, headers=None, **params) -> list[dict]:
    import csv
    import io

    response = env["client"].get(INVENTORY, params={**params, "format": "csv"}, headers=headers or env["session"])
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    text = response.content.decode("utf-8")
    assert text.startswith("﻿")
    return list(csv.DictReader(io.StringIO(text[1:])))


def test_inventory_counts_each_artifact_once_and_shares_only_what_is_live(env, monkeypatch):
    from app.services.artifacts_overview import reset_cache
    from src.artifacts.transfer_import import new_artifact_id
    from src.grant_scopes import EVERYONE, carrier_group_id
    from src.repositories import artifacts_repo, resource_grants_repo, user_groups_repo, users_repo

    reset_cache()
    client, shared = env["client"], env["artifact"]["id"]
    for name in ("Finance", "Sales"):
        group = user_groups_repo().create(name=f"{name} {uuid.uuid4().hex[:6]}", created_by="test")
        _sql(
            "INSERT INTO artifact_grants (artifact_id, group_id, level) VALUES (:a, :g, 'read')",
            a=shared,
            g=group["id"],
        )
    for user_id in ("admin1", "other1"):
        _sql(
            "INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, :u, 'read')",
            a=shared,
            u=user_id,
        )
    for minutes, user_id in ((5, "other1"), (40, "other1"), (90, "admin1")):
        _sql(
            "INSERT INTO artifact_reads (id, artifact_id, version_number, user_id, named, read_at, window_bucket)"
            " VALUES (:id, :a, 1, :u, true, now() - make_interval(mins => :m), now() - make_interval(mins => :m))",
            id=uuid.uuid4().hex,
            a=shared,
            u=user_id,
            m=minutes,
        )
    _sql(
        "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key, finalized_at)"
        " SELECT artifact_id, 2, 'live', title, source_type, html_key, now() FROM artifact_versions"
        " WHERE artifact_id = :a AND number = 1",
        a=shared,
    )
    _sql(
        "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key)"
        " SELECT artifact_id, 3, 'reserved', title, source_type, html_key FROM artifact_versions"
        " WHERE artifact_id = :a AND number = 1",
        a=shared,
    )
    both = _public(env)["id"]
    carrier = carrier_group_id()
    assert carrier
    resource_grants_repo().create(
        group_id=carrier, resource_type="artifact", resource_id=both, assigned_by="test", scope=EVERYONE
    )
    ended = _create(env, "Ended link", visibility="public")["id"]
    _sql(
        "INSERT INTO artifact_access_ends (artifact_id, target_kind, target_id, ends_at, schedule_id)"
        " VALUES (:a, 'public_link', '', now() - interval '1 hour', :s)",
        a=ended,
        s=str(uuid.uuid4()),
    )
    _sql(
        "INSERT INTO artifact_guests (id, artifact_id, email_canonical, display_name, level, expires_at)"
        " VALUES (:id, :a, 'guest@example.com', 'Guest', 'read', now() - interval '1 day')",
        id=uuid.uuid4().hex,
        a=ended,
    )
    trashed = _create(env, "Binned", visibility="public")["id"]
    brain = _create(env, "Company page")["id"]
    _sql("UPDATE artifacts SET origin = 'brain' WHERE id = :a", a=brain)
    monkeypatch.setattr(
        "src.brain_pages.access.brain_sharings", lambda ids: {str(i): {"level": "everyone"} for i in ids}
    )
    monkeypatch.setattr("src.brain_pages.access.readable_brain_ids", lambda subject: frozenset())
    monkeypatch.setattr("src.brain_pages.sync.enabled", lambda: True)
    importing = new_artifact_id()
    with artifacts_repo().engine.begin() as conn:
        artifacts_repo().create_import_operation(
            conn,
            artifact_id=importing,
            owner_user_id="analyst1",
            title="Coming in",
            visibility="instance",
            instance_audience="shared",
            reader_menu=True,
            digest=None,
            lease_seconds=600,
            progress={},
            imported_from=None,
        )
    leaver = _create(env, "Left behind")["id"]
    _sql("UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = :a", a=trashed)
    _sql("UPDATE artifacts SET created_at = now() - interval '40 days' WHERE id = :a", a=importing)
    users_repo().create(id="gone1", email="gone@test.com", name="Gone")
    _sql("UPDATE users SET active = false WHERE id = 'gone1'")
    _sql("UPDATE artifacts SET owner_user_id = 'gone1' WHERE id = :a", a=leaver)
    _create(env, "Plain notes", markdown="# Plain notes\n\nZEBRAWORD lives only in the body")

    assert client.get(INVENTORY, headers=env["owner"]).status_code == 403
    body = _inventory(env)
    rows = _rows(body)
    assert body["total"] == len(rows) == 8 and body["has_more"] is False and body["next_cursor"] is None
    row = rows[shared]
    assert (row["opens"], row["readers"]) == (3, 2)
    assert (row["groups"], row["people"], row["sharing"]) == (True, True, "groups")
    assert row["last_version"]["number"] == 2 and row["last_opened_at"] and row["title"] == MARKER
    assert (rows[both]["sharing"], rows[both]["everyone"], rows[both]["public_link"]) == ("public_link", True, True)
    assert both in _rows(_inventory(env, sharing="everyone"))
    assert (rows[ended]["public_link"], rows[ended]["guests"], rows[ended]["sharing"]) == (False, False, "private")
    assert rows[trashed]["status"] == "trashed" and rows[importing]["import_state"] == "importing"
    assert (rows[trashed]["public_link"], rows[trashed]["public_link_password"], rows[trashed]["sharing"]) == (
        False,
        False,
        "private",
    )
    assert trashed not in _rows(_inventory(env, sharing="public_link"))
    assert (rows[brain]["sharing"], rows[brain]["everyone"], rows[brain]["title_hidden"]) == ("everyone", True, True)
    assert brain in _rows(_inventory(env, sharing="everyone"))
    monkeypatch.setattr("src.brain_pages.sync.enabled", lambda: False)
    switched_off = _rows(_inventory(env))[brain]
    assert (switched_off["sharing"], switched_off["everyone"], switched_off["groups"]) == ("private", False, False)
    assert brain not in _rows(_inventory(env, sharing="everyone"))
    monkeypatch.setattr("src.brain_pages.sync.enabled", lambda: True)
    assert set(_rows(_inventory(env, owner="GONE@test.com"))) == {leaver}
    assert set(_rows(_inventory(env, owner="gone1"))) == {leaver}
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    denied = _rows(_inventory(env))[both]
    assert (denied["public_link"], denied["public_link_password"], denied["sharing"]) == (False, False, "everyone")
    assert both not in _rows(_inventory(env, sharing="public_link"))
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    assert rows[leaver]["owner"]["state"] == "deactivated" and rows[shared]["owner"]["state"] == "active"
    assert _inventory(env, q="ZEBRAWORD")["total"] == 0
    assert set(_rows(_inventory(env, min_age_days=30))) == {importing}
    assert _inventory(env, sharing="")["total"] == 0
    for direction in ("asc", "desc"):
        ordered = _inventory(env, sort="last_opened", direction=direction)["data"]
        assert ordered[0]["artifact_id"] == shared and all(r["last_opened_at"] is None for r in ordered[1:])
    seen: list[str] = []
    cursor = None
    while True:
        reset_cache()
        page = _inventory(env, limit=2, **({"cursor": cursor} if cursor else {}))
        seen.extend(r["artifact_id"] for r in page["data"])
        cursor = page["next_cursor"]
        if not page["has_more"]:
            break
    assert len(seen) == len(set(seen)) and sorted(seen) == sorted(rows)


def test_inventory_shows_every_title_to_an_admin_but_never_content(env, super_admin_on):
    from app.services.artifacts_overview import reset_cache

    reset_cache()
    super_admin_on(["root@test.com"])
    client, artifact_id = env["client"], env["artifact"]["id"]
    row = _rows(_inventory(env))[artifact_id]
    assert (row["title"], row["title_hidden"]) == (MARKER, False)
    content = client.get(f"/api/artifacts/{artifact_id}/content", headers=env["session"])
    assert content.status_code in (403, 404) and MARKER not in content.text


def _service_filters(**overrides):
    from app.services.artifacts_overview import inventory_filters

    values = {
        "window": 30,
        "q": "",
        "sharing": None,
        "guests": None,
        "owner_state": None,
        "owner": None,
        "status": None,
        "kind": None,
        "live_data": None,
        "max_opens": None,
        "inactive_days": None,
        "min_age_days": None,
        "sort": "last_activity",
        "direction": "desc",
    }
    return inventory_filters(**{**values, **overrides})


def test_agent_credentials_see_titles_and_a_hidden_caller_cannot_probe_them(env):
    from app.services.artifacts_overview import inventory_csv, inventory_page, reset_cache

    artifact_id = env["artifact"]["id"]
    stack = _admin_pat("stack")
    closed = {"id": "admin1", "email": "admin@test.com", "is_admin": True, "admin_gate_closed": True}
    for hidden_first in (True, False):
        reset_cache()
        if hidden_first:
            hidden = inventory_page(closed, _service_filters(), 200, None)
            agent = _inventory(env, headers=stack)
        else:
            agent = _inventory(env, headers=stack)
            hidden = inventory_page(closed, _service_filters(), 200, None)
        assert agent["titles_shown"] is True and _rows(agent)[artifact_id]["title"] == MARKER
        assert hidden["titles_shown"] is False and MARKER not in str(hidden)
        hidden_row = _rows(hidden)[artifact_id]
        assert (hidden_row["title"], hidden_row["title_hidden"]) == ("Hidden artifact", True)
    assert inventory_page(closed, _service_filters(q=MARKER), 200, None)["total"] == 0
    assert inventory_page(closed, _service_filters(q=artifact_id), 200, None)["total"] == 1
    assert MARKER not in str(inventory_page(closed, _service_filters(sort="title"), 200, None))
    exported = "".join(inventory_csv(closed, _service_filters()).lines)
    assert MARKER not in exported and artifact_id in exported
    assert _inventory(env, headers=stack, q=MARKER)["total"] == 1


def test_inventory_csv_guards_formulas_caps_rows_and_cursors_cannot_be_reused(env, monkeypatch):
    from app.services import artifacts_overview
    from app.services.artifacts_overview import reset_cache

    reset_cache()
    client = env["client"]
    formula = '=HYPERLINK("http://example.com","x")'
    injected = _create(env, formula)["id"]
    public = _public(env)["id"]
    exported = {r["artifact_id"]: r for r in _csv(env)}
    assert exported[injected]["title"] == "'" + formula
    assert exported[injected]["opens_recorded"] in ("true", "false") and exported[injected]["as_of"]
    paged_csv = client.get(INVENTORY, params={"format": "csv", "limit": 1}, headers=env["session"])
    assert paged_csv.status_code == 422 and paged_csv.json()["detail"]["error"] == "csv_not_paged"
    monkeypatch.setattr(artifacts_overview, "INVENTORY_CSV_CAP", 1)
    capped = client.get(INVENTORY, params={"format": "csv"}, headers=env["session"])
    assert capped.status_code == 422 and capped.json()["detail"]["error"] == "too_many_rows"

    first = _inventory(env, limit=1, sort="title")
    assert first["has_more"] is True
    sealed = first["next_cursor"]
    title_key = first["data"][0]["title"].casefold()
    assert title_key not in sealed.casefold()
    assert title_key.encode() not in base64.urlsafe_b64decode(sealed + "=" * (-len(sealed) % 4)).lower()
    flipped = sealed[:-6] + ("A" if sealed[-6] != "A" else "B") + sealed[-5:]
    for bad in ("not a cursor", sealed + "!!!!", flipped):
        tampered = client.get(INVENTORY, params={"cursor": bad, "sort": "title"}, headers=env["session"])
        assert tampered.status_code == 422 and tampered.json()["detail"]["error"] == "invalid_cursor"
    other = client.get(INVENTORY, params={"cursor": first["next_cursor"], "sort": "opens"}, headers=env["session"])
    assert other.status_code == 422 and other.json()["detail"]["error"] == "cursor_mismatch"
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    policy = client.get(INVENTORY, params={"cursor": first["next_cursor"], "sort": "title"}, headers=env["session"])
    assert policy.status_code == 422 and policy.json()["detail"]["error"] == "cursor_mismatch"
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    by_activity = _inventory(env, limit=1)
    fingerprint, _key, last_id = artifacts_overview._decode_cursor(by_activity["next_cursor"])
    naive = artifacts_overview._encode_cursor(fingerprint, "2026-01-01", last_id)
    no_zone = client.get(INVENTORY, params={"cursor": naive}, headers=env["session"])
    assert no_zone.status_code == 422 and no_zone.json()["detail"]["error"] == "invalid_cursor"
    long_title = _create(env, "東" * 500)["id"]
    reset_cache()
    top = _inventory(env, sort="title", direction="desc", limit=1)
    assert top["data"][0]["artifact_id"] == long_title
    after_long = _inventory(env, sort="title", direction="desc", limit=1, cursor=top["next_cursor"])
    assert after_long["data"] and after_long["data"][0]["artifact_id"] != long_title
    before = _rows(_inventory(env))[public]
    assert before["public_link"] is True
    off = client.post(
        f"/api/admin/artifacts/{public}/public-link/off", json={"reason": "leaked"}, headers=env["session"]
    )
    assert off.status_code == 200, off.text
    assert _rows(_inventory(env))[public]["public_link"] is False
    later = _inventory(env, cursor=first["next_cursor"], sort="title", limit=1)
    assert later["data"] and later["data"][0]["artifact_id"] != first["data"][0]["artifact_id"]
    monkeypatch.setattr(artifacts_overview, "cache_seconds", lambda: 0)
    paged = _inventory(env, limit=1, sort="title")
    second = _inventory(env, limit=1, sort="title", cursor=paged["next_cursor"])
    assert second["data"] and second["data"][0]["artifact_id"] != paged["data"][0]["artifact_id"]
    assert paged["csv_row_cap"] == artifacts_overview.INVENTORY_CSV_CAP
    logged = _audit_params("artifact.admin.inventory", "titles_shown")
    assert logged and all("q" not in p and formula not in str(p) and MARKER not in str(p) for p in logged)
    assert {p["format"] for p in logged} == {"json", "csv"}
