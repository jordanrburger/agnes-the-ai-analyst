from __future__ import annotations

import json

import pytest

from tests.db_pg.test_knowledge_repository_isolation_pg import _bearer, _commit, _git, _pat, _push, world
from tests.db_pg.test_shared_knowledge_isolation_pg import (
    DESIGN,
    PLAN,
    SHARED_WORD,
    _index_owner,
    _policy,
    _session,
    _session_token,
    shared_world,
)

pytestmark = pytest.mark.pg

__all__ = ["shared_world", "world"]

FOLDER = "knowledge-base/projects/agnes/**"
OWNER = "/api/v1/me/knowledge-repository"
CONFIG = (
    "# my vault\n"
    "vault_name: mine\n"
    "privacy:\n"
    "  # who sees what\n"
    "  federation:\n"
    "    enabled: true\n"
    "  federation_defaults:\n"
    '    - {glob: "knowledge-base/projects/agnes/**", scope: ["person:max@test.com", "person:michal@test.com"]}\n'
    "  local_only_add: [trading/]\n"
    "schedule:\n"
    "  briefing: '07:00'\n"
)


def _read(w, token: str, path: str = PLAN):
    return w.client.get(f"/api/v1/me/shared-knowledge/analyst@test.com/files/{path}", headers=_bearer(token))


def _stop(w, body: dict, token: str | None = None):
    return w.client.post(f"{OWNER}/shares/stop", json=body, headers=_bearer(token or w.tokens.owner))


def _sync(w, files: dict[str, str], message: str) -> None:
    old = _git(w.work, "rev-parse", "HEAD").decode().strip()
    head = _commit(w.work, files, message)
    assert b"ok refs/heads/main" in _push(w, w.tokens.owner, old, head).content
    _index_owner()


def test_the_owner_sees_what_they_share_and_who_was_shown_what(shared_world):
    w = shared_world
    w.client.get("/api/v1/me/shared-knowledge/search", params={"q": SHARED_WORD}, headers=_bearer(w.readers.max))
    assert _read(w, w.readers.max).status_code == 200

    shares = w.client.get(f"{OWNER}/shares", headers=_bearer(w.tokens.owner))
    assert shares.status_code == 200, shares.text
    body = shares.json()
    assert body["federation_enabled"] and not body["mirrors_config"]
    assert [(s["glob"], s["kind"], s["notes"], s["private_excluded"]) for s in body["shares"]] == [
        (FOLDER, "folder", 2, 2)
    ]
    team = next(p for p in body["shares"][0]["principals"] if p["principal"] == f"group:{w.team}")
    assert sorted(m["email"] for m in team["members"]) == ["former@test.com", "teammate@test.com"]

    reads = w.client.get(f"{OWNER}/share-reads", headers=_bearer(w.tokens.owner))
    assert reads.status_code == 200, reads.text
    rows = {(r["reader_email"].lower(), r["path"], r["how"]) for r in reads.json()["reads"]}
    assert rows == {
        ("max@test.com", PLAN, "read"),
        ("max@test.com", PLAN, "shown_in_search"),
        ("max@test.com", DESIGN, "shown_in_search"),
    }
    assert SHARED_WORD not in reads.text and "query" not in reads.text
    first = w.client.get(f"{OWNER}/share-reads", params={"limit": 1}, headers=_bearer(w.tokens.owner)).json()
    assert [r["how"] for r in first["reads"]] == ["read"] and first["truncated"]
    older = w.client.get(
        f"{OWNER}/share-reads", params={"cursor": first["next_cursor"]}, headers=_bearer(w.tokens.owner)
    ).json()
    assert {r["how"] for r in older["reads"]} == {"shown_in_search"} and older["next_cursor"] is None
    for bad in ("", "not-a-cursor", "2026-11-13T00:00:00Z|"):
        refused = w.client.get(f"{OWNER}/share-reads", params={"cursor": bad}, headers=_bearer(w.tokens.owner))
        assert refused.json()["detail"]["code"] == "invalid_cursor", bad


def test_a_read_through_a_group_joined_after_the_share_is_flagged(shared_world):
    from src.repositories import user_group_members_repo, users_repo

    w = shared_world
    import sqlalchemy as sa

    from src.db_pg import get_engine

    users_repo().create(id="late1", email="late@test.com", name="Late Joiner")
    user_group_members_repo().add_member("late1", w.team, source="admin")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE user_group_members SET added_at = now() + interval '1 hour' WHERE user_id = 'late1'")
        )
    assert _read(w, _pat("late1", "late@test.com")).status_code == 200
    assert _read(w, w.readers.teammate).status_code == 200
    rows = w.client.get(f"{OWNER}/share-reads", headers=_bearer(w.tokens.owner)).json()["reads"]
    flagged = {r["reader_email"]: r["joined_after_share"] for r in rows}
    assert flagged == {"late@test.com": True, "teammate@test.com": False}


