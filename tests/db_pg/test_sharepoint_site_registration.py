from __future__ import annotations

import asyncio

import httpx
import pytest

from tests.test_admin_sharepoint import PEM

SITES = "/api/sharepoint/connections/{}/sites"
SITE_URL = "https://contoso.sharepoint.com/sites/Proj"
OTHER_URL = "https://contoso.sharepoint.com/sites/Other"
REFUSED_URL = "https://contoso.sharepoint.com/sites/Nope"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _graph(monkeypatch, refused: dict[str, int] | None = None) -> None:
    from connectors.sharepoint import graph_client as gc

    refused = refused or {}
    sites = {
        "/v1.0/sites/contoso.sharepoint.com:/sites/Proj": ("s-proj", "Proj", SITE_URL),
        "/v1.0/sites/contoso.sharepoint.com:/sites/Other": ("s-other", "Other", OTHER_URL),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "tok"})
        if path in refused:
            return httpx.Response(refused[path], json={"error": {"code": "x"}})
        if path in sites:
            site_id, name, url = sites[path]
            return httpx.Response(200, json={"id": site_id, "displayName": name, "webUrl": url})
        if path.endswith("/drives"):
            return httpx.Response(200, json={"value": [{"id": "b!drive-" + path.split("/")[3], "name": "Docs"}]})
        return httpx.Response(403, json={"error": {"code": "accessDenied"}})

    monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", PEM)
    monkeypatch.setattr(
        gc, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=10)
    )


