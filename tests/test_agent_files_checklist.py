from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from tests.test_agent_session_files import (
    LARGE_BYTES,
    OWNER_EMAIL,
    _ask_sync,
    _auth,
    _install_producing_turn,
    _mint,
)
from tests.test_agent_session_files import env as _env_fixture

env = _env_fixture

GRANTEE_SESSION = "grantee-session-1"
CJK_NAME = "Zpráva čtvrtletí 报告.docx"


def _share_agent_with_other(env) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="shared-agent-group", created_by="owner1")
    user_group_members_repo().add_member("other1", group["id"], source="admin", added_by="owner1")
    resource_grants_repo().create(group["id"], "agent", env["agent_id"], assigned_by="test")


def _admin_token() -> str:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="admin1", email="admin@test.com", name="Admin")
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member("admin1", admin_group["id"], source="system_seed")
    return create_access_token("admin1", "admin@test.com")


def _grantee_ask(env) -> dict:
    response = env["client"].post(
        f"/api/v1/agents/{env['agent_id']}/responses",
        json={"input": "make me a deck"},
        headers=_auth(env["other_token"]),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _files(env, session_id: str, token: str):
    return env["client"].get(f"/api/v1/sessions/{session_id}/files", headers=_auth(token))


def test_a_grantee_of_a_shared_agent_reaches_the_files_of_their_own_run_end_to_end(env):
    _share_agent_with_other(env)
    _install_producing_turn(env, session_id=GRANTEE_SESSION)

    body = _grantee_ask(env)
    assert body["session_id"] == GRANTEE_SESSION

    listing = _files(env, GRANTEE_SESSION, env["other_token"])
    assert listing.status_code == 200
    assert "outputs/deck.pptx" in {f["path"] for f in listing.json()["files"]}

    minted = _mint(env, GRANTEE_SESSION, "outputs/deck.pptx", token=env["other_token"])
    assert minted.status_code == 200, minted.text
    opened = TestClient(env["app"]).get(minted.json()["url"].removeprefix("http://files.example.test"))
    assert opened.status_code == 200
    assert opened.content == LARGE_BYTES


def test_agent_ask_for_a_grantee_returns_files_and_the_hint(env):
    _share_agent_with_other(env)
    _install_producing_turn(env, session_id=GRANTEE_SESSION)

    answer = env["call_tool"]("agent_ask", as_token=env["other_token"], slug=env["agent_id"], prompt="x")

    assert answer["session_id"] == GRANTEE_SESSION
    assert "outputs/deck.pptx" in {f["path"] for f in answer["files"]}
    assert "agent_session_file_download" in answer["files_hint"]


@pytest.mark.parametrize("who", ["owner", "admin"])
def test_neither_the_agent_owner_nor_an_admin_sees_a_grantees_files(env, who):
    _share_agent_with_other(env)
    _install_producing_turn(env, session_id=GRANTEE_SESSION)
    _grantee_ask(env)
    token = env["owner_token"] if who == "owner" else _admin_token()

    assert _files(env, GRANTEE_SESSION, token).status_code == 404
    download = env["client"].get(
        f"/api/v1/sessions/{GRANTEE_SESSION}/files/download",
        params={"path": "outputs/deck.pptx"},
        headers=_auth(token),
    )
    assert download.status_code == 404
    assert _mint(env, GRANTEE_SESSION, "outputs/deck.pptx", token=token).status_code == 404
    with pytest.raises(Exception):
        env["call_tool"]("agent_session_files", as_token=token, session_id=GRANTEE_SESSION)


def test_a_replay_with_the_same_idempotency_key_keeps_the_files_reachable(env):
    _install_producing_turn(env)
    headers = {**_auth(env["owner_token"]), "Idempotency-Key": "files-replay-key"}
    first = env["client"].post("/api/v1/agents/support-bot/responses", json={"input": "deck"}, headers=headers)
    second = env["client"].post("/api/v1/agents/support-bot/responses", json={"input": "deck"}, headers=headers)

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    listing = _files(env, second.json()["session_id"], env["owner_token"])
    assert listing.status_code == 200
    assert "outputs/deck.pptx" in {f["path"] for f in listing.json()["files"]}


def test_a_signed_link_serves_a_czech_and_chinese_file_name_with_ascii_safe_headers(env):
    from app.chat.workdir import session_dir_for

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    outputs = session_dir_for(OWNER_EMAIL, session_id) / "outputs"
    (outputs / CJK_NAME).write_bytes(b"quarterly report")

    minted = _mint(env, session_id, f"outputs/{CJK_NAME}")
    assert minted.status_code == 200, minted.text
    opened = TestClient(env["app"]).get(minted.json()["url"].removeprefix("http://files.example.test"))

    assert opened.status_code == 200
    assert opened.content == b"quarterly report"
    disposition = opened.headers["content-disposition"]
    disposition.encode("ascii")
    assert disposition.startswith("attachment")
    assert "filename*=utf-8''" in disposition
    assert opened.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in opened.headers["cache-control"]
    assert opened.headers["referrer-policy"] == "no-referrer"
    assert opened.headers["x-robots-tag"] == "noindex"


@pytest.mark.parametrize("name", ["page.html", "image.svg"])
def test_a_signed_link_never_serves_active_content_inline(env, name):
    from app.chat.workdir import session_dir_for

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    (session_dir_for(OWNER_EMAIL, session_id) / "outputs" / name).write_bytes(b"<script>alert(1)</script>")

    minted = _mint(env, session_id, f"outputs/{name}")
    opened = TestClient(env["app"]).get(minted.json()["url"].removeprefix("http://files.example.test"))

    assert opened.status_code == 200
    assert opened.headers["content-type"].split(";")[0] == "application/octet-stream"
    assert opened.headers["content-disposition"].startswith("attachment")


def test_an_archived_session_still_lists_and_serves_its_files(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    env["repo"].sessions[session_id] = SimpleNamespace(
        id=session_id,
        user_email=OWNER_EMAIL,
        agent_id=env["agent_id"],
        sandbox_id=None,
        private_since=None,
        archived=True,
    )

    listing = _files(env, session_id, env["owner_token"])
    assert listing.status_code == 200
    assert "outputs/deck.pptx" in {f["path"] for f in listing.json()["files"]}
    minted = _mint(env, session_id, "outputs/deck.pptx")
    assert minted.status_code == 200
    opened = TestClient(env["app"]).get(minted.json()["url"].removeprefix("http://files.example.test"))
    assert opened.status_code == 200
    assert opened.content == LARGE_BYTES


def test_the_cli_drops_helper_scripts_unless_they_are_all_the_run_made():
    from cli.session_handoff import deliverables

    def entry(name):
        return {"path": f"outputs/{name}", "name": name}

    assert [e["name"] for e in deliverables([entry("build.py"), entry("deck.pptx"), entry("README")])] == [
        "deck.pptx",
        "README",
    ]
    assert [e["name"] for e in deliverables([entry("build.py"), entry("run.SH")])] == ["build.py", "run.SH"]


def test_the_cli_and_the_server_agree_on_what_a_helper_script_is():
    from app.chat.artifact_harvest import _HELPER_SCRIPT_SUFFIXES
    from cli.session_handoff import HELPER_SCRIPT_SUFFIXES

    assert HELPER_SCRIPT_SUFFIXES == _HELPER_SCRIPT_SUFFIXES


def test_a_signed_link_token_cannot_be_used_as_a_bearer_credential(env):
    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    minted = _mint(env, session_id, "outputs/deck.pptx")
    token = minted.json()["url"].rsplit("/", 1)[-1]

    for path in (f"/api/v1/sessions/{session_id}/files", "/api/v1/agents"):
        response = TestClient(env["app"]).get(path, headers=_auth(token))
        assert response.status_code == 401, (path, response.status_code)


def test_session_file_routes_refuse_a_credential_whose_owner_lost_chat_access(env):
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    _install_producing_turn(env)
    session_id = _ask_sync(env)["session_id"]
    assert _files(env, session_id, env["owner_token"]).status_code == 200

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().remove_member("owner1", everyone["id"])

    listing = _files(env, session_id, env["owner_token"])
    download = env["client"].get(
        f"/api/v1/sessions/{session_id}/files/download",
        params={"path": "outputs/deck.pptx"},
        headers=_auth(env["owner_token"]),
    )
    minted = _mint(env, session_id, "outputs/deck.pptx")
    job_listing = env["client"].get("/api/v1/jobs/job-any/files", headers=_auth(env["owner_token"]))
    job_download = env["client"].get(
        "/api/v1/jobs/job-any/files/download",
        params={"path": "outputs/deck.pptx"},
        headers=_auth(env["owner_token"]),
    )
    for response in (listing, download, minted, job_listing, job_download):
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "chat_access_denied"