def test_only_the_owner_reaches_the_owner_view(shared_world):
    from app.auth.view_as import VIEW_AS_COOKIE, sign_ticket

    w = shared_world
    view_as_owner = sign_ticket(
        viewer_user_id="admin1",
        viewer_email="admin@test.com",
        target_user_id="analyst1",
        target_email="analyst@test.com",
    )
    callers = {
        "a reader": {"headers": _bearer(w.readers.max)},
        "person not in scope": {"headers": _bearer(w.tokens.other)},
        "admin": {"headers": _bearer(w.tokens.admin)},
        "view-as of the owner": {"cookies": {"access_token": w.tokens.admin_session, VIEW_AS_COOKIE: view_as_owner}},
        "agent token": {"headers": _bearer(w.tokens.agent)},
    }
    for name, kwargs in callers.items():
        w.client.cookies.clear()
        answers = {
            "shares": w.client.get(f"{OWNER}/shares", **kwargs),
            "reads": w.client.get(f"{OWNER}/share-reads", **kwargs),
            "stop": w.client.post(f"{OWNER}/shares/stop", json={"glob": FOLDER}, **kwargs),
        }
        w.client.cookies.clear()
        for surface, response in answers.items():
            assert response.status_code in (401, 403, 404), (name, surface, response.status_code, response.text)
            assert "projects/agnes" not in response.text, (name, surface)
    assert _read(w, w.readers.max).status_code == 200


def test_a_stop_is_in_force_at_once_and_no_sync_clears_it(shared_world):
    w = shared_world
    michal = _pat("michal1", "michal@test.com")
    assert _read(w, michal).status_code == 200

    stopped = _stop(w, {"glob": FOLDER, "person": "Michal@test.com"})
    assert stopped.status_code == 201, stopped.text
    assert stopped.json()["stop"]["write_back"] == "not_mirrored"
    assert _read(w, michal).status_code == 404
    assert _read(w, w.readers.max).status_code == 200
    assert "Michal" not in _read(w, w.readers.max).json()["origin_label"]

    assert _stop(w, {"glob": FOLDER}).status_code == 201
    for token in (w.readers.max, w.readers.teammate, michal):
        assert _read(w, token).status_code == 404
        search = w.client.get("/api/v1/me/shared-knowledge/search", params={"q": SHARED_WORD}, headers=_bearer(token))
        assert search.json()["results"] == []

    late = "knowledge-base/projects/agnes/late.md"
    _sync(w, {".scout-state/privacy-policy.json": _policy(w.scope), late: f"# Late\n\n{SHARED_WORD}\n"}, "again")
    assert _read(w, w.readers.max, late).status_code == 404
    assert _read(w, w.readers.max).status_code == 404
    listed = w.client.get(f"{OWNER}/shares", headers=_bearer(w.tokens.owner)).json()["shares"][0]
    assert {s["principal"] for s in listed["stops"]} == {None, "person:michal@test.com"}


def test_agnes_narrows_and_never_widens(shared_world):
    w = shared_world
    assert _stop(w, {"glob": FOLDER, "scope": ["person:new@test.com"]}).json()["detail"]["code"] == (
        "share_widen_in_vault_only"
    )
    assert _stop(w, {"glob": "knowledge-base/topics/**"}).json()["detail"]["code"] == "share_not_found"
    assert _stop(w, {"glob": FOLDER, "person": "stranger@test.com"}).json()["detail"]["code"] == "share_not_found"

    stop_id = _stop(w, {"glob": FOLDER}).json()["stop"]["stop_id"]
    own_chat = _session("analyst@test.com")
    in_chat = w.client.post(
        f"{OWNER}/shares/clear-stop",
        json={"stop_id": stop_id},
        headers=_bearer(_session_token("analyst@test.com", own_chat.id)),
    )
    assert in_chat.status_code == 404
    from_mcp = w.client.post(
        f"{OWNER}/shares/clear-stop",
        json={"stop_id": stop_id},
        headers={**_bearer(w.tokens.owner), "X-Agnes-Client": "mcp"},
    )
    assert from_mcp.status_code == 404
    w.client.cookies.clear()
    from_browser = w.client.post(
        f"{OWNER}/shares/clear-stop", json={"stop_id": stop_id}, cookies={"access_token": w.tokens.owner_session}
    )
    w.client.cookies.clear()
    session_bearer = w.client.post(
        f"{OWNER}/shares/clear-stop", json={"stop_id": stop_id}, headers=_bearer(w.tokens.owner_session)
    )
    assert from_browser.status_code == session_bearer.status_code == 404
    assert _read(w, w.readers.max).status_code == 404

    cleared = w.client.post(f"{OWNER}/shares/clear-stop", json={"stop_id": stop_id}, headers=_bearer(w.tokens.owner))
    assert cleared.status_code == 200, cleared.text
    assert _read(w, w.readers.max).status_code == 200
    listed = w.client.get(f"{OWNER}/shares", headers=_bearer(w.tokens.owner)).json()
    assert [(s["stop_id"], bool(s["cleared_at"])) for s in listed["cleared_stops"]] == [(stop_id, True)]
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT params, result FROM audit_log WHERE action = 'knowledge_repository.share_stop_cleared' "
                "ORDER BY timestamp"
            )
        ).all()
    assert [row[1] for row in rows] == [None, None, None, None, "success"]
    params = rows[-1][0] if isinstance(rows[-1][0], dict) else json.loads(rows[-1][0])
    assert params["credential"] == "pat" and params["glob"] == FOLDER


