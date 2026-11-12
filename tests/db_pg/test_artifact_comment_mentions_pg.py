from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Comment mentions are Postgres-only (A3 ratchet)")
    from src.repositories import users_repo

    for uid, name in (("bob1", "Bob Reader"), ("carol1", "Carol Editor"), ("dave1", "Dave Outsider")):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=name)
    c = seeded_app_both["client"]
    owner = _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Doc\n\nBody."}, headers=owner).json()
    shared = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={
            "users": [
                {"email": "bob1@test.com", "level": "read"},
                {"email": "carol1@test.com", "level": "manage"},
            ]
        },
        headers=owner,
    )
    assert shared.status_code == 200, shared.text
    return {"c": c, "owner": owner, "pub": pub, "id": pub["id"]}


def _token(uid: str) -> dict:
    from app.auth.jwt import create_access_token

    return _auth(create_access_token(uid, f"{uid}@test.com"))


def _comment(env, who: dict, **payload):
    return env["c"].post(f"/api/artifacts/{env['id']}/comments", json={"body": "hello", **payload}, headers=who)


def _mentions_rows(pg_engine_url=None):
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT target_id, mentioned_user_id, delivered_at FROM artifact_comment_mentions")
        ).all()


def test_mention_is_stored_structured_and_queues_a_job(env):
    r = _comment(env, env["owner"], body="@Bob Reader please look", mentions=["bob1"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["mentions"] == [{"user_id": "bob1", "name": "Bob Reader"}]
    assert [(m[0], m[1]) for m in _mentions_rows()] == [(body["id"], "bob1")]
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        jobs = conn.execute(sa.text("SELECT payload_json FROM jobs WHERE kind = 'artifact-mention-deliver'")).all()
    assert len(jobs) == 1


def test_mention_by_email_resolves(env):
    r = _comment(env, env["owner"], mentions=["BOB1@test.com"])
    assert r.status_code == 201, r.text
    assert r.json()["mentions"][0]["user_id"] == "bob1"


def test_mention_of_a_person_without_access_is_refused_naming_them(env):
    r = _comment(env, env["owner"], mentions=["dave1"])
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "mention_not_allowed"
    assert "Dave Outsider" in detail["message"]
    assert detail["user_id"] == "dave1"
    assert _mentions_rows() == []
    assert env["c"].get(f"/api/artifacts/{env['id']}/comments", headers=env["owner"]).json()["data"] == []


def test_unknown_mention_is_refused(env):
    r = _comment(env, env["owner"], mentions=["nobody@test.com"])
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "mention_not_allowed"


def test_self_mention_notifies_nobody(env):
    r = _comment(env, env["owner"], mentions=["analyst1"])
    assert r.status_code == 201, r.text
    assert r.json()["mentions"] == []
    assert _mentions_rows() == []


def test_private_thread_mentions_only_editors_and_the_author(env):
    env["c"].patch(f"/api/artifacts/{env['id']}", json={"comments_visible": False}, headers=env["owner"])

    refused = _comment(env, env["owner"], mentions=["bob1"])
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["user_id"] == "bob1"

    allowed = _comment(env, env["owner"], mentions=["carol1"])
    assert allowed.status_code == 201, allowed.text

    bob = _token("bob1")
    bobs = _comment(env, bob, body="mine")
    assert bobs.status_code == 201, bobs.text
    bobs_thread = bobs.json()["id"]
    own_reply = env["c"].post(
        f"/api/artifacts/{env['id']}/comments/{bobs_thread}/replies",
        json={"body": "adding", "mentions": ["carol1"]},
        headers=bob,
    )
    assert own_reply.status_code == 201, own_reply.text
    assert own_reply.json()["mentions"] == [{"user_id": "carol1", "name": "Carol Editor"}]


def test_reply_mention_validates_against_the_thread_readers(env):
    env["c"].patch(f"/api/artifacts/{env['id']}", json={"comments_visible": False}, headers=env["owner"])
    thread = _comment(env, _token("bob1"), body="bob's own").json()["id"]
    r = env["c"].post(
        f"/api/artifacts/{env['id']}/comments/{thread}/replies",
        json={"body": "ping", "mentions": ["dave1"]},
        headers=env["owner"],
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["user_id"] == "dave1"


def test_mentionable_people_are_filtered_by_thread_visibility(env):
    env["c"].patch(f"/api/artifacts/{env['id']}", json={"comments_visible": False}, headers=env["owner"])
    url = f"/api/artifacts/{env['id']}/comments/mentionable"

    new_thread = env["c"].get(url, params={"q": "1@test.com"}, headers=env["owner"]).json()["data"]
    assert {p["user_id"] for p in new_thread} == {"carol1"}

    thread = _comment(env, _token("bob1"), body="bob's own").json()["id"]
    on_bobs = env["c"].get(url, params={"q": "1@test.com", "thread": thread}, headers=env["owner"]).json()["data"]
    assert {p["user_id"] for p in on_bobs} == {"bob1", "carol1"}

    env["c"].patch(f"/api/artifacts/{env['id']}", json={"comments_visible": True}, headers=env["owner"])
    everyone = env["c"].get(url, params={"q": "1@test.com"}, headers=env["owner"]).json()["data"]
    assert {p["user_id"] for p in everyone} == {"bob1", "carol1"}


def _share_with_admin(env, level: str | None):
    users = [
        {"email": "bob1@test.com", "level": "read"},
        {"email": "carol1@test.com", "level": "manage"},
    ]
    if level:
        users.append({"email": "admin@test.com", "level": level})
    r = env["c"].put(f"/api/sharing/artifact/{env['id']}", json={"users": users}, headers=env["owner"])
    assert r.status_code == 200, r.text


def _suggested(env, **params) -> set[str]:
    url = f"/api/artifacts/{env['id']}/comments/mentionable"
    rows = env["c"].get(url, params={"q": "admin", **params}, headers=env["owner"]).json()["data"]
    return {p["user_id"] for p in rows}


def test_admin_without_access_of_their_own_is_not_suggested(env):
    assert _suggested(env) == set()


def test_admin_with_a_person_share_is_suggested(env):
    _share_with_admin(env, "read")
    assert _suggested(env) == {"admin1"}


def test_admin_typed_in_manually_is_still_accepted(env):
    r = _comment(env, env["owner"], mentions=["admin1"])
    assert r.status_code == 201, r.text


def test_private_thread_suggests_an_admin_only_with_editor_access(env):
    env["c"].patch(f"/api/artifacts/{env['id']}", json={"comments_visible": False}, headers=env["owner"])
    _share_with_admin(env, "read")
    assert _suggested(env) == set()
    _share_with_admin(env, "manage")
    assert _suggested(env) == {"admin1"}


def test_replies_carry_their_own_deep_link(env):
    thread = _comment(env, env["owner"]).json()
    reply = env["c"].post(
        f"/api/artifacts/{env['id']}/comments/{thread['id']}/replies", json={"body": "r"}, headers=env["owner"]
    )
    assert reply.status_code == 201
    assert reply.json()["url"].endswith(f"/review#rv-reply-{reply.json()['id']}")
    assert thread["url"].endswith(f"/review#rv-thread-{thread['id']}")


@pytest.fixture
def delivery(monkeypatch):
    sent: list[tuple] = []
    hints: list[tuple] = []
    state = {"email_ok": True}

    def fake_email(user, subject, text, html_body):
        sent.append((user["id"], subject, text, html_body))
        return state["email_ok"]

    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: True)
    monkeypatch.setattr("src.artifacts.share_notify.send_user_email", fake_email)
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: hints.append((user, payload)))
    return {"sent": sent, "hints": hints, "state": state}


def _pending_mention_id() -> str:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(sa.text("SELECT id FROM artifact_comment_mentions ORDER BY created_at LIMIT 1")).scalar()


def test_delivery_sends_email_and_hint_once(env, delivery):
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    _comment(env, env["owner"], body="@Bob Reader take a look at <this>", mentions=["bob1"])
    mention_id = _pending_mention_id()

    run_mention_delivery({"mention_id": mention_id})
    run_mention_delivery({"mention_id": mention_id})

    assert len(delivery["sent"]) == 1
    user_id, subject, text, html_body = delivery["sent"][0]
    assert user_id == "bob1"
    assert "mentioned you" in subject
    assert "/review#rv-thread-" in text
    assert "&lt;this&gt;" in html_body
    assert [h[0] for h in delivery["hints"]] == ["bob1"]
    assert _mentions_rows()[0][2] is not None


def test_a_reply_mention_links_to_the_reply(env, delivery):
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    thread = _comment(env, env["owner"]).json()["id"]
    reply = (
        env["c"]
        .post(
            f"/api/artifacts/{env['id']}/comments/{thread}/replies",
            json={"body": "look", "mentions": ["bob1"]},
            headers=env["owner"],
        )
        .json()
    )
    run_mention_delivery({"mention_id": _pending_mention_id()})
    assert f"#rv-reply-{reply['id']}" in delivery["sent"][0][2]


def test_a_failed_email_raises_so_the_job_retries_then_sends_once(env, delivery):
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    _comment(env, env["owner"], mentions=["bob1"])
    mention_id = _pending_mention_id()

    delivery["state"]["email_ok"] = False
    with pytest.raises(RuntimeError):
        run_mention_delivery({"mention_id": mention_id})
    assert _mentions_rows()[0][2] is None
    assert delivery["hints"] == []

    delivery["state"]["email_ok"] = True
    run_mention_delivery({"mention_id": mention_id})
    assert _mentions_rows()[0][2] is not None
    assert len(delivery["hints"]) == 1


def test_the_inbox_item_is_written_before_a_failing_email_and_quotes_nothing(env, delivery):
    from app.worker.kinds_artifact_mentions import run_mention_delivery
    from src.repositories import notifications_inbox_repo

    _comment(env, env["owner"], body="@Bob Reader the secret number is 42", mentions=["bob1"])
    mention_id = _pending_mention_id()

    delivery["state"]["email_ok"] = False
    with pytest.raises(RuntimeError):
        run_mention_delivery({"mention_id": mention_id})

    def mentions():
        return [r for r in notifications_inbox_repo().list_for_user("bob1") if r["kind"] == "artifact_mention"]

    [item] = mentions()
    assert item["body"] == "Mentioned you · Analyst"
    assert "42" not in item["title"] + item["body"]
    assert "/review#rv-thread-" in item["url"]
    assert item["target_type"] == "artifact" and item["target_id"] == env["id"]

    delivery["state"]["email_ok"] = True
    run_mention_delivery({"mention_id": mention_id})
    assert len(mentions()) == 1
    assert delivery["hints"][0][1]["event_key"] == f"mention:{mention_id}"


def test_delivery_rechecks_access_and_drops_a_revoked_mention(env, delivery):
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    _comment(env, env["owner"], mentions=["bob1"])
    mention_id = _pending_mention_id()
    env["c"].put(f"/api/sharing/artifact/{env['id']}", json={"users": []}, headers=env["owner"])

    run_mention_delivery({"mention_id": mention_id})

    assert delivery["sent"] == [] and delivery["hints"] == []
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        row = conn.execute(
            sa.text("SELECT delivered_at, last_error FROM artifact_comment_mentions WHERE id = :i"), {"i": mention_id}
        ).one()
    assert row[0] is not None and row[1] == "no_access"


def test_no_smtp_still_delivers_the_live_hint(env, delivery, monkeypatch):
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: False)
    _comment(env, env["owner"], mentions=["bob1"])
    run_mention_delivery({"mention_id": _pending_mention_id()})
    assert delivery["sent"] == []
    assert len(delivery["hints"]) == 1