@pytest.fixture
def registration(seeded_app_both, monkeypatch):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("service accounts are Postgres-only")
    from app import switches
    from app.api.tokens import CreateTokenRequest, mint_pat
    from app.auth.token_scopes import sharepoint_sites_scope
    from src.repositories import user_groups_repo, users_repo

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "sharepoint_site_registration" or real(name))
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
    client = seeded_app_both["client"]
    admin = _auth(seeded_app_both["admin_token"])
    created = client.post(
        "/api/admin/source-connections",
        json={"name": "sp-reg", "source_type": "sharepoint", "config": {"tenant_id": "t", "client_id": "c"}},
        headers=admin,
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["id"]
    group = user_groups_repo().create(name="site-readers", description="test", created_by="test")
    tokens = {}
    for account in ("registrar-bot", "stranger-bot"):
        users_repo().create_service_account(id=account, email=f"{account}@service.local", name=account)
        request = CreateTokenRequest(name=account)
        tokens[account] = mint_pat(
            account, f"{account}@service.local", request, scopes=[sharepoint_sites_scope(connection_id)]
        ).token
    set_up = client.put(
        f"/api/admin/sharepoint/connections/{connection_id}/site-registration",
        json={"service_account_ids": ["registrar-bot"], "group_ids": [group["id"]]},
        headers=admin,
    )
    assert set_up.status_code == 200, set_up.text
    return {
        "client": client,
        "connection_id": connection_id,
        "group_id": group["id"],
        "registrar": _auth(tokens["registrar-bot"]),
        "stranger": _auth(tokens["stranger-bot"]),
        "admin": admin,
    }


def test_registrar_adds_lists_and_is_fenced(registration, monkeypatch):
    from app.resource_types import ResourceType
    from src.repositories import file_corpora_repo, resource_grants_repo

    _graph(monkeypatch, refused={"/v1.0/sites/contoso.sharepoint.com:/sites/Nope": 403})
    client, cid, headers = registration["client"], registration["connection_id"], registration["registrar"]

    first = client.post(SITES.format(cid), json={"site_url": SITE_URL + "/Shared%20Documents"}, headers=headers)
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["site_id"] == "s-proj" and body["created"] is True
    assert file_corpora_repo().get(body["collection_id"])["name"] == "Proj"
    granted = resource_grants_repo().list_all(resource_type=ResourceType.COLLECTION.value)
    assert any(g["resource_id"] == body["collection_id"] and g["group_id"] == registration["group_id"] for g in granted)

    for grant in resource_grants_repo().list_all(resource_type=ResourceType.COLLECTION.value):
        if grant["resource_id"] == body["collection_id"]:
            resource_grants_repo().delete(grant["id"])
    again = client.post(SITES.format(cid), json={"site_url": SITE_URL}, headers=headers)
    assert again.status_code == 200 and again.json()["created"] is False
    regranted = resource_grants_repo().list_all(resource_type=ResourceType.COLLECTION.value)
    assert not any(g["resource_id"] == body["collection_id"] for g in regranted)
    assert again.json()["collection_id"] == body["collection_id"]

    refused = client.post(SITES.format(cid), json={"site_url": REFUSED_URL}, headers=headers)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "site_not_granted"

    listed = client.get(SITES.format(cid), headers=headers)
    assert [item["site_id"] for item in listed.json()["items"]] == ["s-proj"]

    assert client.get(SITES.format(cid), headers=registration["stranger"]).status_code == 403
    assert client.get(f"/api/admin/sharepoint/connections/{cid}/scopes", headers=headers).status_code in (401, 403)
    assert client.get(SITES.format(cid), headers=registration["admin"]).status_code == 200


def test_remove_purges_the_site(registration, monkeypatch):
    from src.repositories import corpus_files_repo, file_corpora_repo, source_connections_repo

    _graph(monkeypatch)
    client, cid, headers = registration["client"], registration["connection_id"], registration["registrar"]
    added = client.post(SITES.format(cid), json={"site_url": SITE_URL}, headers=headers).json()
    collection_id = added["collection_id"]
    file_id = corpus_files_repo().add(
        corpus_id=collection_id, filename="a.md", sha256="0" * 64, file_type="md", size_bytes=1, storage_path=None
    )

    library_url = "contoso.sharepoint.com/sites/Proj/Shared%20Documents/Forms/AllItems.aspx"
    removed = client.delete(SITES.format(cid), params={"site_url": library_url}, headers=headers)
    assert removed.status_code == 200, removed.text
    assert removed.json()["files_purged"] == 1
    assert corpus_files_repo().get(file_id) is None
    assert file_corpora_repo().get(collection_id) is None
    scopes = (source_connections_repo().get(cid)["config"] or {}).get("scopes") or []
    assert not any(s.get("source_scope_id") == "s-proj" for s in scopes)
    assert client.get(SITES.format(cid), headers=headers).json()["items"] == []
    missing = client.delete(SITES.format(cid), params={"site_id": "s-proj"}, headers=headers)
    assert missing.status_code == 404
    kept = client.put(
        f"/api/admin/sharepoint/connections/{cid}/site-registration",
        json={"service_account_ids": ["registrar-bot"], "group_ids": [registration["group_id"]]},
        headers=registration["admin"],
    )
    assert kept.status_code == 200
    ledger = source_connections_repo().get(cid)["config"]["site_registration"]["purged"]
    assert [entry["collection_id"] for entry in ledger] == [collection_id]
    for _ in range(2):
        again = client.post(SITES.format(cid), json={"site_url": SITE_URL}, headers=headers)
        assert again.status_code == 201, again.text
        assert again.json()["collection_id"] != collection_id
        assert client.delete(SITES.format(cid), params={"site_id": "s-proj"}, headers=headers).status_code == 200


def test_crawl_purges_only_a_confirmed_revoked_grant(registration, monkeypatch):
    from connectors.sharepoint import site_registration
    from src.repositories import file_corpora_repo, source_connections_repo

    _graph(monkeypatch)
    client, cid, headers = registration["client"], registration["connection_id"], registration["registrar"]
    proj = client.post(SITES.format(cid), json={"site_url": SITE_URL}, headers=headers).json()
    other = client.post(SITES.format(cid), json={"site_url": OTHER_URL}, headers=headers).json()
    connection = source_connections_repo().get(cid)
    failed = site_registration.registered_sites(connection)

    _graph(monkeypatch, refused={"/v1.0/sites/contoso.sharepoint.com:/sites/Other": 503})
    check = asyncio.run(site_registration.purge_revoked_sites(connection, failed, scopes_attempted=3))
    assert check is not None
    assert check.purged == [] and {k["site_id"] for k in check.kept} == {"s-proj", "s-other"}

    _graph(
        monkeypatch,
        refused={
            "/v1.0/sites/contoso.sharepoint.com:/sites/Proj": 403,
            "/v1.0/sites/contoso.sharepoint.com:/sites/Other": 404,
        },
    )
    wizard_scope = {"source_scope_id": "b!wizard-drive", "collection_id": "c-wizard"}
    errors = [{"scope": "s-proj"}, {"scope": "s-other"}]
    mixed = asyncio.run(site_registration.check_revoked_after_crawl(connection, [*failed, wizard_scope], errors))
    assert mixed is not None and mixed.purged == [] and len(mixed.held) == 2
    held = asyncio.run(site_registration.purge_revoked_sites(connection, failed, scopes_attempted=2))
    assert held is not None
    assert held.purged == [] and len(held.held) == 2
    assert file_corpora_repo().get(proj["collection_id"]) is not None

    _graph(monkeypatch, refused={"/v1.0/sites/contoso.sharepoint.com:/sites/Proj": 403})
    revoked = asyncio.run(site_registration.purge_revoked_sites(connection, failed, scopes_attempted=2))
    assert revoked is not None
    assert [p["site_id"] for p in revoked.purged] == ["s-proj"]
    assert file_corpora_repo().get(proj["collection_id"]) is None
    assert file_corpora_repo().get(other["collection_id"]) is not None


def test_registration_needs_a_preset_group(registration, monkeypatch):
    _graph(monkeypatch)
    client, cid = registration["client"], registration["connection_id"]
    cleared = client.put(
        f"/api/admin/sharepoint/connections/{cid}/site-registration",
        json={"service_account_ids": ["registrar-bot"], "group_ids": []},
        headers=registration["admin"],
    )
    assert cleared.status_code == 200
    refused = client.post(SITES.format(cid), json={"site_url": SITE_URL}, headers=registration["registrar"])
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "no_preset_groups"
    assert client.get(SITES.format(cid), headers=registration["registrar"]).json()["items"] == []


def test_registrar_token_is_bound_to_its_connection(registration, monkeypatch):
    _graph(monkeypatch)
    client, admin = registration["client"], registration["admin"]
    other = client.post(
        "/api/admin/source-connections",
        json={"name": "sp-other", "source_type": "sharepoint", "config": {"tenant_id": "t", "client_id": "c"}},
        headers=admin,
    ).json()["id"]
    named = client.put(
        f"/api/admin/sharepoint/connections/{other}/site-registration",
        json={"service_account_ids": ["registrar-bot"], "group_ids": [registration["group_id"]]},
        headers=admin,
    )
    assert named.status_code == 200
    headers = registration["registrar"]
    assert client.get(SITES.format(registration["connection_id"]), headers=headers).status_code == 200
    assert client.get(SITES.format(other), headers=headers).status_code in (401, 403)
    refused = client.post(SITES.format(other), json={"site_url": SITE_URL}, headers=headers)
    assert refused.status_code in (401, 403)


def test_next_crawl_drops_cursors_a_running_crawl_restored(registration, monkeypatch):
    from connectors.sharepoint import site_registration
    from connectors.sharepoint.crawler import load_state, save_state

    _graph(monkeypatch)
    client, cid, headers = registration["client"], registration["connection_id"], registration["registrar"]
    client.post(SITES.format(cid), json={"site_url": SITE_URL}, headers=headers)
    stale = load_state(cid)
    stale.setdefault("delta_links", {})["b!drive-s-proj"] = "https://graph.example/delta?token=1"
    save_state(cid, stale)
    assert client.delete(SITES.format(cid), params={"site_id": "s-proj"}, headers=headers).status_code == 200
    assert "b!drive-s-proj" not in (load_state(cid).get("delta_links") or {})
    save_state(cid, stale)
    site_registration.sweep_purged_leftovers(cid)
    assert "b!drive-s-proj" not in (load_state(cid).get("delta_links") or {})


def test_registrar_token_name_from_an_odd_connection_name_is_plain_and_bounded(registration):
    from src.repositories import access_token_repo, source_connections_repo

    client, admin = registration["client"], registration["admin"]
    odd = client.post(
        "/api/admin/source-connections",
        json={"name": "sales", "source_type": "sharepoint", "config": {"tenant_id": "t", "client_id": "c"}},
        headers=admin,
    )
    assert odd.status_code == 201, odd.text
    cid = odd.json()["id"]
    source_connections_repo().update(cid, name="sales\u202e\nteam" + "z" * 300)
    named = client.put(
        f"/api/admin/sharepoint/connections/{cid}/site-registration",
        json={"service_account_ids": ["registrar-bot"], "group_ids": [registration["group_id"]]},
        headers=admin,
    )
    assert named.status_code == 200, named.text

    minted = client.post(
        f"/api/admin/sharepoint/connections/{cid}/site-registration/tokens",
        json={"service_account_id": "registrar-bot"},
        headers=admin,
    )

    assert minted.status_code == 201, minted.text
    name = access_token_repo().get_by_id(minted.json()["id"])["name"]
    assert len(name) == 200
    assert name.startswith("SharePoint site registration: sales team")
