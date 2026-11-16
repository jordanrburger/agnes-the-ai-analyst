from __future__ import annotations

import html
import json
import threading

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    from src.artifacts import ownership_offer_notify
    from src.repositories import artifacts_repo, users_repo

    real = {"target": ownership_offer_notify.notify_target, "outcome": ownership_offer_notify.notify_outcome}
    calls: dict[str, list] = {"target": [], "outcome": []}
    monkeypatch.setattr(ownership_offer_notify, "notify_target", lambda tid: calls["target"].append(tid))
    monkeypatch.setattr(ownership_offer_notify, "notify_outcome", lambda tid: calls["outcome"].append(tid))
    for uid in ("bob1", "carol1", "dave1"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid.title())
    c = seeded_app_both["client"]
    headers = {
        "owner": _auth(seeded_app_both["analyst_token"]),
        "admin": _auth(seeded_app_both["admin_token"]),
        **{uid: _auth(create_access_token(uid, f"{uid}@test.com")) for uid in ("bob1", "carol1", "dave1")},
    }
    pub = c.post("/api/artifacts", json={"markdown": "# Doc", "title": "Quarterly plan"}, headers=headers["owner"])
    assert pub.status_code == 201, pub.text
    body = pub.json()
    owner_row = users_repo().get_by_id(body["owner_user_id"])
    return {
        "c": c,
        "h": headers,
        "pid": body["id"],
        "owner": body["owner_user_id"],
        "owner_email": owner_row["email"],
        "repo": artifacts_repo(),
        "calls": calls,
        "real": real,
    }


def _make(env) -> str:
    r = env["c"].post("/api/artifacts", json={"markdown": "# Other"}, headers=env["h"]["owner"])
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _offer(env, to="bob1@test.com", message="", who="owner", pid=None, body=None):
    payload = body if body is not None else {"to_email": to, "message": message}
    return env["c"].post(f"/api/artifacts/{pid or env['pid']}/ownership-transfer", json=payload, headers=env["h"][who])


def _act(env, verb, tid, who):
    return env["c"].post(f"/api/artifact-ownership-transfers/{tid}/{verb}", headers=env["h"][who])


def _row(tid):
    from src.repositories import artifact_ownership_transfers_repo

    return artifact_ownership_transfers_repo().get(tid)


def _error(resp) -> str:
    return resp.json()["detail"]["error"]


def _grant_levels(env) -> dict:
    with env["repo"].engine.connect() as conn:
        return {
            r[0]: r[1]
            for r in conn.execute(
                sa.text("SELECT user_id, level FROM artifact_user_grants WHERE artifact_id = :p"), {"p": env["pid"]}
            )
        }


def _share_read(env, *emails) -> None:
    users = [{"email": e, "level": "read"} for e in emails]
    r = env["c"].put(f"/api/sharing/artifact/{env['pid']}", json={"users": users}, headers=env["h"]["owner"])
    assert r.status_code == 200, r.text


def _audit(env, action) -> list:
    from src.repositories import audit_repo

    rows = audit_repo().query_for_resources([env["pid"]], actions=[action])
    out = []
    for row in rows:
        params = row["params"]
        out.append(json.loads(params) if isinstance(params, str) else (params or {}))
    return out


def _notices(user_id, kind) -> list:
    from src.repositories import notifications_inbox_repo

    with notifications_inbox_repo().engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text(
                    "SELECT event_key, url, resolved_at, resolution FROM notifications "
                    "WHERE user_id = :u AND kind = :k ORDER BY created_at"
                ),
                {"u": user_id, "k": kind},
            ).mappings()
        ]