def test_mentions_come_back_on_listed_threads_and_replies(env):
    thread = _comment(env, env["owner"], mentions=["bob1"]).json()
    env["c"].post(
        f"/api/artifacts/{env['id']}/comments/{thread['id']}/replies",
        json={"body": "r", "mentions": ["carol1"]},
        headers=env["owner"],
    )
    listed = env["c"].get(f"/api/artifacts/{env['id']}/comments/{thread['id']}", headers=env["owner"]).json()
    assert listed["mentions"] == [{"user_id": "bob1", "name": "Bob Reader"}]
    assert listed["replies"][0]["mentions"] == [{"user_id": "carol1", "name": "Carol Editor"}]


def test_a_failed_enqueue_is_recovered_by_the_next_mention_write(env, monkeypatch):
    import src.repositories as repositories
    from src.db_pg import get_engine

    real = repositories.jobs_repo

    def broken():
        raise RuntimeError("queue down")

    monkeypatch.setattr(repositories, "jobs_repo", broken)
    assert _comment(env, env["owner"], mentions=["bob1"]).status_code == 201
    monkeypatch.setattr(repositories, "jobs_repo", real)
    first = _pending_mention_id()
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifact_comment_mentions SET created_at = now() - interval '1 hour'"))
        assert conn.execute(sa.text("SELECT count(*) FROM jobs WHERE kind = 'artifact-mention-deliver'")).scalar() == 0

    assert _comment(env, env["owner"], mentions=["carol1"]).status_code == 201

    with get_engine().connect() as conn:
        keys = {
            r[0]
            for r in conn.execute(sa.text("SELECT idempotency_key FROM jobs WHERE kind = 'artifact-mention-deliver'"))
        }
    assert f"artifact-mention:{first}" in keys
    assert len(keys) == 2


