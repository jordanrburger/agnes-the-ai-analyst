from __future__ import annotations

import httpx

from scripts.dev.directory_mocks.personio_webhooks import sign
from scripts.dev.directory_mocks.state import Mock
from scripts.dev.directory_mocks.transport import mock_client

HOST = "https://api.personio.example"
SECRET = "5e54aea2f2746789e0a569d6208f2cf40944b3ba262f344628816bd8ea20dc28"
EXPECTED = "a8bf1302902ef5eb7e215be6609aa86462adeb7cbc378811801fea691e0f064d"


def _token(client: httpx.Client) -> dict:
    response = client.post(
        f"{HOST}/v2/auth/token", data={"grant_type": "client_credentials", "client_id": "c", "client_secret": "s"}
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_signature_matches_the_published_vector():
    assert sign(SECRET, "2026-06-24T15:00:00Z", b'{"event":"ping"}') == EXPECTED


def test_personio_pages_and_org_units():
    mock = Mock(control_secret="x")
    client = mock_client(mock)
    headers = _token(client)
    mock.scenario("paging", "personio", {"page_size": 7})
    seen, url = [], f"{HOST}/v2/persons?limit=50"
    while url:
        body = client.get(url, headers=headers).json()
        seen += [row["id"] for row in body["_data"]]
        url = body["_meta"]["links"].get("next", {}).get("href")
    assert len(seen) == len(set(seen)) == len(mock.world.people)
    units = client.get(f"{HOST}/v2/org-units?type=department&include_parent_chain=true", headers=headers)
    assert units.status_code == 200 and "parent_chain" in units.json()["_data"][0]
    mock.scenario("org_units_off", None, {})
    off = client.get(f"{HOST}/v2/org-units?type=department", headers=headers)
    assert off.status_code == 412 and off.headers["content-type"].startswith("application/problem+json")
    assert "personio_trace_id" in off.json()


def test_personio_token_expiry_and_webhook_subscription():
    mock = Mock(control_secret="x")
    client = mock_client(mock)
    headers = _token(client)
    sent = []
    mock.webhooks.sender = lambda url, hdrs, body: sent.append((hdrs, body)) or 202
    created = client.post(
        f"{HOST}/v2/webhooks",
        headers=headers,
        json={"url": "https://agnes.example/hook", "enabled_events": ["person.updated", "ping"], "status": "ENABLED"},
    )
    assert created.status_code == 201
    assert (
        client.post(f"{HOST}/v2/webhooks", headers=headers, json={"url": "https://agnes.example/hook"}).status_code
        == 409
    )
    assert client.post(f"{HOST}/v2/webhooks", headers=headers, json={"url": "http://x.example"}).status_code == 422
    assert client.post(f"{HOST}/v2/webhooks", headers=headers, json={"url": "https://10.1.1.1/x"}).status_code == 422
    secret = created.json()["_data"]["signing"]["active_secret"]["value"]
    mock.scenario("pe_webhook_events", None, {})
    hdrs, body = sent[0]
    assert hdrs["X-Personio-Webhook-Signature"] == sign(secret, hdrs["X-Personio-Webhook-Timestamp"], body)
    mock.scenario("token_expired", "personio", {})
    assert client.get(f"{HOST}/v2/persons", headers=headers).status_code == 401


def test_the_verifier_accepts_the_published_vector_and_rejects_anything_else():
    from src.directory.sources.personio_events import signature_valid

    body = b'{"event":"ping"}'
    assert signature_valid(SECRET, "2026-06-24T15:00:00Z", body, EXPECTED)
    assert signature_valid(SECRET, "2026-06-24T15:00:00Z", body, "0" * 64 + "," + EXPECTED.upper())
    assert not signature_valid(SECRET, "2026-06-24T15:00:01Z", body, EXPECTED)
    assert not signature_valid(SECRET, "2026-06-24T15:00:00Z", body + b" ", EXPECTED)
    assert not signature_valid(SECRET, "2026-06-24T15:00:00Z", body, "")