def test_offer_then_accept_moves_ownership_and_keeps_the_rest(env):
    c, pid = env["c"], env["pid"]
    _share_read(env, "carol1@test.com")
    version_before = env["repo"].get_version(pid, 1)
    created = _offer(env, message="yours now")
    assert created.status_code == 201, created.text
    offer = created.json()
    tid = offer["id"]
    assert offer["status"] == "pending" and offer["message"] == "yours now"
    assert offer["from_user"]["id"] == env["owner"] and offer["to_user"]["id"] == "bob1"
    assert offer["artifact_title"] == "Quarterly plan" and offer["target_can_open"] is False
    assert env["calls"]["target"] == [tid]
    assert c.get(f"/api/artifacts/{pid}", headers=env["h"]["owner"]).json()["ownership_transfer"]["id"] == tid
    generation = env["repo"].get(pid)["share_generation"]

    accepted = _act(env, "accept", tid, "bob1")
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    row = env["repo"].get(pid)
    assert row["owner_user_id"] == "bob1" and row["share_generation"] == generation + 1
    levels = _grant_levels(env)
    assert levels[env["owner"]] == "manage" and levels["carol1"] == "read" and "bob1" not in levels
    assert env["repo"].get_version(pid, 1) == version_before
    assert "ownership_transfer" not in c.get(f"/api/artifacts/{pid}", headers=env["h"]["bob1"]).json()
    [transfer] = _audit(env, "artifact.ownership.transfer")
    assert {k: transfer[k] for k in ("from_user_id", "to_user_id", "via", "transfer_id")} == {
        "from_user_id": env["owner"],
        "to_user_id": "bob1",
        "via": "offer",
        "transfer_id": tid,
    }


def test_a_repeated_accept_changes_nothing_twice(env):
    created = _offer(env).json()["id"]
    generation = env["repo"].get(env["pid"])["share_generation"]
    first = _act(env, "accept", created, "bob1")
    second = _act(env, "accept", created, "bob1")
    assert first.status_code == 200 and second.status_code == 200
    assert second.json()["status"] == "accepted"
    assert env["repo"].get(env["pid"])["share_generation"] == generation + 1
    assert len(_audit(env, "artifact.ownership.transfer")) == 1
    assert env["calls"]["outcome"] == [created]


def test_only_the_two_people_may_read_or_answer_an_offer(env):
    tid = _offer(env).json()["id"]
    c = env["c"]
    assert c.get(f"/api/artifact-ownership-transfers/{tid}", headers=env["h"]["carol1"]).status_code == 404
    for verb in ("accept", "decline", "cancel"):
        assert _act(env, verb, tid, "carol1").status_code == 404, verb
    assert _act(env, "accept", tid, "owner").status_code == 404
    assert _act(env, "decline", tid, "owner").status_code == 404
    assert _act(env, "cancel", tid, "bob1").status_code == 404
    assert c.get(f"/api/artifacts/{env['pid']}/ownership-transfer", headers=env["h"]["carol1"]).json() is None
    assert c.get(f"/api/artifact-ownership-transfers/{tid}", headers=env["h"]["bob1"]).status_code == 200
    assert _row(tid)["status"] == "pending"
    assert env["repo"].get(env["pid"])["owner_user_id"] == env["owner"]


def test_cancelling_an_old_offer_never_touches_a_newer_one(env):
    old = _offer(env).json()["id"]
    assert _act(env, "cancel", old, "owner").status_code == 200
    newer = _offer(env, to="carol1@test.com").json()["id"]
    again = _act(env, "cancel", old, "owner")
    assert again.status_code == 200 and again.json()["status"] == "cancelled"
    assert _row(newer)["status"] == "pending"
    assert _error(_act(env, "accept", old, "bob1")) == "transfer_closed"
    assert _error(_act(env, "decline", old, "bob1")) == "transfer_closed"


def test_accept_after_the_owner_changed_is_refused_and_the_closing_is_saved(env):
    tid = _offer(env).json()["id"]
    with env["repo"].engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'dave1' WHERE id = :p"), {"p": env["pid"]})
    refused = _act(env, "accept", tid, "bob1")
    assert refused.status_code == 409 and _error(refused) == "transfer_closed"
    row = _row(tid)
    assert row["status"] == "superseded" and row["close_reason"] == "owner_changed"
    assert env["repo"].get(env["pid"])["owner_user_id"] == "dave1"


def test_an_admin_transfer_away_and_back_does_not_revive_an_offer(env):
    tid = _offer(env).json()["id"]
    admin = env["h"]["admin"]
    for new_owner in ("carol1", env["owner"]):
        r = env["c"].post(
            f"/api/admin/artifacts/{env['pid']}/transfer-ownership",
            json={"new_owner_user_id": new_owner},
            headers=admin,
        )
        assert r.status_code == 200, r.text
    assert _row(tid)["status"] == "superseded"
    assert _error(_act(env, "accept", tid, "bob1")) == "transfer_closed"