def test_a_retry_never_resends_an_email_already_sent(env, delivery, monkeypatch):
    from app.worker.kinds_artifact_mentions import run_mention_delivery
    from src.repositories import artifact_comments_repo

    _comment(env, env["owner"], mentions=["bob1"])
    mention_id = _pending_mention_id()
    repo_cls = type(artifact_comments_repo())
    real = repo_cls.mark_mention_delivered

    def boom(*args, **kwargs):
        raise RuntimeError("db")

    monkeypatch.setattr(repo_cls, "mark_mention_delivered", boom)
    with pytest.raises(RuntimeError):
        run_mention_delivery({"mention_id": mention_id})
    monkeypatch.setattr(repo_cls, "mark_mention_delivered", real)

    run_mention_delivery({"mention_id": mention_id})

    assert len(delivery["sent"]) == 1
    assert _mentions_rows()[0][2] is not None


def test_search_finds_an_eligible_person_behind_many_ineligible_matches(env):
    from src.repositories import users_repo

    for i in range(60):
        users_repo().create(id=f"zed{i:02d}", email=f"zed{i:02d}@test.com", name=f"Zed {i:02d}")
    users_repo().create(id="zzz-reader", email="zzz-reader@test.com", name="Zed Reader")
    env["c"].put(
        f"/api/sharing/artifact/{env['id']}",
        json={"users": [{"email": "zzz-reader@test.com", "level": "read"}]},
        headers=env["owner"],
    )
    found = (
        env["c"]
        .get(f"/api/artifacts/{env['id']}/comments/mentionable", params={"q": "zed"}, headers=env["owner"])
        .json()["data"]
    )
    assert [p["user_id"] for p in found] == ["zzz-reader"]