def test_a_person_the_share_admits_through_a_group_can_be_stopped_alone(shared_world):
    w = shared_world
    stopped = _stop(w, {"glob": FOLDER, "person": "teammate@test.com"})
    assert stopped.status_code == 201, stopped.text
    assert _read(w, w.readers.teammate).status_code == 404
    assert _read(w, w.readers.former).status_code == 200


def test_a_vault_that_carries_scout_config_gets_the_narrowing_written_back(shared_world):
    from src.knowledge_repository import owner_shares, storage

    w = shared_world
    _sync(w, {"scout-config.yaml": CONFIG}, "config")
    stopped = _stop(w, {"glob": FOLDER, "person": "michal@test.com"})
    assert stopped.json()["stop"]["write_back"] == "pending"

    result = owner_shares.run_write_back({"user_id": "analyst1"})
    assert result["written"] == 1
    head = storage.head("analyst1")
    entry = storage.tree_blobs("analyst1", head)["scout-config.yaml"]
    written = storage.read_blob("analyst1", entry[0]).decode()
    assert written == CONFIG.replace(', "person:michal@test.com"', "").replace(
        '    - {glob: "knowledge-base/projects/agnes/**", scope: ["person:max@test.com"]}',
        "    - {glob: knowledge-base/projects/agnes/**, scope: ['person:max@test.com']}",
    )
    status = w.client.get("/api/me/knowledge-repository", headers=_bearer(w.tokens.owner)).json()
    assert status["pending_server_commits"] == 1
    listed = w.client.get(f"{OWNER}/shares", headers=_bearer(w.tokens.owner)).json()
    assert listed["shares"][0]["stops"][0]["written_sha"] == head
    assert _read(w, _pat("michal1", "michal@test.com")).status_code == 404


def test_a_pending_write_back_reaches_the_vault_of_the_account_the_owner_was_merged_into(shared_world):
    from src.accounts.merge import merge_accounts
    from src.knowledge_repository import owner_shares, storage
    from src.repositories import users_repo

    w = shared_world
    _sync(w, {"scout-config.yaml": CONFIG}, "config")
    assert _stop(w, {"glob": FOLDER, "person": "michal@test.com"}).json()["stop"]["write_back"] == "pending"
    users_repo().create(id="original1", email="original@test.com", name="Original Account")

    report = merge_accounts("original1", "analyst1", keep_email="merged", actor_id="admin1")

    assert report.files_status == "done"
    assert owner_shares.run_write_back({"user_id": "original1"})["written"] == 1
    head = storage.head("original1")
    written = storage.read_blob("original1", storage.tree_blobs("original1", head)["scout-config.yaml"][0]).decode()
    assert "person:michal@test.com" not in written
    assert "person:max@test.com" in written


def test_a_stop_cleared_before_the_write_back_runs_never_reaches_the_vault(shared_world):
    from src.knowledge_repository import owner_shares, storage

    w = shared_world
    _sync(w, {"scout-config.yaml": CONFIG}, "config")
    head = storage.head("analyst1")
    stop_id = _stop(w, {"glob": FOLDER, "person": "michal@test.com"}).json()["stop"]["stop_id"]
    cleared = w.client.post(f"{OWNER}/shares/clear-stop", json={"stop_id": stop_id}, headers=_bearer(w.tokens.owner))
    assert cleared.status_code == 200, cleared.text

    assert owner_shares.run_write_back({"user_id": "analyst1"}) == {"written": 0}
    assert storage.head("analyst1") == head
    listed = w.client.get(f"{OWNER}/shares", headers=_bearer(w.tokens.owner)).json()
    assert [s["write_back"] for s in listed["cleared_stops"]] == ["pending"]


def test_the_write_back_refuses_a_config_it_cannot_narrow_without_touching_the_rest():
    from src.knowledge_repository.owner_shares import rewrite_config

    stops = [(FOLDER, "person:michal@test.com")]
    assert rewrite_config(CONFIG, [(FOLDER, None)]).count("federation_defaults: []") == 1
    anchored = CONFIG.replace("  federation_defaults:\n", "  federation_defaults: &shared\n") + "copy: *shared\n"
    assert rewrite_config(anchored, stops) is None
    assert rewrite_config("privacy: [not, a, mapping]\n", stops) is None
    assert rewrite_config(CONFIG, [("knowledge-base/topics/**", None)]) == CONFIG
    last_in_privacy = CONFIG.replace("  local_only_add: [trading/]\n", "")
    narrowed = rewrite_config(last_in_privacy, stops)
    assert narrowed is not None and narrowed.endswith("schedule:\n  briefing: '07:00'\n")
    assert "michal" not in narrowed and "person:max@test.com" in narrowed