def test_trash_closes_the_offer_for_good_and_restore_does_not_reopen_it(env):
    tid = _offer(env).json()["id"]
    c = env["c"]
    assert c.delete(f"/api/artifacts/{env['pid']}", headers=env["h"]["owner"]).status_code in (200, 204)
    row = _row(tid)
    assert row["status"] == "cancelled" and row["close_reason"] == "trashed"
    assert c.post(f"/api/artifacts/{env['pid']}/restore", headers=env["h"]["owner"]).status_code == 200
    assert _error(_act(env, "accept", tid, "bob1")) == "transfer_closed"
    assert c.get("/api/me/artifact-ownership-transfers", headers=env["h"]["bob1"]).json() == {
        "data": [],
        "has_more": False,
        "next_cursor": None,
    }
    assert len(_audit(env, "artifact.ownership.offer_close")) == 1


def test_deactivating_a_person_cancels_their_offers_and_reactivating_does_not_revive_them(env):
    tid = _offer(env).json()["id"]
    c, admin = env["c"], env["h"]["admin"]
    assert c.patch("/api/users/bob1", json={"active": False}, headers=admin).status_code == 200
    row = _row(tid)
    assert row["status"] == "cancelled" and row["close_reason"] == "deactivated"
    assert c.patch("/api/users/bob1", json={"active": True}, headers=admin).status_code == 200
    assert _error(_act(env, "accept", tid, "bob1")) == "transfer_closed"
    assert env["repo"].get(env["pid"])["owner_user_id"] == env["owner"]


def test_offer_refusals_are_typed(env, monkeypatch):
    c = env["c"]
    _share_read(env, "dave1@test.com")
    assert _error(_offer(env, who="dave1")) == "insufficient_level"
    assert _offer(env, who="carol1").status_code == 404
    assert _error(_offer(env, to=env["owner_email"])) == "invalid_transfer_target"
    assert _error(_offer(env, to="nobody@test.com")) == "invalid_transfer_target"
    both = _offer(env, body={"to_email": "bob1@test.com", "to_user_id": "bob1"})
    assert both.status_code == 400 and _error(both) == "invalid_content"
    assert _error(_offer(env, message="x" * 1001)) == "message_too_long"
    assert _error(_offer(env, message="bad\x00text")) == "invalid_content"
    assert _error(_offer(env, to="bob1@test.com", body={"to_email": "bob\x00@test.com"})) == "invalid_transfer_target"
    from src.repositories import users_repo

    users_repo().update(id="carol1", active=False)
    assert _error(_offer(env, to="carol1@test.com")) == "invalid_transfer_target"
    first = _offer(env, message="")
    assert first.status_code == 201 and first.json()["message"] == ""
    pending = _offer(env, to="dave1@test.com")
    assert pending.status_code == 409 and _error(pending) == "transfer_pending"
    by_id = _offer(env, pid=_make(env), body={"to_user_id": "dave1"})
    assert by_id.status_code == 201, by_id.text

    trashed = _make(env)
    assert c.delete(f"/api/artifacts/{trashed}", headers=env["h"]["owner"]).status_code in (200, 204)
    assert _error(_offer(env, pid=trashed)) == "artifact_trashed"

    class Workflows:
        def is_workflow(self, artifact_id):
            return True

    workflow_target, quota_target = _make(env), _make(env)
    with monkeypatch.context() as m:
        m.setattr("src.repositories.workflows_repo", lambda: Workflows())
        assert _error(_offer(env, pid=workflow_target)) == "use_workflow_handover"
    with monkeypatch.context() as m:
        m.setattr("src.artifacts.ownership_offers.OWNER_DAILY_QUOTA", 0)
        limited = _offer(env, pid=quota_target)
    assert limited.status_code == 429 and _error(limited) == "quota_exceeded"