def test_the_reader_host_payload_carries_names_only():
    from app.api.artifacts_reader import _thread_payload

    thread = {
        "id": "pct_1",
        "version_number": 1,
        "created_at": "",
        "mentions": [{"user_id": "bob1", "name": "Bob Reader"}],
        "replies": [{"id": "pcr_1", "mentions": [{"user_id": "carol1", "name": "Carol Editor"}]}],
    }
    out = _thread_payload([thread], {}, None)[0]
    assert out["mentions"] == [{"name": "Bob Reader"}]
    assert out["replies"][0]["mentions"] == [{"name": "Carol Editor"}]
    assert "bob1" not in str(out) and "carol1" not in str(out)


def test_admin_is_not_suggested_on_an_instance_wide_artifact_without_own_access(env):
    patched = env["c"].patch(
        f"/api/artifacts/{env['id']}",
        json={"visibility": "instance", "instance_audience": "everyone"},
        headers=env["owner"],
    )
    assert patched.status_code == 200, patched.text
    assert _suggested(env) == set()


@pytest.fixture
def reply_emails(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "artifact_comment_emails" else real(name)
    )
    return state


def _reply(env, who: dict, thread_id: str, **payload):
    return env["c"].post(
        f"/api/artifacts/{env['id']}/comments/{thread_id}/replies", json={"body": "reply", **payload}, headers=who
    )


def _run_reply_jobs() -> list[str]:
    from app.worker.kinds_artifact_replies import run_reply_delivery
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        rows = conn.execute(
            sa.text("DELETE FROM jobs WHERE kind = 'artifact-reply-deliver' RETURNING payload_json, created_at")
        ).all()
    payloads = [json.loads(r[0]) for r in sorted(rows, key=lambda r: r[1])]
    for payload in payloads:
        run_reply_delivery(payload)
    return [p["user_id"] for p in payloads]


def test_switch_off_a_reply_emails_nobody(env, delivery, reply_emails):
    reply_emails["on"] = False
    thread = _comment(env, _token("bob1")).json()["id"]
    assert _reply(env, env["owner"], thread).status_code == 201
    assert _run_reply_jobs() == []
    assert delivery["sent"] == []


