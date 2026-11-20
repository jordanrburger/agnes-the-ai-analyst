from __future__ import annotations

import base64
import json
import threading
import time
from http.server import ThreadingHTTPServer

import httpx
import pytest

from scripts.dev.directory_mocks.__main__ import make_handler
from scripts.dev.directory_mocks.state import Mock
from scripts.dev.directory_mocks.transport import mock_client

GRAPH = "https://graph.microsoft.com/v1.0"
OKTA = "https://lumen.okta.example"
GOOGLE = "https://admin.googleapis.com/admin/directory/v1"


def _segment(value: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


def _assertion(audience: str) -> str:
    claims = {"iss": "0oa1", "sub": "0oa1", "aud": audience, "exp": int(time.time()) + 300}
    return ".".join([_segment({"alg": "RS256", "kid": "k1"}), _segment(claims), "c2ln"])


def _google_assertion() -> str:
    claims = {
        "iss": "sa@lumen-labs.example",
        "sub": "admin@lumen-labs.example",
        "scope": "https://www.googleapis.com/auth/admin.directory.user.readonly",
        "aud": "https://oauth2.googleapis.com/token",
    }
    return ".".join([_segment({"alg": "RS256"}), _segment(claims), "c2ln"])


def _entra_token(client: httpx.Client) -> dict:
    response = client.post(
        "https://login.microsoftonline.com/tenant/oauth2/v2.0/token",
        data={
            "grant_type": "client_credentials",
            "client_id": "c",
            "client_secret": "s",
            "scope": "https://graph.microsoft.com/.default",
        },
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _okta_token(client: httpx.Client) -> dict:
    response = client.post(
        f"{OKTA}/oauth2/v1/token",
        data={
            "grant_type": "client_credentials",
            "scope": "okta.users.read",
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": _assertion(f"{OKTA}/oauth2/v1/token"),
        },
    )
    assert response.status_code == 200
    assert response.json()["expires_in"] == 3600
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _google_token(client: httpx.Client) -> dict:
    response = client.post(
        "https://oauth2.googleapis.com/token",
        data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": _google_assertion()},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def mock() -> Mock:
    return Mock(control_secret="s3cret")


@pytest.fixture
def client(mock: Mock) -> httpx.Client:
    return mock_client(mock, hosts={"lumen.okta.example": "okta"})


def _entra_read(client, headers, url):
    entries, pages = [], 0
    while True:
        body = client.get(url, headers=headers).json()
        entries.extend(body["value"])
        pages += 1
        if "@odata.nextLink" not in body:
            return entries, pages, body["@odata.deltaLink"]
        url = body["@odata.nextLink"]


def _okta_read(client, headers, url, params=None):
    users, pages = [], 0
    while url:
        response = client.get(url, headers=headers, params=params)
        users.extend(response.json())
        pages += 1
        params = None
        url = next(
            (
                part.split(">")[0].lstrip(" <")
                for part in response.headers.get("Link", "").split(",")
                if 'rel="next"' in part
            ),
            None,
        )
    return users, pages


def _google_read(client, headers, **extra):
    users, pages, token = [], 0, None
    while True:
        params = {"customer": "my_customer", "projection": "full", **extra}
        if token:
            params["pageToken"] = token
        body = client.get(f"{GOOGLE}/users", headers=headers, params=params).json()
        users.extend(body.get("users", []))
        pages += 1
        token = body.get("nextPageToken")
        if not token:
            return users, pages


def test_each_vendor_pages_through_all_people_with_its_own_signal(mock, client):
    assert len(mock.world.people) == 65 and len(mock.world.agents) == 8
    mock.scenario("paging")
    entra, entra_pages, delta_link = _entra_read(client, _entra_token(client), f"{GRAPH}/users/delta?$select=id,mail")
    okta, okta_pages = _okta_read(client, _okta_token(client), f"{OKTA}/api/v1/users", {"limit": "200"})
    google, google_pages = _google_read(client, _google_token(client))
    for ids, pages in ((entra, entra_pages), (okta, okta_pages), (google, google_pages)):
        assert pages == 10
    assert len({u["id"] for u in entra}) == len({u["id"] for u in okta}) == len({u["id"] for u in google}) == 65
    assert "$deltatoken" in delta_link
    first = mock.world.people["lumen-007"]
    by_employee = {
        "entra": next(u for u in entra if u["id"] == first.entra_id),
        "okta": next(u for u in okta if u["id"] == first.okta_id)["profile"]["employeeNumber"],
        "google": next(u for u in google if u["id"] == first.google_id)["externalIds"][0]["value"],
    }
    assert by_employee["okta"] == by_employee["google"] == first.employee_id


def test_delta_reads_return_only_the_change(mock, client):
    entra_headers, okta_headers, google_headers = _entra_token(client), _okta_token(client), _google_token(client)
    _, _, delta_link = _entra_read(client, entra_headers, f"{GRAPH}/users/delta?$select=id,mail,manager,accountEnabled")
    checkpoint = "2026-01-02T00:00:00.000Z"
    assert (
        _okta_read(client, okta_headers, f"{OKTA}/api/v1/users", {"search": f'lastUpdated gt "{checkpoint}"'})[0] == []
    )
    mock.scenario("manager_change")
    mock.scenario("terminate", params={"mode": "soft_delete"})
    moved, gone = mock.world.members("platform")[1], mock.world.members("platform")[2]
    entries, _, _ = _entra_read(client, entra_headers, delta_link)
    by_id = {e["id"]: e for e in entries}
    assert set(by_id) == {moved.entra_id, gone.entra_id}
    assert by_id[gone.entra_id]["@removed"] == {"reason": "changed"}
    assert by_id[moved.entra_id]["manager@delta"][0]["id"] == mock.world.manager_of(moved).entra_id
    assert set(by_id[moved.entra_id]) == {"id", "manager@delta"}
    changed, _ = _okta_read(client, okta_headers, f"{OKTA}/api/v1/users", {"search": f'lastUpdated gt "{checkpoint}"'})
    assert {u["id"] for u in changed} == {moved.okta_id, gone.okta_id}
    assert {u["id"]: u["status"] for u in changed}[gone.okta_id] == "DEPROVISIONED"
    assert (
        next(u for u in changed if u["id"] == moved.okta_id)["profile"]["managerId"]
        == mock.world.manager_of(moved).okta_id
    )
    archived, _ = _google_read(client, google_headers)
    assert next(u for u in archived if u["id"] == gone.google_id)["archived"] is True


def test_rate_limit_and_expiry_scenarios_use_each_vendors_documented_shape(mock, client):
    entra, okta, google = _entra_token(client), _okta_token(client), _google_token(client)
    mock.scenario("rate_limit")
    graph = client.get(f"{GRAPH}/users/delta", headers=entra)
    assert graph.status_code == 429 and graph.headers["Retry-After"] == "1"
    assert graph.json()["error"]["code"] == "TooManyRequests"
    throttled = client.get(f"{OKTA}/api/v1/users", headers=okta)
    assert throttled.status_code == 429 and throttled.json()["errorCode"] == "E0000047"
    assert (
        int(throttled.headers["X-Rate-Limit-Reset"]) > time.time() - 1
        and throttled.headers["X-Rate-Limit-Remaining"] == "0"
    )
    quota = client.get(f"{GOOGLE}/users", headers=google, params={"customer": "my_customer"})
    assert quota.status_code == 403 and quota.json()["error"]["errors"][0]["reason"] == "userRateLimitExceeded"
    assert client.get(f"{GRAPH}/users/delta", headers=entra).status_code == 200
    mock.scenario("rate_limit", "google", {"variant": "429"})
    assert (
        client.get(f"{GOOGLE}/users", headers=google, params={"customer": "my_customer"}).json()["error"]["errors"][0][
            "reason"
        ]
        == "rateLimitExceeded"
    )

    mock.scenario("delta_expired", "entra")
    link = _entra_read(client, entra, f"{GRAPH}/users/delta")[2]
    expired = client.get(link, headers=entra)
    assert expired.status_code == 410 and expired.json()["error"]["code"] == "syncStateNotFound"
    assert client.get(link, headers=entra).status_code == 200

    mock.scenario("token_expired")
    assert client.get(f"{OKTA}/api/v1/users", headers=okta).status_code == 401
    assert client.get(f"{GRAPH}/users/delta", headers=entra).status_code == 401
    assert client.get(f"{OKTA}/api/v1/users", headers=_okta_token(client)).status_code == 200


def test_terminate_suspend_and_bad_permission_render_per_vendor(mock, client):
    entra, okta, google = _entra_token(client), _okta_token(client), _google_token(client)
    members = mock.world.members("platform")
    mock.scenario("suspend", params={"person": members[2].key})
    mock.scenario("terminate", params={"person": members[1].key, "mode": "hard_delete"})
    assert client.get(f"{OKTA}/api/v1/users/{members[2].okta_id}", headers=okta).json()["status"] == "SUSPENDED"
    assert client.get(f"{OKTA}/api/v1/users/{members[1].okta_id}", headers=okta).status_code == 404
    assert (
        client.get(f"{GRAPH}/users/{members[1].entra_id}", headers=entra).json()["error"]["code"]
        == "Request_ResourceNotFound"
    )
    deleted, _ = _google_read(client, google, showDeleted="true")
    assert [u["id"] for u in deleted] == [members[1].google_id]
    mock.scenario("terminate", params={"person": members[3].key, "mode": "disable"})
    assert (
        client.get(f"{GRAPH}/users/{members[3].entra_id}?$select=accountEnabled", headers=entra).json()[
            "accountEnabled"
        ]
        is False
    )
    suspended, _ = _google_read(client, google)
    assert next(u for u in suspended if u["id"] == members[3].google_id)["suspended"] is True

    mock.scenario("bad_permission")
    assert client.get(f"{GRAPH}/users/delta", headers=entra).json()["error"]["code"] == "Authorization_RequestDenied"
    assert client.get(f"{OKTA}/api/v1/users", headers=okta).json()["errorCode"] == "E0000006"
    denied = client.get(f"{GOOGLE}/users", headers=google, params={"customer": "my_customer"})
    assert denied.status_code == 403 and denied.json()["error"]["errors"][0]["reason"] == "forbidden"


def test_identity_scenarios_change_emails_units_managers_and_duplicates(mock, client):
    entra, okta, google = _entra_token(client), _okta_token(client), _google_token(client)
    changed = mock.world.members("platform")[3]
    old_email = changed.email
    mock.scenario("email_change", params={"person": changed.key})
    mock.scenario("alias_manager")
    mock.scenario("unit_rename")
    dup = mock.scenario("duplicate_email")
    user = client.get(f"{GRAPH}/users/{changed.entra_id}?$select=mail,proxyAddresses,department", headers=entra).json()
    assert user["department"] == "Platform Engineering"
    assert f"smtp:{old_email}" in user["proxyAddresses"] and user["mail"] == changed.email
    profile = client.get(f"{OKTA}/api/v1/users/{changed.okta_id}", headers=okta).json()["profile"]
    assert profile["login"] == changed.email and profile["secondEmail"] == old_email
    via_alias = client.get(
        f"{GOOGLE}/users/{old_email}", headers=google, params={"fields": "primaryEmail,aliases,relations(value,type)"}
    ).json()
    assert via_alias["primaryEmail"] == changed.email and via_alias["aliases"] == [old_email]
    assert via_alias["relations"][0]["value"] == mock.world.manager_of(changed).alias_email
    duplicate = mock.world.people[dup["person"]]
    shared = client.get(f"{GRAPH}/users/{duplicate.entra_id}?$select=mail,userPrincipalName", headers=entra).json()
    assert shared["mail"] == dup["email"] != shared["userPrincipalName"]


def test_control_api_requires_the_shared_secret_and_the_server_serves_prefixed_vendors(mock):
    assert mock.control("POST", "/_control/reset", {}, {}, b"")[0] == 401
    assert mock.control("GET", "/_control/log", {}, {"X-Control-Secret": "wrong"}, b"")[0] == 401
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(mock))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        root = f"http://127.0.0.1:{server.server_address[1]}"
        with httpx.Client() as http:
            assert http.post(f"{root}/_control/scenario/paging").status_code == 401
            ok = http.post(
                f"{root}/_control/scenario/paging", headers={"X-Control-Secret": "s3cret"}, json={"vendor": "okta"}
            )
            assert ok.status_code == 200
            assert (
                http.post(f"{root}/_control/scenario/nope", headers={"X-Control-Secret": "s3cret"}).status_code == 404
            )
            token = http.post(
                f"{root}/okta/oauth2/v1/token",
                data={
                    "grant_type": "client_credentials",
                    "scope": "okta.users.read",
                    "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                    "client_assertion": _assertion(f"{root}/oauth2/v1/token"),
                },
            ).json()["access_token"]
            page = http.get(f"{root}/okta/api/v1/users", headers={"Authorization": f"Bearer {token}"})
            assert len(page.json()) == 7 and f"{root}/okta/api/v1/users?" in page.headers["Link"]
            log = http.get(f"{root}/_control/log", headers={"X-Control-Secret": "s3cret"}).json()["entries"]
            assert any(entry.get("path") == "/api/v1/users" for entry in log)
            assert http.post(f"{root}/_control/reset", headers={"X-Control-Secret": "s3cret"}).status_code == 200
    finally:
        server.shutdown()
        server.server_close()