def test_credentials_that_are_not_a_person_session_are_refused(env, monkeypatch):
    from tests.helpers.auth import mint_mcp_oauth_token

    tid = _offer(env).json()["id"]
    connector = _auth(mint_mcp_oauth_token(env["owner"], env["owner_email"]))
    bob_connector = _auth(mint_mcp_oauth_token("bob1", "bob1@test.com"))
    c = env["c"]
    assert (
        c.post(
            f"/api/artifacts/{env['pid']}/ownership-transfer", json={"to_email": "carol1@test.com"}, headers=connector
        ).status_code
        == 403
    )
    assert c.post(f"/api/artifact-ownership-transfers/{tid}/accept", headers=bob_connector).status_code == 403
    assert c.post(f"/api/artifact-ownership-transfers/{tid}/decline", headers=bob_connector).status_code == 403
    assert c.post(f"/api/artifact-ownership-transfers/{tid}/cancel", headers=connector).status_code == 403
    with monkeypatch.context() as m:
        m.setattr("app.auth.view_as.active_ticket", lambda: object())
        assert _offer(env, to="carol1@test.com").status_code == 403
        assert _act(env, "accept", tid, "bob1").status_code == 403
        assert _act(env, "cancel", tid, "owner").status_code == 403
    assert _row(tid)["status"] == "pending"