def test_a_reply_emails_each_participant_once_never_the_author(env, delivery, reply_emails):
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    bob, carol = _token("bob1"), _token("carol1")
    thread = _comment(env, bob, body="bob starts").json()["id"]
    assert _reply(env, carol, thread, body="carol joins").status_code == 201
    assert _run_reply_jobs() == ["bob1"]
    reply = _reply(env, env["owner"], thread, body="owner answers <here>", mentions=["bob1"]).json()

    assert _run_reply_jobs() == ["carol1"]
    run_mention_delivery({"mention_id": _pending_mention_id()})

    recipients = [s[0] for s in delivery["sent"]]
    assert sorted(recipients) == ["bob1", "bob1", "carol1"]
    carol_mail = next(s for s in delivery["sent"] if s[0] == "carol1")
    assert "replied in" in carol_mail[1]
    assert f"#rv-reply-{reply['id']}" in carol_mail[2]
    assert "&lt;here&gt;" in carol_mail[3]
    assert sum("mentioned you" in s[1] for s in delivery["sent"] if s[0] == "bob1") == 1


def test_the_preference_is_read_when_the_email_is_sent(env, delivery, reply_emails):
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    bob = _token("bob1")
    thread = _comment(env, bob).json()["id"]
    assert env["c"].put(
        "/api/me/preferences/artifact-comment-emails", json={"artifact_comment_emails": "mentions"}, headers=bob
    ).json() == {"artifact_comment_emails": "mentions"}
    _reply(env, env["owner"], thread)
    _run_reply_jobs()
    assert delivery["sent"] == []

    env["c"].put("/api/me/preferences/artifact-comment-emails", json={"artifact_comment_emails": "none"}, headers=bob)
    _comment(env, env["owner"], mentions=["bob1"])
    run_mention_delivery({"mention_id": _pending_mention_id()})
    assert delivery["sent"] == []
    assert [h[0] for h in delivery["hints"]] == ["bob1"]


def test_a_participant_who_lost_access_gets_no_email(env, delivery, reply_emails):
    thread = _comment(env, _token("bob1")).json()["id"]
    _reply(env, env["owner"], thread)
    env["c"].put(f"/api/sharing/artifact/{env['id']}", json={"users": []}, headers=env["owner"])
    assert _run_reply_jobs() == ["bob1"]
    assert delivery["sent"] == []


def test_the_preference_route_is_closed_while_the_switch_is_off(env, reply_emails):
    reply_emails["on"] = False
    r = env["c"].get("/api/me/preferences/artifact-comment-emails", headers=env["owner"])
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "artifact_comment_emails_disabled"
    reply_emails["on"] = True
    assert env["c"].get("/api/me/preferences/artifact-comment-emails", headers=env["owner"]).json() == {
        "artifact_comment_emails": "all"
    }


def _queued_reply_payloads() -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        rows = conn.execute(
            sa.text("DELETE FROM jobs WHERE kind = 'artifact-reply-deliver' RETURNING payload_json, created_at")
        ).all()
    return [json.loads(r[0]) for r in sorted(rows, key=lambda r: r[1])]


def test_a_mention_or_reply_job_for_a_page_trashed_meanwhile_sends_nothing(env, delivery, reply_emails, monkeypatch):
    from app import switches
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "artifact_knowledge_spaces" else real(name)
    )
    page = (
        env["c"]
        .post(f"/api/artifacts/{env['id']}/pages", json={"title": "Notes", "markdown": "More"}, headers=env["owner"])
        .json()["id"]
    )
    thread = _comment(env, _token("bob1"), page_id=page).json()["id"]
    assert _reply(env, env["owner"], thread).status_code == 201
    assert _reply(env, env["owner"], thread, mentions=["bob1"]).status_code == 201
    mention_id = _pending_mention_id()
    queued = _queued_reply_payloads()
    assert env["c"].delete(f"/api/artifacts/{env['id']}/pages/{page}", headers=env["owner"]).status_code == 204

    from app.worker.kinds_artifact_replies import run_reply_delivery

    assert [p["user_id"] for p in queued] == ["bob1"]
    for payload in queued:
        run_reply_delivery(payload)
    run_mention_delivery({"mention_id": mention_id})
    assert delivery["sent"] == [] and delivery["hints"] == []
