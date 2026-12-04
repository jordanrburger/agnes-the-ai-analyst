from __future__ import annotations

import re

import pytest

from app.resource_types import ResourceType

TRANSCRIPT_ROUTES: list[tuple[str, str]] = [
    ("GET", "/api/admin/sessions/list"),
    ("GET", "/api/admin/sessions/search"),
    ("GET", "/api/admin/sessions/kpis"),
    ("GET", "/api/admin/sessions/facets"),
    ("PUT", "/api/admin/sessions/{username}/{session_file}/annotation"),
    ("DELETE", "/api/admin/sessions/{username}/{session_file}/annotation"),
    ("GET", "/api/admin/sessions/views"),
    ("POST", "/api/admin/sessions/views"),
    ("DELETE", "/api/admin/sessions/views/{view_id}"),
    ("GET", "/api/admin/sessions/{username}/{session_file}/download"),
    ("GET", "/api/admin/sessions/{username}/{session_file}/transcript"),
    ("GET", "/api/admin/users/{user_id}/sessions"),
    ("GET", "/api/admin/users/{user_id}/sessions/download-all"),
    ("GET", "/api/admin/users/{user_id}/sessions/{session_file}/download"),
    ("GET", "/api/admin/conversations/corpus"),
    ("GET", "/api/admin/session-analysis/summary"),
    ("GET", "/api/admin/session-analysis/facets"),
    ("GET", "/api/admin/session-analysis/tools"),
    ("GET", "/api/admin/session-analysis/status"),
    ("POST", "/api/admin/session-analysis/run"),
    ("POST", "/api/admin/session-analysis/backfill/estimate"),
    ("GET", "/api/admin/session-analysis/prompt-disclosure"),
    ("GET", "/api/admin/session-analysis/facets/{source}/{thread_id}/extraction"),
    ("POST", "/api/admin/session-analysis/facets/{source}/{thread_id}/reextract"),
    ("POST", "/api/admin/session-analysis/facets/chat/{thread_id}/capture"),
    ("GET", "/api/admin/session-analysis/topics"),
    ("GET", "/api/admin/session-analysis/topics/{topic_id}"),
    ("POST", "/api/admin/session-analysis/topics/refit"),
    ("GET", "/api/admin/session-analysis/taxonomy"),
    ("GET", "/api/admin/session-analysis/taxonomy/nodes/{node_id}"),
    ("GET", "/api/admin/session-analysis/taxonomy/events"),
    ("GET", "/api/admin/session-analysis/taxonomy/health"),
    ("POST", "/api/admin/session-analysis/taxonomy/nodes/{node_id}/rename"),
    ("POST", "/api/admin/session-analysis/taxonomy/nodes/{node_id}/move"),
    ("POST", "/api/admin/session-analysis/taxonomy/nodes/{node_id}/merge"),
    ("POST", "/api/admin/session-analysis/taxonomy/nodes/{node_id}/retire"),
    ("POST", "/api/admin/session-analysis/taxonomy/rebuilds"),
    ("GET", "/admin/chat/{chat_id}/debug"),
    ("POST", "/admin/chat/{chat_id}/tail-ticket"),
    ("PUT", "/api/admin/telemetry/identities/{identity_id}"),
    ("GET", "/api/memory/signals"),
]

_FILLS = {"session_file": "x.jsonl", "source": "chat"}
_TRANSCRIPT_ACCESS_REQUIRED = "transcript_access_required"
_ADMIN_REQUIRED = "Admin access required"

ROOT = {"id": "root1", "email": "root@test.com"}


def _concrete(path_template: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda match: _FILLS.get(match.group(1), "x"), path_template)


def _call(client, method: str, path_template: str, headers: dict):
    kwargs = {"json": {}} if method in {"PUT", "POST"} else {}
    return client.request(method, _concrete(path_template), headers=headers, **kwargs)


def _refused_for_transcripts(response) -> bool:
    return response.status_code == 403 and response.json().get("detail") == _TRANSCRIPT_ACCESS_REQUIRED


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _new_group(name: str) -> dict:
    from src.repositories import user_groups_repo

    return user_groups_repo().create(name=name, description="test", created_by="test")


def _join(user_id: str, group: dict) -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")


def _grant(group: dict, right: ResourceType) -> None:
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(
        group_id=group["id"], resource_type=right.value, resource_id=right.value, assigned_by="test"
    )