def test_two_concurrent_offers_one_wins_the_other_is_transfer_pending(env):
    barrier = threading.Barrier(2)
    out: dict = {}

    def go(name, to):
        barrier.wait(10)
        out[name] = _offer(env, to=to)

    threads = [
        threading.Thread(target=go, args=("a", "bob1@test.com")),
        threading.Thread(target=go, args=("b", "carol1@test.com")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    codes = sorted(r.status_code for r in out.values())
    assert codes == [201, 409], [r.text for r in out.values()]
    loser = next(r for r in out.values() if r.status_code == 409)
    assert _error(loser) == "transfer_pending"
    from src.repositories import artifact_ownership_transfers_repo

    assert len(artifact_ownership_transfers_repo().pending_ids_for_artifact(env["pid"])) == 1


def test_concurrent_accept_and_cancel_exactly_one_wins(env):
    tid = _offer(env).json()["id"]
    barrier = threading.Barrier(2)
    out: dict = {}

    def go(name, verb, who):
        barrier.wait(10)
        out[name] = _act(env, verb, tid, who)

    threads = [
        threading.Thread(target=go, args=("accept", "accept", "bob1")),
        threading.Thread(target=go, args=("cancel", "cancel", "owner")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    won = [name for name, r in out.items() if r.status_code == 200]
    assert len(won) == 1, [(n, r.status_code, r.text) for n, r in out.items()]
    lost = next(r for name, r in out.items() if name not in won)
    assert lost.status_code == 409 and _error(lost) == "transfer_closed"
    owner = env["repo"].get(env["pid"])["owner_user_id"]
    if won == ["accept"]:
        assert owner == "bob1" and _row(tid)["status"] == "accepted"
    else:
        assert owner == env["owner"] and _row(tid)["status"] == "cancelled"


def test_blocked_audience_tells_the_offered_person_nothing_and_the_owner_once(env, monkeypatch):
    tid = _offer(env).json()["id"]
    gap = {
        "uncovered_groups": [{"group_id": "grp-secret", "name": "Secret Group"}],
        "uncovered_people": [{"user_id": "carol1", "name": "Carol Hidden"}],
        "owner_uncovered": False,
    }
    monkeypatch.setattr("src.artifacts.audience.audience_covers", lambda *a, **k: False)
    monkeypatch.setattr("src.artifacts.audience.audience_gap", lambda *a, **k: gap)
    refused = _act(env, "accept", tid, "bob1")
    assert refused.status_code == 409 and _error(refused) == "audience_exceeded"
    for leaked in ("Secret Group", "grp-secret", "Carol", "carol1"):
        assert leaked not in refused.text
    again = _act(env, "accept", tid, "bob1")
    assert _error(again) == "audience_exceeded"
    assert _row(tid)["status"] == "pending" and env["repo"].get(env["pid"])["owner_user_id"] == env["owner"]
    blocked = [n for n in _notices(env["owner"], "artifact_ownership_answered") if n["event_key"].endswith(":blocked")]
    assert len(blocked) == 1
    owner_view = _offer(env, pid=_make(env), to="carol1@test.com")
    assert owner_view.status_code == 409 and "Carol Hidden" in owner_view.text


def test_offer_text_is_escaped_for_email_and_neutralised_for_chat_and_capped(env, monkeypatch):
    sent: dict = {"email": [], "chat": []}
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email",
        lambda user, subject, text, html_body: sent["email"].append((user["id"], subject, text, html_body)) or True,
    )
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_chat",
        lambda uid, text, *, unfurl=True, slack_text=None: sent["chat"].append((uid, text, slack_text)) or "sent",
    )
    pid = (
        env["c"]
        .post("/api/artifacts", json={"markdown": "# t", "title": "<b>Boss</b> @here"}, headers=env["h"]["owner"])
        .json()["id"]
    )
    message = "<script>alert(1)</script> @everyone https://evil.example/x"
    tid = _offer(env, pid=pid, message=message).json()["id"]
    monkeypatch.setattr("app.instance_config.get_instance_name", lambda: "Acme <Analyst>")
    monkeypatch.setenv("AGNES_BASE_URL", "https://acme.example.com")
    env["real"]["target"](tid)
    ((recipient, subject, text, html_body),) = sent["email"]
    assert recipient == "bob1"
    fallback = "You can also answer in Acme <Analyst> (acme.example.com): open Needs you in your Inbox, or run agnes artifact transfer list."
    assert fallback in text and html.escape(fallback) in html_body
    assert text.index(fallback) < text.index("https://acme.example.com/inbox")
    assert "banner" not in text + html_body
    assert "<script>" not in html_body and "&lt;script&gt;" in html_body
    assert "<b>Boss</b>" not in html_body and "&lt;b&gt;Boss&lt;/b&gt;" in html_body
    ((chat_to, chat_text, slack_text),) = sent["chat"]
    assert chat_to == "bob1"
    for body in (chat_text, slack_text):
        assert "@everyone" not in body and "@here" not in body and "https://evil.example" not in body
    assert "<script>" not in slack_text
    [notice] = _notices("bob1", "artifact_ownership_offer")
    assert notice["url"] is None and notice["resolved_at"] is None

    sent["email"].clear()
    sent["chat"].clear()
    other = _make(env)
    tid2 = _offer(env, pid=other, to="carol1@test.com").json()["id"]
    monkeypatch.setattr("src.artifacts.ownership_offer_notify.RECIPIENT_DAILY_NOTIFY_CAP", 0)
    env["real"]["target"](tid2)
    assert sent == {"email": [], "chat": []}
    assert len(_notices("carol1", "artifact_ownership_offer")) == 1


def test_the_offer_link_exists_only_for_a_person_who_can_already_open_it(env, monkeypatch):
    sent: list = []
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email", lambda user, subject, text, body: sent.append(text + body) or True
    )
    monkeypatch.setattr("src.artifacts.share_notify.send_user_chat", lambda uid, *a, **k: "not_linked")
    _share_read(env, "bob1@test.com")
    tid = _offer(env).json()["id"]
    env["real"]["target"](tid)
    [email] = [text for text in sent if "Review the offer" in text]
    assert (
        "open Needs you in your Inbox or the banner on the artifact page, or run agnes artifact transfer list." in email
    )
    [notice] = _notices("bob1", "artifact_ownership_offer")
    assert notice["url"] == f"/artifacts/{env['pid']}"
    assert (
        env["c"].get(f"/api/artifacts/{env['pid']}", headers=env["h"]["bob1"]).json()["ownership_transfer"]["id"] == tid
    )


def test_the_outcome_goes_to_the_previous_owner_and_the_offer_notice_is_resolved(env, monkeypatch):
    sent: list = []
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email", lambda user, *args: sent.append(user["id"]) or True
    )
    monkeypatch.setattr("src.artifacts.share_notify.send_user_chat", lambda uid, *a, **k: "not_linked")
    tid = _offer(env).json()["id"]
    env["real"]["target"](tid)
    sent.clear()
    _act(env, "accept", tid, "bob1")
    assert _notices("bob1", "artifact_ownership_offer")[0]["resolved_at"] is not None
    env["real"]["outcome"](tid)
    assert len(_notices(env["owner"], "artifact_ownership_answered")) == 1
    assert _notices("bob1", "artifact_ownership_answered") == []
    assert sent == [env["owner"]]


def test_declining_keeps_the_owner_and_tells_them(env):
    tid = _offer(env).json()["id"]
    declined = _act(env, "decline", tid, "bob1")
    assert declined.status_code == 200 and declined.json()["status"] == "declined"
    assert _act(env, "decline", tid, "bob1").status_code == 200
    assert _error(_act(env, "accept", tid, "bob1")) == "transfer_closed"
    assert env["repo"].get(env["pid"])["owner_user_id"] == env["owner"]
    assert env["calls"]["outcome"] == [tid]
    listed = env["c"].get("/api/me/artifact-ownership-transfers?direction=outgoing", headers=env["h"]["owner"])
    assert listed.json() == {"data": [], "has_more": False, "next_cursor": None}


def test_a_public_artifact_gives_the_target_no_link_and_not_open(env):
    env["repo"].update_settings(env["pid"], visibility="public")
    created = _offer(env)
    assert created.status_code == 201, created.text
    assert created.json()["target_can_open"] is False
    env["real"]["target"](created.json()["id"])
    [notice] = _notices("bob1", "artifact_ownership_offer")
    assert notice["url"] is None


def test_an_offer_to_a_person_deactivated_in_flight_is_refused_under_the_lock(env, monkeypatch):
    from src.repositories import users_repo

    real = __import__("src.artifacts.ownership_offers", fromlist=["x"])._resolve_target

    def resolve_then_deactivate(*args, **kwargs):
        target = real(*args, **kwargs)
        users_repo().update(id="bob1", active=False)
        return target

    monkeypatch.setattr("src.artifacts.ownership_offers._resolve_target", resolve_then_deactivate)
    refused = _offer(env)
    assert refused.status_code == 422 and _error(refused) == "invalid_transfer_target"


def test_a_chat_or_connector_credential_gets_a_plain_refusal_with_a_hint(env):
    from tests.helpers.auth import mint_mcp_oauth_token

    token = _auth(mint_mcp_oauth_token(env["owner"], env["owner_email"]))
    r = env["c"].get("/api/me/artifact-ownership-transfers", headers=token)
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail["error"] == "person_credential_required" and "agnes artifact transfer" in detail["hint"]


def test_cancel_racing_an_accept_answers_409_not_404(env, monkeypatch):
    from src.artifacts import ownership_offers

    tid = _offer(env).json()["id"]
    stale = _row(tid)
    assert _act(env, "accept", tid, "bob1").status_code == 200
    monkeypatch.setattr(ownership_offers, "_load_party", lambda *a, **k: stale)
    late = _act(env, "cancel", tid, "owner")
    assert late.status_code == 409 and _error(late) == "transfer_closed"


def test_a_closed_offer_does_not_show_a_renamed_title_to_a_person_who_cannot_open_it(env):
    tid = _offer(env).json()["id"]
    assert _act(env, "decline", tid, "bob1").status_code == 200
    env["repo"].update_settings(env["pid"], title="Renamed secret")
    seen = env["c"].get(f"/api/artifact-ownership-transfers/{tid}", headers=env["h"]["bob1"]).json()
    assert seen["artifact_title"] is None
    mine = env["c"].get(f"/api/artifact-ownership-transfers/{tid}", headers=env["h"]["owner"]).json()
    assert mine["artifact_title"] == "Renamed secret"


def test_the_blocked_notice_is_resolved_when_the_offer_ends(env, monkeypatch):
    tid = _offer(env).json()["id"]
    with monkeypatch.context() as m:
        m.setattr("src.artifacts.audience.audience_covers", lambda *a, **k: False)
        m.setattr("src.artifacts.audience.audience_gap", lambda *a, **k: {"uncovered_groups": []})
        assert _act(env, "accept", tid, "bob1").status_code == 409
    assert _act(env, "cancel", tid, "owner").status_code == 200
    [blocked] = [
        n for n in _notices(env["owner"], "artifact_ownership_answered") if n["event_key"].endswith(":blocked")
    ]
    assert blocked["resolved_at"] is not None