def _give_right(user_id: str, right: ResourceType = ResourceType.TRANSCRIPT_ACCESS) -> None:
    group = _new_group(f"Compliance {user_id}")
    _join(user_id, group)
    _grant(group, right)


@pytest.mark.parametrize(("method", "path"), TRANSCRIPT_ROUTES, ids=[f"{m} {p}" for m, p in TRANSCRIPT_ROUTES])
def test_transcript_routes_refuse_admin_without_the_right(seeded_app, super_admin_on, method, path):
    client, headers = seeded_app["client"], _bearer(seeded_app["admin_token"])

    before = _call(client, method, path, headers)
    assert not _refused_for_transcripts(before), before.text

    super_admin_on(["root@test.com"])
    refused = _call(client, method, path, headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == _TRANSCRIPT_ACCESS_REQUIRED


def test_admin_holding_the_right_passes_every_transcript_route(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    _give_right("admin1")
    client, headers = seeded_app["client"], _bearer(seeded_app["admin_token"])
    for method, path in TRANSCRIPT_ROUTES:
        response = _call(client, method, path, headers)
        assert not _refused_for_transcripts(response), f"{method} {path}: {response.text}"


def test_non_admin_holder_reads_but_cannot_act(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    _give_right("analyst1")
    client, headers = seeded_app["client"], _bearer(seeded_app["analyst_token"])

    assert client.get("/api/admin/sessions/list", headers=headers).status_code == 200
    assert client.get("/api/memory/signals", headers=headers).status_code != 403

    refused = client.put("/api/admin/sessions/x/x.jsonl/annotation", json={}, headers=headers)
    assert refused.status_code == 403
    assert refused.json()["detail"] == _ADMIN_REQUIRED


def test_non_admin_without_the_right_is_refused_on_reads(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    response = seeded_app["client"].get("/api/admin/sessions/list", headers=_bearer(seeded_app["analyst_token"]))
    assert response.status_code == 403
    assert response.json()["detail"] == _TRANSCRIPT_ACCESS_REQUIRED


def test_listed_super_admin_reads_transcripts_without_a_grant(seeded_app, super_admin_on):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id=ROOT["id"], email=ROOT["email"], name="Root")
    super_admin_on([ROOT["email"]])
    token = create_access_token(ROOT["id"], ROOT["email"])
    response = seeded_app["client"].get("/api/admin/sessions/list", headers=_bearer(token))
    assert response.status_code == 200


def test_tail_websocket_refuses_a_ticket_of_an_admin_without_the_right(seeded_app, super_admin_on):
    from starlette.websockets import WebSocketDisconnect

    from app.api import admin_chat

    super_admin_on(["root@test.com"])
    ticket = admin_chat._issue_admin_ticket("admin1")
    with (
        pytest.raises(WebSocketDisconnect) as excinfo,
        seeded_app["client"].websocket_connect(f"/admin/chat/x/tail?ticket={ticket}") as ws,
    ):
        ws.receive_json()
    assert excinfo.value.code == 4403


def test_chat_replay_through_the_broker_treats_transcript_routes_as_admin_routes(shared_app):
    from app.api import broker

    for method, path in TRANSCRIPT_ROUTES:
        if method == "GET":
            assert broker._route_requires_admin(shared_app, method, _concrete(path)), path


def test_agent_run_transcript_admin_basis_needs_the_right(seeded_app, super_admin_on):
    from app.agent_run_access import BASIS_ADMIN, RunProvenance, transcript_basis

    provenance = RunProvenance(
        session=None, principal_id="someone", starter_id="someone", owner_id="someone", trigger_kind=""
    )
    assert transcript_basis(provenance, "admin1") == BASIS_ADMIN
    assert transcript_basis(provenance, "analyst1") is None

    super_admin_on(["root@test.com"])
    assert transcript_basis(provenance, "admin1") is None

    _give_right("admin1")
    _give_right("analyst1")
    assert transcript_basis(provenance, "admin1") == BASIS_ADMIN
    assert transcript_basis(provenance, "analyst1") == BASIS_ADMIN


def test_evidence_link_to_a_transcript_needs_the_right(seeded_app, super_admin_on):
    from app.api.memory_review import _conversation_url, _Reviewer
    from src.corporate_memory.evidence_links import ChatAccess

    row = {"source": "chat", "thread_id": "c1"}
    chats = {"c1": ChatAccess(owner_email="u1@test.com", owner_id="u1", transcript_available=True)}
    admin = _Reviewer({"id": "admin1", "email": "admin@test.com"}, curated=None)

    assert _conversation_url(row, admin, chats) == "/admin/sessions/u1/chat-c1.jsonl"

    super_admin_on(["root@test.com"])
    assert _conversation_url(row, admin, chats) is None

    _give_right("admin1")
    assert _conversation_url(row, admin, chats) == "/admin/sessions/u1/chat-c1.jsonl"


def test_evidence_quotes_need_the_right_or_an_explicit_curation(seeded_app, super_admin_on):
    from app.api.memory_review import _Reviewer
    from src.repositories import resource_grants_repo

    def admin() -> _Reviewer:
        return _Reviewer({"id": "admin1", "email": "admin@test.com"}, curated=None)

    assert not admin().withholds_quotes(["finance"])

    super_admin_on(["root@test.com"])
    assert admin().withholds_quotes(["finance"])
    assert admin().withholds_proposal_quotes({"payload": {}})

    group = _new_group("Finance curators")
    _join("admin1", group)
    resource_grants_repo().create(
        group_id=group["id"],
        resource_type=ResourceType.MEMORY_DOMAIN_CURATION.value,
        resource_id="finance",
        assigned_by="test",
    )
    assert not admin().withholds_quotes(["finance"])
    assert admin().withholds_quotes(["sales"])

    _give_right("admin1")
    assert not admin().withholds_quotes(["sales"])


def test_telemetry_identity_reassign_needs_the_right(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    client, headers = seeded_app["client"], _bearer(seeded_app["admin_token"])
    body = {"user": "analyst1"}

    refused = client.put("/api/admin/telemetry/identities/x", json=body, headers=headers)
    assert refused.status_code == 403
    assert refused.json()["detail"] == _TRANSCRIPT_ACCESS_REQUIRED

    _give_right("admin1")
    allowed = client.put("/api/admin/telemetry/identities/x", json=body, headers=headers)
    assert allowed.status_code != 403, allowed.text


def test_spa_route_requires_defaults_to_admin():
    from app.web import spa

    (route,) = spa.parse_spa_routes({"routes": [{"path": "/x", "spa": True}]})
    assert route.requires == "admin"


@pytest.mark.parametrize("requires", ["admin", "transcript_access", "audit_log_access", "super_admin"])
def test_spa_route_requires_is_parsed(requires):
    from app.web import spa

    (route,) = spa.parse_spa_routes({"routes": [{"path": "/x", "spa": True, "requires": requires}]})
    assert route.requires == requires


@pytest.mark.parametrize(
    ("entry", "needle"),
    [
        ({"path": "/x", "spa": True, "requires": "everyone"}, "unknown requires"),
        ({"path": "/x", "spa": True, "requires": 7}, "requires must be str"),
        (
            {"path": "/x", "spa": True, "admin": False, "chrome": "app", "requires": "transcript_access"},
            "takes none",
        ),
    ],
)
def test_spa_route_requires_rejects_bad_entries(entry, needle):
    from app.web import spa

    with pytest.raises(ValueError, match=needle):
        spa.parse_spa_routes({"routes": [entry]})


def test_session_pages_declare_transcript_access():
    from app.web import spa

    gated = {route.path for route in spa.SPA_ROUTES if route.requires == "transcript_access"}
    assert gated == {
        "/admin/sessions",
        "/admin/sessions/{username}/{session_file}",
        "/admin/session-analysis",
    }


@pytest.mark.parametrize("path", ["/admin/sessions", "/admin/session-analysis"])
def test_spa_route_requires_transcript_access(seeded_app, super_admin_on, path):
    client = seeded_app["client"]
    admin, analyst = _bearer(seeded_app["admin_token"]), _bearer(seeded_app["analyst_token"])

    assert client.get(path, headers=admin).status_code == 200

    super_admin_on(["root@test.com"])
    refused = client.get(path, headers=admin)
    assert refused.status_code == 403
    assert refused.json()["detail"] == _TRANSCRIPT_ACCESS_REQUIRED

    _give_right("analyst1")
    assert client.get(path, headers=analyst).status_code == 200