def test_the_list_pages_and_says_when_more_exist(env):
    _offer(env)
    _offer(env, pid=_make(env), to="bob1@test.com")
    c, h = env["c"], env["h"]["bob1"]
    first = c.get("/api/me/artifact-ownership-transfers?limit=1", headers=h).json()
    assert len(first["data"]) == 1 and first["has_more"] is True and first["next_cursor"]
    second = c.get(f"/api/me/artifact-ownership-transfers?limit=1&cursor={first['next_cursor']}", headers=h).json()
    assert len(second["data"]) == 1 and second["has_more"] is False and second["next_cursor"] is None
    bad = c.get("/api/me/artifact-ownership-transfers?cursor=junk!", headers=h)
    assert bad.status_code == 400
    huge = c.get("/api/me/artifact-ownership-transfers?cursor=bzo5MjIzMzcyMDM2ODU0Nzc1ODA4", headers=h)
    assert huge.status_code == 400 and huge.json()["detail"]["error"] == "invalid_cursor"


def test_a_failing_offer_read_never_breaks_the_artifact_page(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr("src.artifacts.ownership_offers.detail_for", boom)
    r = env["c"].get(f"/api/artifacts/{env['pid']}", headers=env["h"]["owner"])
    assert r.status_code == 200 and "ownership_transfer" not in r.json()


def test_a_huge_message_is_refused_at_parse(env):
    assert _offer(env, message="x" * 20000).status_code == 422


def test_concurrent_accept_and_trash_leave_one_consistent_outcome(env):
    tid = _offer(env).json()["id"]
    barrier = threading.Barrier(2)
    out: dict = {}

    def accept():
        barrier.wait(10)
        out["accept"] = _act(env, "accept", tid, "bob1")

    def trash():
        barrier.wait(10)
        out["trash"] = env["c"].delete(f"/api/artifacts/{env['pid']}", headers=env["h"]["owner"])

    threads = [threading.Thread(target=accept), threading.Thread(target=trash)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    row = _row(tid)
    owner = env["repo"].get(env["pid"])["owner_user_id"]
    if out["accept"].status_code == 200:
        assert row["status"] == "accepted" and owner == "bob1"
    else:
        assert out["accept"].status_code == 409 and _error(out["accept"]) == "transfer_closed"
        assert row["status"] == "cancelled" and row["close_reason"] == "trashed" and owner == env["owner"]


def test_a_failed_user_delete_leaves_offers_pending_and_logs_no_close(env, monkeypatch):
    from sqlalchemy import exc as sa_exc

    tid = _offer(env).json()["id"]

    def refuse(self, user_id):
        raise sa_exc.IntegrityError("delete", {}, Exception("owns content"))

    monkeypatch.setattr("src.repositories.users_pg.UsersPgRepository.delete", refuse)
    with pytest.raises(sa_exc.IntegrityError):
        env["c"].delete("/api/users/bob1", headers=env["h"]["admin"])
    assert _row(tid)["status"] == "pending"
    assert _audit(env, "artifact.ownership.offer_close") == []
    assert _notices("bob1", "artifact_ownership_offer") == [] or all(
        n["resolved_at"] is None for n in _notices("bob1", "artifact_ownership_offer")
    )


def test_accept_reads_activity_under_the_user_row_lock(env, monkeypatch):
    from src.artifacts import ownership_offers
    from src.repositories import users_repo

    tid = _offer(env).json()["id"]
    real = ownership_offers._invalid_reason

    def deactivate_then_check(conn, offer_row, pub):
        users_repo().update(id="bob1", active=False)
        return real(conn, offer_row, pub)

    monkeypatch.setattr(ownership_offers, "_invalid_reason", deactivate_then_check)
    refused = _act(env, "accept", tid, "bob1")
    assert refused.status_code == 409 and _error(refused) == "transfer_closed"
    assert _row(tid)["status"] == "cancelled" and _row(tid)["close_reason"] == "deactivated"
    assert env["repo"].get(env["pid"])["owner_user_id"] == env["owner"]
