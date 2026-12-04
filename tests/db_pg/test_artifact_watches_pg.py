"""Artifact watches — channels, the read gate, fan-out, digest delivery and
the agent-run relay, against real Postgres and the real service.

Runs on the ``state_backend`` fixture's Postgres leg only (both tables are
Postgres-only, A3); every repository is reached through its factory, the way
the app and the worker reach them. Outbound edges — the signed POST, the
Telegram/Slack senders, the in-app notification — are replaced at their seams.
"""

from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg

pytestmark = pytest.mark.pg_only

OWNER = "wt-owner"
READER = "wt-reader"
OTHER = "wt-other"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def env(state_backend, monkeypatch, pg_engine):
    _skip_unless_pg(state_backend)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, READER, OTHER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    # An agent run needs chat access, exactly as `POST /agents/{slug}/responses` does.
    resource_grants_repo().create(everyone["id"], "chat", "chat")
    import src.artifacts.watches as w

    monkeypatch.setattr(w, "validate_url", lambda url: None)
    monkeypatch.setattr(w, "agent_profiles_enabled", lambda: True)
    monkeypatch.setattr(w, "agent_runs_available", lambda: True)
    monkeypatch.setattr(w, "telegram_token", lambda: "")
    monkeypatch.setattr(w, "slack_token", lambda: "")
    from app.chat import agent_jobs

    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda *args, **kwargs: False)
    from src.artifacts.service import service

    return service()


def _artifact(svc, **over):
    kwargs = {
        "actor": {"id": OWNER},
        "title": "Travel policy",
        "content": {"markdown": "# Travel policy\n\nEconomy class for flights under 6 hours.\n"},
        "visibility": "instance",
        "instance_audience": "everyone",
        "reader_menu": True,
        "password": None,
        "design_system_ref": None,
    }
    kwargs.update(over)
    return svc.create(**kwargs)


def _new_version(svc, pub_id, text, base):
    return svc.submit_version(
        actor={"id": OWNER, "level": "owner"},
        artifact_id=pub_id,
        content={"markdown": text},
        base_version=base,
        note=None,
        title=None,
        design_system_ref=None,
    )


def _agent(pg_engine, owner=READER, slug="policy-bot"):
    from src.repositories import agents_repo

    agent_id = f"agt_{owner}_{slug}"
    agents_repo().create(id=agent_id, owner_user_id=owner, slug=slug, name=slug)
    return agent_id


def _jobs(pg_engine, kind):
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT payload_json, run_after, idempotency_key FROM jobs WHERE kind = :k ORDER BY created_at"),
            {"k": kind},
        ).all()
    return [
        {"payload": r[0] if isinstance(r[0], dict) else json.loads(r[0]), "run_after": r[1], "key": r[2]} for r in rows
    ]


# ---------------------------------------------------------------------------
# channels
# ---------------------------------------------------------------------------


def test_url_channel_shows_its_secret_once(env):
    import src.artifacts.watches as w

    made = w.create_channel(READER, name="my hook", target_kind="url", url="https://example.com/hook")
    assert made["secret"] and "signing_key" not in made
    listed = w.list_channels(READER)
    assert [c["name"] for c in listed["data"]] == ["my hook"]
    assert "secret" not in listed["data"][0] and "signing_key" not in listed["data"][0]
    assert listed["surfaces"] == {"agnes": True, "telegram": False, "slack": False}


def test_agent_channel_needs_agent_profiles(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from src.artifacts.errors import ArtifactError

    _agent(pg_engine)
    monkeypatch.setattr(w, "agent_profiles_enabled", lambda: False)
    with pytest.raises(ArtifactError) as info:
        w.create_channel(READER, name="bot", target_kind="agent", agent="policy-bot", instruction="Assess it.")
    assert info.value.code == "agent_profiles_disabled" and info.value.status == 409


def test_agent_channel_needs_an_agent_the_user_may_run(env, pg_engine):
    import src.artifacts.watches as w
    from src.artifacts.errors import InvalidContent, NotFound

    theirs = _agent(pg_engine, owner=OTHER, slug="theirs")
    with pytest.raises(NotFound):
        w.create_channel(READER, name="bot", target_kind="agent", agent=theirs, instruction="Assess it.")
    _agent(pg_engine)
    made = w.create_channel(READER, name="bot", target_kind="agent", agent="policy-bot", instruction="Assess it.")
    assert made["agent_slug"] == "policy-bot" and made["deliver_to"] == "agnes" and made["digest_minutes"] == 15
    with pytest.raises(InvalidContent):
        w.update_channel(READER, "bot", url="https://example.com/hook")


def test_telegram_is_offered_only_when_linked(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from src.artifacts.errors import ArtifactError

    _agent(pg_engine)
    with pytest.raises(ArtifactError) as info:
        w.create_channel(
            READER, name="tg", target_kind="agent", agent="policy-bot", instruction="x", deliver_to="telegram"
        )
    assert info.value.code == "surface_unavailable"
    monkeypatch.setattr(w, "telegram_token", lambda: "token")
    monkeypatch.setattr(w, "telegram_chat_id", lambda uid: 42)
    made = w.create_channel(
        READER, name="tg", target_kind="agent", agent="policy-bot", instruction="x", deliver_to="telegram"
    )
    assert made["deliver_to"] == "telegram"


def test_instruction_bounds_duplicate_names_and_the_channel_cap(env, monkeypatch):
    import src.artifacts.watches as w
    from src.artifacts.errors import ArtifactError, InvalidContent, QuotaExceeded

    w.create_channel(READER, name="a", target_kind="url", url="https://example.com/a")
    with pytest.raises(ArtifactError) as info:
        w.create_channel(READER, name="a", target_kind="url", url="https://example.com/b")
    assert info.value.code == "channel_exists"
    monkeypatch.setattr(w, "agent_profiles_enabled", lambda: True)
    with pytest.raises(InvalidContent):
        w._check_instruction("x" * 4001)
    monkeypatch.setattr(w, "max_channels_per_user", lambda: 2)
    w.create_channel(READER, name="b", target_kind="url", url="https://example.com/b")
    with pytest.raises(QuotaExceeded):
        w.create_channel(READER, name="c", target_kind="url", url="https://example.com/c")


def test_channels_are_private_and_updates_are_scoped(env):
    import src.artifacts.watches as w
    from src.artifacts.errors import InvalidContent, NotFound

    mine = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    assert w.list_channels(OTHER)["data"] == []
    with pytest.raises(NotFound):
        w.update_channel(OTHER, mine["id"], active=False)
    with pytest.raises(InvalidContent):
        w.update_channel(READER, "hook", instruction="agents only")
    assert w.update_channel(READER, "hook", digest_minutes=0)["digest_minutes"] == 0
    with pytest.raises(NotFound):
        w.delete_channel(OTHER, "hook")
    assert w.delete_channel(READER, "hook")["id"] == mine["id"]


def test_testing_a_url_channel_posts_one_signed_test(env, monkeypatch):
    import src.artifacts.watches as w

    sent = []
    monkeypatch.setattr(
        w, "post_signed", lambda url, key, body, extra_headers=None: sent.append((url, key, body)) or 204
    )
    made = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    result = w.test_channel(READER, "hook")
    assert result["ok"] is True and result["status_code"] == 204
    assert sent[0][2]["test"] is True and sent[0][2]["changes"] == []
    assert sent[0][1] == made["secret"]  # signed with the very key the user was shown


# ---------------------------------------------------------------------------
# watches on an artifact
# ---------------------------------------------------------------------------


def test_a_reader_watches_and_the_owner_never_sees_it(env):
    import src.artifacts.watches as w

    pub = _artifact(env)
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    watch = env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")

    assert watch["events"] == ["version"] and watch["channel_name"] == "hook"
    assert [x["id"] for x in env.list_watches(actor={"id": READER}, artifact_id=pub["id"])] == [watch["id"]]
    assert env.list_watches(actor={"id": OWNER}, artifact_id=pub["id"]) == []
    assert [x["id"] for x in env.list_all_watches(pub["id"])] == [watch["id"]]


def test_a_user_who_cannot_read_may_not_watch(env):
    import src.artifacts.watches as w
    from src.artifacts.errors import NotFound

    pub = _artifact(env, instance_audience="shared")
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    with pytest.raises(NotFound):
        env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")


def test_the_channel_must_be_the_callers_own_and_used_once_per_artifact(env):
    import src.artifacts.watches as w
    from src.artifacts.errors import ArtifactError, NotFound

    pub = _artifact(env)
    theirs = w.create_channel(OTHER, name="theirs", target_kind="url", url="https://example.com/x")
    with pytest.raises(NotFound):
        env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel=theirs["id"])
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    with pytest.raises(ArtifactError) as info:
        env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook", events=["comment"])
    assert info.value.code == "watch_exists"


def test_only_the_watcher_removes_their_watch(env):
    import src.artifacts.watches as w
    from src.artifacts.errors import NotFound

    pub = _artifact(env)
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    watch = env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    with pytest.raises(NotFound):
        env.delete_watch(actor={"id": OWNER}, artifact_id=pub["id"], watch_id=watch["id"])
    env.delete_watch(actor={"id": READER}, artifact_id=pub["id"], watch_id=watch["id"])
    assert env.list_watches(actor={"id": READER}, artifact_id=pub["id"]) == []


# ---------------------------------------------------------------------------
# fan-out and the digest window
# ---------------------------------------------------------------------------


def test_a_new_version_queues_one_digest_for_the_window(env, pg_engine):
    import src.artifacts.watches as w
    from src.repositories import artifact_watches_repo

    a, b = _artifact(env), _artifact(env, title="Expenses")
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook", digest_minutes=15)
    for pub in (a, b):
        env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, a["id"], "# Travel policy\n\nBusiness class above 6 hours.\n", 1)
    _new_version(env, b["id"], "# Expenses\n\nNew limits.\n", 1)

    jobs = _jobs(pg_engine, "artifact-watch-deliver")
    assert len(jobs) == 1 and jobs[0]["payload"] == {"channel_id": ch["id"]} and jobs[0]["run_after"] is not None
    assert artifact_watches_repo().get_channel(ch["id"])["pending_count"] == 2


def test_digest_zero_delivers_each_change_now(env, pg_engine):
    import src.artifacts.watches as w

    pub = _artifact(env)
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook", digest_minutes=0)
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, pub["id"], "# Travel policy\n\nv2\n", 1)
    _new_version(env, pub["id"], "# Travel policy\n\nv3\n", 2)
    jobs = _jobs(pg_engine, "artifact-watch-deliver")
    assert len(jobs) == 2 and all(j["run_after"] is None for j in jobs) and jobs[0]["key"] != jobs[1]["key"]


def test_an_unsubscribed_kind_or_a_disabled_channel_queues_nothing(env, pg_engine):
    import src.artifacts.watches as w
    from src.repositories import artifact_watches_repo

    pub = _artifact(env)
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook", events=["comment"])
    _new_version(env, pub["id"], "# Travel policy\n\nv2\n", 1)
    assert _jobs(pg_engine, "artifact-watch-deliver") == []
    ch = w.create_channel(READER, name="off", target_kind="url", url="https://example.com/off")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="off")
    artifact_watches_repo().disable_channel(ch["id"])
    _new_version(env, pub["id"], "# Travel policy\n\nv3\n", 2)
    assert _jobs(pg_engine, "artifact-watch-deliver") == []


# ---------------------------------------------------------------------------
# delivery
# ---------------------------------------------------------------------------


def _capture_posts(monkeypatch, status=200):
    import app.chat.webhook_delivery as wd

    posts = []
    monkeypatch.setattr(wd, "validate_and_resolve", lambda url: "203.0.113.7")
    monkeypatch.setattr(
        wd, "_post_status_to_pinned_ip", lambda url, key, ip, body, extra_headers=None: posts.append(body) or status
    )
    return posts


def test_url_digest_posts_every_changed_artifact_once(env, monkeypatch):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    posts = _capture_posts(monkeypatch)
    a, b = _artifact(env), _artifact(env, title="Expenses")
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    for pub in (a, b):
        env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, a["id"], "# Travel policy\n\nv2\n", 1)
    _new_version(env, a["id"], "# Travel policy\n\nv3\n", 2)
    _new_version(env, b["id"], "# Expenses\n\nv2\n", 1)

    deliver_digest({"channel_id": ch["id"]})

    assert len(posts) == 1
    body = posts[0]
    assert body["event"] == "artifacts.changed"
    assert [(c["artifact_id"], c["head_version"]) for c in body["changes"]] == [(a["id"], 3), (b["id"], 2)]
    assert "diff" not in json.dumps(body["changes"])  # metadata only, never content
    row = artifact_watches_repo().get_channel(ch["id"])
    assert row["last_status"] == "delivered" and row["pending_count"] == 0


def test_a_url_digest_verifies_with_the_plain_recipe_and_the_shown_secret(env, monkeypatch):
    import hashlib
    import hmac

    import app.chat.webhook_delivery as wd
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest

    sent = []

    def _capture(url, key, ip, body, extra_headers=None):
        raw = json.dumps(body).encode()
        sent.append((raw, wd.sign(key, raw)))
        return 200

    monkeypatch.setattr(wd, "validate_and_resolve", lambda url: "203.0.113.7")
    monkeypatch.setattr(wd, "_post_status_to_pinned_ip", _capture)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)

    deliver_digest({"channel_id": ch["id"]})

    raw, header = sent[0]
    expected = "sha256=" + hmac.new(ch["secret"].encode(), raw, hashlib.sha256).hexdigest()
    assert hmac.compare_digest(header, expected)


def test_a_url_digest_carries_the_auth_header_and_is_held_back_when_it_cannot_be_opened(env, monkeypatch, caplog):
    from cryptography.fernet import Fernet

    import app.chat.webhook_delivery as wd
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    credential = "Bearer synthetic-test-credential-4722"
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    seen = []
    monkeypatch.setattr(wd, "validate_and_resolve", lambda url: "203.0.113.7")
    monkeypatch.setattr(
        wd,
        "_post_status_to_pinned_ip",
        lambda url, key, ip, body, extra_headers=None: seen.append(extra_headers) or 200,
    )
    pub = _artifact(env)
    ch = w.create_channel(
        READER,
        name="hook",
        target_kind="url",
        url="https://example.com/hook",
        auth_header={"name": "Authorization", "value": credential},
    )
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)

    deliver_digest({"channel_id": ch["id"]})
    assert seen == [{"Authorization": credential}]

    _new_version(env, pub["id"], "# x\n\nv3\n", 2)
    repo = artifact_watches_repo()
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_watch_channels SET url = 'https://example.com/moved' WHERE id = :id"),
            {"id": ch["id"]},
        )
    with pytest.raises(RuntimeError) as exc:
        deliver_digest({"channel_id": ch["id"]})

    row = repo.get_channel(ch["id"])
    assert len(seen) == 1 and row["pending_count"] == 1
    assert row["last_error"] == "auth header could not be decrypted"
    assert credential not in str(exc.value) and credential not in caplog.text


def test_revoked_access_and_trash_are_skipped_and_recorded(env, monkeypatch):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    posts = _capture_posts(monkeypatch)
    kept, revoked, trashed = _artifact(env), _artifact(env, title="Revoked"), _artifact(env, title="Bin")
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    watch_ids = {
        p["id"]: env.create_watch(actor={"id": READER}, artifact_id=p["id"], channel="hook")["id"]
        for p in (kept, revoked, trashed)
    }
    for p in (kept, revoked, trashed):
        _new_version(env, p["id"], "# changed\n\nv2\n", 1)
    env.update_settings(actor={"id": OWNER, "level": "owner"}, artifact_id=revoked["id"], instance_audience="shared")
    env.trash(actor={"id": OWNER, "level": "owner"}, artifact_id=trashed["id"])

    deliver_digest({"channel_id": ch["id"]})

    assert [c["artifact_id"] for c in posts[0]["changes"]] == [kept["id"]]
    repo = artifact_watches_repo()
    assert repo.get_watch(watch_ids[revoked["id"]])["last_error"] == "you can no longer read this artifact"
    assert repo.get_watch(watch_ids[trashed["id"]])["last_error"] == "the artifact is in the trash"
    assert repo.get_watch(watch_ids[kept["id"]])["last_status"] == "delivered"


def test_nothing_readable_left_is_a_skip_not_a_failure(env, monkeypatch):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    posts = _capture_posts(monkeypatch)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)
    env.update_settings(actor={"id": OWNER, "level": "owner"}, artifact_id=pub["id"], instance_audience="shared")

    deliver_digest({"channel_id": ch["id"]})

    assert posts == []
    row = artifact_watches_repo().get_channel(ch["id"])
    assert row["last_status"] == "skipped" and row["failure_count"] == 0


def test_a_failing_url_retries_with_its_changes_and_disables_after_five(env, monkeypatch):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    _capture_posts(monkeypatch, status=500)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)
    repo = artifact_watches_repo()
    for attempt in range(1, 6):
        with pytest.raises(RuntimeError):
            deliver_digest({"channel_id": ch["id"]})
        row = repo.get_channel(ch["id"])
        assert row["failure_count"] == attempt and row["pending_count"] == 1
    assert "HTTP 500" in row["last_error"]
    assert repo.get_channel(ch["id"])["active"] is False


def test_a_digest_survives_a_failure_after_it_was_taken(env, monkeypatch):
    """The review's reproduction: a transient error AFTER the window was
    taken (here, the user lookup) used to lose the digest for good -- the
    retry found nothing pending. The batch stays in flight until it is
    delivered, so the job's retry sends it."""
    import src.artifacts.watches as w
    import src.repositories as repos_mod
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    posts = _capture_posts(monkeypatch)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)

    real_users_repo = repos_mod.users_repo

    class _Down:
        def get_by_id(self, _uid):
            raise RuntimeError("transient database failure")

    monkeypatch.setattr(repos_mod, "users_repo", lambda: _Down())
    with pytest.raises(RuntimeError, match="transient"):
        deliver_digest({"channel_id": ch["id"]})
    assert artifact_watches_repo().get_channel(ch["id"])["pending_count"] == 1

    monkeypatch.setattr(repos_mod, "users_repo", real_users_repo)
    deliver_digest({"channel_id": ch["id"]})

    assert [c["artifact_id"] for c in posts[0]["changes"]] == [pub["id"]]
    assert artifact_watches_repo().get_channel(ch["id"])["pending_count"] == 0
    deliver_digest({"channel_id": ch["id"]})
    assert len(posts) == 1  # acknowledged: delivered exactly once


def test_a_retried_digest_resends_the_same_event_id(env, monkeypatch):
    """The receiver can deduplicate: a retry is the SAME batch under the same
    ``event_id``, and a change that arrived meanwhile waits for the next one."""
    import app.chat.webhook_delivery as wd
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest

    answers = iter([500, 200, 200])
    posts: list[dict] = []
    monkeypatch.setattr(wd, "validate_and_resolve", lambda url: "203.0.113.7")
    monkeypatch.setattr(
        wd,
        "_post_status_to_pinned_ip",
        lambda url, key, ip, body, extra_headers=None: posts.append(body) or next(answers),
    )
    a, b = _artifact(env), _artifact(env, title="Expenses")
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    for pub in (a, b):
        env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, a["id"], "# a\n\nv2\n", 1)
    with pytest.raises(RuntimeError):
        deliver_digest({"channel_id": ch["id"]})
    _new_version(env, b["id"], "# b\n\nv2\n", 1)

    deliver_digest({"channel_id": ch["id"]})

    assert posts[0]["event_id"] == posts[1]["event_id"]
    assert [c["artifact_id"] for c in posts[1]["changes"]] == [a["id"]]
    # The change that arrived during the failed attempt went out after the
    # retried batch, as its own event.
    assert [c["artifact_id"] for c in posts[2]["changes"]] == [b["id"]]
    assert posts[2]["event_id"] != posts[1]["event_id"]


def test_a_concurrent_delivery_never_resends_a_batch_in_flight(env, monkeypatch):
    """Two digest jobs of one channel at once: the second must not pick up
    the first one's in-flight batch as abandoned and send it again. It waits
    for the channel's delivery lock and gives up (its job retries) instead."""
    import app.chat.webhook_delivery as wd
    import src.artifacts.watches as w
    import src.repositories.artifact_watches_pg as mod
    from app.artifacts.watch_delivery import deliver_digest

    monkeypatch.setattr(mod, "DELIVERY_LOCK_TIMEOUT_MS", 200)
    posts: list[dict] = []
    nested: list[BaseException] = []

    def _post(url, key, ip, body, extra_headers=None):
        posts.append(body)
        if len(posts) == 1:
            try:
                deliver_digest({"channel_id": body["channel_id"]})
            except Exception as exc:  # noqa: BLE001 - the assertion is on its type below
                nested.append(exc)
        return 200

    monkeypatch.setattr(wd, "validate_and_resolve", lambda url: "203.0.113.7")
    monkeypatch.setattr(wd, "_post_status_to_pinned_ip", _post)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)

    deliver_digest({"channel_id": ch["id"]})

    assert len(posts) == 1
    assert len(nested) == 1 and "lock" in str(nested[0]).lower()


def test_an_unsubscribed_watch_is_not_delivered(env, monkeypatch, pg_engine):
    """Unsubscribing after a change was queued but before its digest ran:
    the queued change must not notify (or run an agent) for a watch the
    user already removed."""
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    posts = _capture_posts(monkeypatch)
    kept, dropped = _artifact(env), _artifact(env, title="Dropped")
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=kept["id"], channel="hook")
    gone = env.create_watch(actor={"id": READER}, artifact_id=dropped["id"], channel="hook")
    _new_version(env, kept["id"], "# k\n\nv2\n", 1)
    _new_version(env, dropped["id"], "# d\n\nv2\n", 1)
    env.delete_watch(actor={"id": READER}, artifact_id=dropped["id"], watch_id=gone["id"])

    deliver_digest({"channel_id": ch["id"]})

    assert [c["artifact_id"] for c in posts[0]["changes"]] == [kept["id"]]

    # Only the unsubscribed change queued: nothing is sent at all.
    solo = w.create_channel(READER, name="solo", target_kind="url", url="https://example.com/solo")
    watch = env.create_watch(actor={"id": READER}, artifact_id=dropped["id"], channel="solo")
    _new_version(env, dropped["id"], "# d\n\nv3\n", 2)
    env.delete_watch(actor={"id": READER}, artifact_id=dropped["id"], watch_id=watch["id"])
    deliver_digest({"channel_id": solo["id"]})
    assert len(posts) == 1
    assert artifact_watches_repo().get_channel(solo["id"])["pending_count"] == 0


def test_agent_digest_runs_once_as_the_watching_user(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    agent_id = _agent(pg_engine)
    a, b = _artifact(env), _artifact(env, title="Expenses")
    ch = w.create_channel(
        READER,
        name="policy",
        target_kind="agent",
        agent="policy-bot",
        instruction="When an artifact changes, assess the change and tell me whether it affects my team.",
    )
    for pub in (a, b):
        env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="policy")
    _new_version(env, a["id"], "# Travel policy\n\nBusiness class above 6 hours.\n", 1)
    _new_version(env, b["id"], "# Expenses\n\nNew limits.\n", 1)

    deliver_digest({"channel_id": ch["id"]})

    runs = _jobs(pg_engine, "agent_response")
    assert len(runs) == 1
    payload = runs[0]["payload"]
    # The subscriber's identity — never the artifact owner's.
    assert payload["owner_user_id"] == READER and payload["owner_email"] == f"{READER}@example.com"
    assert payload["agent_id"] == agent_id
    assert payload["origin"] == "artifact_watch"
    assert payload["metadata"]["trigger"] == "artifact_watch" and payload["metadata"]["channel_id"] == ch["id"]
    prompt = payload["prompt"]
    assert prompt.startswith("When an artifact changes, assess the change")
    assert a["id"] in prompt and b["id"] in prompt and "Business class above 6 hours" in prompt
    assert len(prompt.encode("utf-8")) <= w.MAX_PROMPT_BYTES
    with pg_engine.connect() as conn:
        run = conn.execute(sa.text("SELECT owner_user_id, triggered_by_user_id, trigger_kind FROM agent_runs")).one()
    assert run.triggered_by_user_id == READER and run.trigger_kind == "webhook"
    assert artifact_watches_repo().get_channel(ch["id"])["last_status"] == "dispatched"


def test_a_retried_agent_batch_never_runs_twice(env, monkeypatch, pg_engine):
    """The run was enqueued, the acknowledgement failed, and the run FINISHED
    before the retry: the job table's queued/running-only dedupe no longer
    sees it, so the retry must find the batch's run itself."""
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo
    from src.repositories.artifact_watches_pg import ArtifactWatchesPgRepository

    _agent(pg_engine)
    pub = _artifact(env)
    ch = w.create_channel(
        READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Tell me what changed."
    )
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="policy")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)

    real_ack = ArtifactWatchesPgRepository.ack_batch
    failures = iter([True])

    def _flaky_ack(self, channel_id, batch_id):
        if next(failures, False):
            raise RuntimeError("transient database failure")
        return real_ack(self, channel_id, batch_id)

    monkeypatch.setattr(ArtifactWatchesPgRepository, "ack_batch", _flaky_ack)
    with pytest.raises(RuntimeError, match="transient"):
        deliver_digest({"channel_id": ch["id"]})
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'done' WHERE kind = 'agent_response'"))

    deliver_digest({"channel_id": ch["id"]})

    assert len(_jobs(pg_engine, "agent_response")) == 1
    assert artifact_watches_repo().get_channel(ch["id"])["pending_count"] == 0


def test_a_durable_watch_run_creates_its_job_binding_and_run_and_retries_reuse_it(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from app.chat import agent_jobs
    from src.repositories import agent_runs_repo
    from src.repositories.artifact_watches_pg import ArtifactWatchesPgRepository

    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)
    _agent(pg_engine)
    pub = _artifact(env)
    ch = w.create_channel(
        READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Tell me what changed."
    )
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="policy")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)
    real_ack = ArtifactWatchesPgRepository.ack_batch
    failures = iter([True])

    def _flaky_ack(self, channel_id, batch_id):
        if next(failures, False):
            raise RuntimeError("transient database failure")
        return real_ack(self, channel_id, batch_id)

    monkeypatch.setattr(ArtifactWatchesPgRepository, "ack_batch", _flaky_ack)
    with pytest.raises(RuntimeError, match="transient"):
        deliver_digest({"channel_id": ch["id"]})
    deliver_digest({"channel_id": ch["id"]})

    assert _jobs(pg_engine, "agent_response") == []
    durable = _jobs(pg_engine, "agent_run")
    assert len(durable) == 1
    from src.repositories import jobs_repo

    job_id = jobs_repo().list_by_idempotency_prefix(durable[0]["key"])[0]["id"]
    run = agent_runs_repo().get_by_job_id(job_id)
    assert (run["trigger_ref"], run["triggered_by_user_id"]) == (ch["id"], READER)
    assert agent_jobs.protocol().get_binding(job_id)["run_id"] == run["id"]


def test_agent_digest_with_agent_profiles_off_is_skipped(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    _agent(pg_engine)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Assess.")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="policy")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)
    monkeypatch.setattr(w, "agent_profiles_enabled", lambda: False)

    deliver_digest({"channel_id": ch["id"]})

    assert _jobs(pg_engine, "agent_response") == []
    row = artifact_watches_repo().get_channel(ch["id"])
    assert row["last_status"] == "skipped" and row["failure_count"] == 0


def test_agent_digest_with_chat_off_is_skipped_with_a_reason(env, monkeypatch, pg_engine):
    """No LLM / chat off: nothing would ever claim the run, so none is
    queued and the channel says why instead of reading "dispatched"."""
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    _agent(pg_engine)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Assess.")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="policy")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)
    monkeypatch.setattr(w, "agent_runs_available", lambda: False)

    deliver_digest({"channel_id": ch["id"]})

    assert _jobs(pg_engine, "agent_response") == []
    row = artifact_watches_repo().get_channel(ch["id"])
    assert row["last_status"] == "skipped" and row["failure_count"] == 0
    assert row["last_error"] == w.AGENT_RUNS_UNAVAILABLE
    listed = w.list_channels(READER)
    assert listed["agent_runs_available"] is False
    # The test button says the same thing.
    assert w.test_channel(READER, ch["id"])["error"] == w.AGENT_RUNS_UNAVAILABLE


def test_an_agent_channel_lists_its_last_run(env, monkeypatch, pg_engine):
    """ "dispatched" only says a run was queued; the channel list carries the
    run itself so the page can say how it went and link the answer."""
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import agent_runs_repo

    _agent(pg_engine)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Assess.")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="policy")
    before = {c["id"]: c for c in w.list_channels(READER)["data"]}
    assert before[ch["id"]]["last_run"] is None
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)

    deliver_digest({"channel_id": ch["id"]})

    listed = w.list_channels(READER)
    assert listed["agent_runs_available"] is True
    run = {c["id"]: c for c in listed["data"]}[ch["id"]]["last_run"]
    assert run["status"] == "queued" and run["id"].startswith("run_")
    agent_runs_repo().close_run(run["id"], status="failed", error_message="the model refused")
    run = {c["id"]: c for c in w.list_channels(READER)["data"]}[ch["id"]]["last_run"]
    assert run["status"] == "failed" and run["error_message"] == "the model refused"


def test_an_agent_no_longer_runnable_counts_as_a_failure(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    _agent(pg_engine)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Assess.")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="policy")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)
    monkeypatch.setattr(w, "runnable_agent", lambda uid, ref: None)

    deliver_digest({"channel_id": ch["id"]})

    row = artifact_watches_repo().get_channel(ch["id"])
    assert row["last_status"] == "failed" and row["failure_count"] == 1
    assert "no longer available" in row["last_error"]


# ---------------------------------------------------------------------------
# relaying the answer
# ---------------------------------------------------------------------------


def _finished_run(pg_engine, channel_id, answer="The policy now allows business class above 6 hours.", test=False):
    from src.artifacts.service import service
    from src.repositories import jobs_repo

    source = _artifact(service())["id"]
    metadata = {"trigger": "artifact_watch", "channel_id": channel_id, "artifact_ids": [source]}
    if test:
        metadata["test"] = True
    job = jobs_repo().enqueue("agent_response", {"owner_user_id": READER, "metadata": metadata})
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET payload_json = CAST(:p AS JSONB) WHERE id = :id"),
            {
                "id": job["id"],
                "p": json.dumps(
                    {
                        "owner_user_id": READER,
                        "metadata": metadata,
                        "result": {"answer": answer, "session_id": "chat_1"},
                    }
                ),
            },
        )
    return jobs_repo().get(job["id"])


def test_the_relay_is_queued_only_for_watch_runs(env, pg_engine):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import enqueue_relay

    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    enqueue_relay({"id": "job_x", "payload_json": {"metadata": {"trigger": "agent_schedule"}}}, "completed")
    assert _jobs(pg_engine, "artifact-watch-relay") == []
    job = _finished_run(pg_engine, ch["id"])
    enqueue_relay(job, "completed")
    enqueue_relay(job, "completed")  # the completion seam firing twice relays once
    relays = _jobs(pg_engine, "artifact-watch-relay")
    assert len(relays) == 1 and relays[0]["payload"] == {
        "channel_id": ch["id"],
        "job_id": job["id"],
        "status": "completed",
    }


def test_relay_to_agnes_notifies_in_app(env, monkeypatch, pg_engine):
    import app.artifacts.watch_delivery as d
    import src.artifacts.watches as w

    _agent(pg_engine)
    ch = w.create_channel(READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Assess.")
    sent = []
    monkeypatch.setattr(d, "notify_in_app", lambda uid, payload: sent.append((uid, payload)) or True)
    job = _finished_run(pg_engine, ch["id"])

    d.relay_agent_result({"channel_id": ch["id"], "job_id": job["id"], "status": "completed"})

    assert sent[0][0] == READER and sent[0][1]["kind"] == "artifact_watch"
    assert "business class" in sent[0][1]["summary"] and "type" not in sent[0][1]


def test_relay_to_agnes_keeps_an_inbox_item_without_the_answer(env, pg_engine):
    import app.artifacts.watch_delivery as d
    import src.artifacts.watches as w
    from src.repositories import notifications_inbox_repo

    _agent(pg_engine)
    ch = w.create_channel(READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Assess.")
    job = _finished_run(pg_engine, ch["id"])

    d.relay_agent_result({"channel_id": ch["id"], "job_id": job["id"], "status": "completed"})
    d.relay_agent_result({"channel_id": ch["id"], "job_id": job["id"], "status": "completed"})

    [item] = notifications_inbox_repo().list_for_user(READER)
    assert item["kind"] == "artifact_watch"
    assert item["title"] == "policy"
    assert item["body"] == "Watch agent answered"
    assert "business" not in (item["title"] + item["body"]).lower()
    assert item["url"] == "/chat?session=chat_1"
    assert item["target_type"] == "artifact_watch_channel" and item["target_id"] == ch["id"]


def test_relay_to_telegram_and_a_failed_send_is_recorded(env, monkeypatch, pg_engine):
    import app.artifacts.watch_delivery as d
    import src.artifacts.watches as w
    from src.repositories import artifact_watches_repo

    monkeypatch.setattr(w, "telegram_token", lambda: "token")
    monkeypatch.setattr(w, "telegram_chat_id", lambda uid: 42)
    _agent(pg_engine)
    ch = w.create_channel(
        READER, name="tg", target_kind="agent", agent="policy-bot", instruction="Assess.", deliver_to="telegram"
    )
    messages = []
    monkeypatch.setattr(d, "send_telegram", lambda uid, text: messages.append((uid, text)) or True)
    job = _finished_run(pg_engine, ch["id"])
    d.relay_agent_result({"channel_id": ch["id"], "job_id": job["id"], "status": "completed"})
    assert (
        messages[0][0] == READER
        and "business class" in messages[0][1]
        and messages[0][1].startswith("Artifact watch — tg")
    )

    monkeypatch.setattr(d, "send_telegram", lambda uid, text: False)
    d.relay_agent_result({"channel_id": ch["id"], "job_id": job["id"], "status": "completed"})
    row = artifact_watches_repo().get_channel(ch["id"])
    assert row["failure_count"] == 1 and "Telegram" in row["last_error"]


def test_testing_an_agent_channel_dispatches_one_run(env, pg_engine):
    import src.artifacts.watches as w

    _agent(pg_engine)
    w.create_channel(READER, name="policy", target_kind="agent", agent="policy-bot", instruction="Assess.")
    result = w.test_channel(READER, "policy")
    assert result["ok"] is True and result["job_id"]
    run = _jobs(pg_engine, "agent_response")[0]["payload"]
    assert run["owner_user_id"] == READER and run["metadata"]["test"] is True and "TEST delivery" in run["prompt"]


# ---------------------------------------------------------------------------
# what a reader may be told about — only what a reader can see
# ---------------------------------------------------------------------------


def test_a_watch_takes_new_versions_and_comments_only(env, monkeypatch):
    import src.artifacts.watches as w
    from src.artifacts.errors import InvalidContent

    _manager_events(monkeypatch)
    pub = _artifact(env)
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    for refused in ("feedback", "proposal", "read", "expiry"):
        with pytest.raises(InvalidContent):
            env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook", events=["version", refused])
    made = env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook", events=["version", "comment"])
    assert made["events"] == ["version", "comment"]


def test_the_owner_may_route_every_watch_event_to_their_agent(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from src.artifacts.errors import InvalidContent

    pub = _artifact(env)
    _agent(pg_engine, owner=OWNER)
    w.create_channel(OWNER, name="bot", target_kind="agent", agent="policy-bot", instruction="Tell me.")
    with pytest.raises(InvalidContent):
        env.create_watch(actor={"id": OWNER}, artifact_id=pub["id"], channel="bot", events=["read"])
    _manager_events(monkeypatch)
    made = env.create_watch(actor={"id": OWNER}, artifact_id=pub["id"], channel="bot", events=list(w.WATCH_EVENTS))
    assert made["events"] == list(w.WATCH_EVENTS)


def _manager_events(monkeypatch, on=True):
    import src.artifacts.watches as w

    monkeypatch.setattr(w, "manager_events_enabled", lambda: on)


def _set_level(env, pub_id, level):
    from src.repositories import artifacts_repo

    with env.repo.engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, pub_id, {READER: level}, actor_id=OWNER)


def _shared_artifact(env):
    pub = _artifact(env, instance_audience="shared")
    _set_level(env, pub["id"], "manage")
    return pub


def test_an_editor_gets_reads_until_the_role_is_lowered(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import MANAGER_EVENTS_OFF, MANAGER_ONLY, deliver_digest
    from src.repositories import artifact_watches_repo

    _manager_events(monkeypatch)
    posts = _capture_posts(monkeypatch)
    pub = _shared_artifact(env)
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook", digest_minutes=0)
    watch = env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook", events=["version", "read"])

    env.notify_changed(pub["id"], "read")
    deliver_digest({"channel_id": ch["id"]})
    assert [c["kinds"] for p in posts for c in p["changes"]] == [["read"]]

    env.notify_changed(pub["id"], "read")
    _manager_events(monkeypatch, on=False)
    deliver_digest({"channel_id": ch["id"]})
    assert len(posts) == 1
    assert artifact_watches_repo().get_watch(watch["id"])["last_error"] == MANAGER_EVENTS_OFF

    _manager_events(monkeypatch)
    env.notify_changed(pub["id"], "read")
    _set_level(env, pub["id"], "read")
    deliver_digest({"channel_id": ch["id"]})
    assert len(posts) == 1
    assert artifact_watches_repo().get_watch(watch["id"])["last_error"] == MANAGER_ONLY
    queued = len(_jobs(pg_engine, "artifact-watch-deliver"))
    env.notify_changed(pub["id"], "read")
    assert len(_jobs(pg_engine, "artifact-watch-deliver")) == queued

    _new_version(env, pub["id"], "# Travel policy\n\nv2\n", 1)
    deliver_digest({"channel_id": ch["id"]})
    assert [c["kinds"] for c in posts[-1]["changes"]] == [["version"]]


def test_with_the_switch_off_no_read_reaches_a_watch(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w

    _manager_events(monkeypatch)
    pub = _artifact(env)
    w.create_channel(OWNER, name="hook", target_kind="url", url="https://example.com/hook", digest_minutes=0)
    env.create_watch(actor={"id": OWNER}, artifact_id=pub["id"], channel="hook", events=["read"])
    _manager_events(monkeypatch, on=False)
    env.notify_changed(pub["id"], "read")
    assert _jobs(pg_engine, "artifact-watch-deliver") == []


def _expiring(env, pub_id):
    from datetime import UTC, datetime, timedelta

    deadline = datetime.now(UTC) + timedelta(days=3)
    with env.repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET status = 'final', expires_at = :d, expiry_reminder_days = 14 WHERE id = :id"),
            {"d": deadline, "id": pub_id},
        )
    return deadline


def _remind(env):
    from app.worker.kinds_artifact_expiry import deliver_pending, scan

    scan(env.repo, env)
    return deliver_pending(env.repo, env)


def test_expiry_reaches_an_editors_url_channel_with_the_webhook_body(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w
    from app.worker.kinds import _run_artifact_webhook_deliver

    _manager_events(monkeypatch)
    monkeypatch.setattr("app.artifacts.headers.main_origin", lambda: "https://agnes.example.com")
    posts = _capture_posts(monkeypatch)
    pub = _shared_artifact(env)
    other = _artifact(env, title="Expenses")
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook", events=["expiry"])
    _agent(pg_engine, owner=OWNER)
    bot = w.create_channel(
        OWNER, name="bot", target_kind="agent", agent="policy-bot", instruction="x", digest_minutes=0
    )
    env.create_watch(actor={"id": OWNER}, artifact_id=pub["id"], channel="bot", events=["expiry"])
    env.create_watch(actor={"id": READER}, artifact_id=other["id"], channel="hook", events=["version"])
    deadline = _expiring(env, pub["id"])
    _expiring(env, other["id"])

    _remind(env)

    (job,) = [j["payload"] for j in _jobs(pg_engine, "artifact-webhook-deliver")]
    body = job["body"]
    assert body["event"] == "artifact.changed" and body["artifact_id"] == pub["id"]
    assert body["kinds"] == ["expiry.expiring"] and body["expires_at"] == deadline.isoformat()
    assert body["expiry_revision"] == 0 and body["event_id"].startswith("evt_")
    (run,) = [j["payload"] for j in _jobs(pg_engine, "agent_response")]
    assert run["owner_user_id"] == OWNER and run["metadata"]["channel_id"] == bot["id"]
    assert run["metadata"]["phase"] == "expiring" and "expires on" in run["prompt"]

    _run_artifact_webhook_deliver(job)
    assert posts == [body]

    _set_level(env, pub["id"], "read")
    _run_artifact_webhook_deliver(job)
    assert posts == [body]


def test_an_editor_lowered_to_reader_gets_no_expiry(env, monkeypatch, pg_engine):
    import src.artifacts.watches as w

    _manager_events(monkeypatch)
    pub = _shared_artifact(env)
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook", events=["version", "expiry"])
    _set_level(env, pub["id"], "read")
    _expiring(env, pub["id"])

    _remind(env)

    assert _jobs(pg_engine, "artifact-webhook-deliver") == []


def test_hidden_comments_reach_only_editors_and_the_author(env, pg_engine):
    """With "Comments are visible to everyone" off, a comment change reaches
    a watcher only when they may see that thread: an Editor always, anyone
    else only for their own thread. Retired kinds are never queued."""
    import src.artifacts.watches as w

    pub = _artifact(env)
    env.update_settings(actor={"id": OWNER}, artifact_id=pub["id"], comments_visible=False)
    reader_ch = w.create_channel(
        READER, name="hook", target_kind="url", url="https://example.com/hook", digest_minutes=0
    )
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook", events=["comment"])
    _agent(pg_engine, owner=OWNER)
    owner_ch = w.create_channel(
        OWNER, name="bot", target_kind="agent", agent="policy-bot", instruction="x", digest_minutes=0
    )
    env.create_watch(actor={"id": OWNER}, artifact_id=pub["id"], channel="bot", events=["comment"])

    env.notify_changed(pub["id"], "comment", comment_author="someone-else")
    assert [j["payload"]["channel_id"] for j in _jobs(pg_engine, "artifact-watch-deliver")] == [owner_ch["id"]]
    env.notify_changed(pub["id"], "comment", comment_author=READER)
    channels = {j["payload"]["channel_id"] for j in _jobs(pg_engine, "artifact-watch-deliver")}
    assert reader_ch["id"] in channels

    # A watch stored with a retired kind before 0130 never gets that kind.
    before = len(_jobs(pg_engine, "artifact-watch-deliver"))
    env.notify_changed(pub["id"], "feedback")
    env.notify_changed(pub["id"], "proposal")
    assert len(_jobs(pg_engine, "artifact-watch-deliver")) == before


def test_a_digest_drops_retired_kinds(env):
    """A change queued before 0130 may still name a retired kind; the digest
    delivers only the kinds a watch may carry."""
    from app.artifacts.watch_delivery import collect
    from src.repositories import users_repo

    pub = _artifact(env)
    user = users_repo().get_by_id(READER)
    changes = [
        {"artifact_id": pub["id"], "watch_id": None, "kinds": ["feedback"], "head_version": 1},
        {"artifact_id": pub["id"], "watch_id": None, "kinds": ["proposal", "comment"], "head_version": 1},
    ]
    assert [e["kinds"] for e in collect(changes, user)] == [["comment"]]
    assert collect(changes[:1], user) == []


# ---------------------------------------------------------------------------
# the default channel — "Watch" from the list reuses it
# ---------------------------------------------------------------------------


def test_the_first_channel_becomes_the_default_and_a_watch_may_omit_it(env):
    import src.artifacts.watches as w
    from src.artifacts.errors import ArtifactError

    pub, other = _artifact(env), _artifact(env, title="Expenses")
    with pytest.raises(ArtifactError) as info:
        env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel=None)
    assert info.value.code == "no_default_channel" and info.value.status == 409

    first = w.create_channel(READER, name="first", target_kind="url", url="https://example.com/1")
    second = w.create_channel(READER, name="second", target_kind="url", url="https://example.com/2")
    assert first["is_default"] is True and second["is_default"] is False
    assert w.list_channels(READER)["default_channel_id"] == first["id"]

    made = env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel=None, events=["version"])
    assert made["channel_id"] == first["id"]

    assert w.update_channel(READER, "second", is_default=True)["is_default"] is True
    assert {c["name"]: c["is_default"] for c in w.list_channels(READER)["data"]} == {"first": False, "second": True}
    assert env.create_watch(actor={"id": READER}, artifact_id=other["id"], channel=None)["channel_id"] == second["id"]

    w.delete_channel(READER, "second")
    assert w.list_channels(READER)["default_channel_id"] is None


def test_surface_status_says_why_telegram_or_slack_is_unavailable(env, monkeypatch):
    import src.artifacts.watches as w

    assert w.surface_status(READER) == {"agnes": "ready", "telegram": "not_configured", "slack": "not_configured"}
    monkeypatch.setattr(w, "telegram_token", lambda: "token")
    monkeypatch.setattr(w, "slack_token", lambda: "token")
    assert w.surface_status(READER) == {"agnes": "ready", "telegram": "not_linked", "slack": "not_linked"}
    monkeypatch.setattr(w, "telegram_chat_id", lambda uid: 42)
    monkeypatch.setattr(w, "slack_user_id", lambda uid: "U123")
    assert w.surface_status(READER) == {"agnes": "ready", "telegram": "ready", "slack": "ready"}
    assert w.list_channels(READER)["surface_status"]["slack"] == "ready"


def test_watched_artifacts_are_flagged_and_filterable_in_the_list(env):
    import src.artifacts.watches as w
    from app.artifacts.access import _group_ids

    a, b = _artifact(env), _artifact(env, title="Expenses")
    w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=a["id"], channel="hook")
    rows, _ = env.repo.list_view(READER, group_ids=_group_ids(READER), view="shared", include_everyone=True)
    assert {r["id"]: r["i_watch"] for r in rows} == {a["id"]: True, b["id"]: False}
    only, total = env.repo.list_view(
        READER, group_ids=_group_ids(READER), view="shared", watching=True, include_everyone=True
    )
    assert [r["id"] for r in only] == [a["id"]] and total == 1


@pytest.fixture
def google_chat(env, monkeypatch):
    import httpx

    from app import switches
    from src.google_chat import client, sender
    from src.google_chat.secrets import StoredKey
    from src.personal_agent import delivery
    from tests.db_pg.test_google_chat_pg import FakeGoogle

    fake = FakeGoogle()
    fake.directory = {"id": "111", "primaryEmail": f"{READER}@example.com", "emails": []}
    fake.key["current"] = None
    fake.key["switch"] = False
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: fake.key["switch"] if name == "google_chat_notifications" else real(name),
    )
    monkeypatch.setattr(sender, "stored_key", lambda: fake.key["current"])
    monkeypatch.setattr(client, "access_token", lambda stored, scope: "token")
    monkeypatch.setattr(
        client, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle), follow_redirects=False)
    )
    monkeypatch.setattr(delivery, "own_hosts", lambda: frozenset())
    fake.ready_key = StoredKey(info={"client_email": "sa@example.iam.gserviceaccount.com"}, fingerprint="f1")
    return fake


def _google_chat_channel():
    import src.artifacts.watches as w

    return w.create_channel(
        READER, name="gc", target_kind="agent", agent="policy-bot", instruction="Assess.", deliver_to="google_chat"
    )


def test_google_chat_is_offered_only_when_it_is_on_and_reaches_the_user(google_chat, pg_engine):
    import src.artifacts.watches as w
    from src.artifacts.errors import ArtifactError
    from src.repositories import user_preferences_repo

    _agent(pg_engine)

    def refused(shown):
        assert w.surface_status(READER).get("google_chat") == shown
        with pytest.raises(ArtifactError) as exc:
            _google_chat_channel()
        assert exc.value.code == "surface_unavailable" and "Google Chat" in exc.value.message

    assert "google_chat" not in w.surface_status(READER)
    refused(None)
    google_chat.key["switch"] = True
    refused("not_configured")
    google_chat.key["current"] = google_chat.ready_key
    user_preferences_repo().set_google_chat_notifications(READER, False)
    refused("not_linked")

    user_preferences_repo().set_google_chat_notifications(READER, True)
    assert w.list_channels(READER)["surface_status"]["google_chat"] == "ready"
    assert _google_chat_channel()["deliver_to"] == "google_chat"
    assert google_chat.calls == []


def test_relay_to_google_chat_sent_unreachable_and_failed(google_chat, pg_engine):
    import httpx

    import app.artifacts.watch_delivery as d
    from src.repositories import artifact_watches_repo, google_chat_bindings_repo, user_preferences_repo

    google_chat.key["switch"] = True
    google_chat.key["current"] = google_chat.ready_key
    _agent(pg_engine)
    ch = _google_chat_channel()
    job = _finished_run(pg_engine, ch["id"])
    payload = {"channel_id": ch["id"], "job_id": job["id"], "status": "completed"}

    assert d.relay_agent_result_outcome(payload) == d.RELAY_DELIVERED
    [post] = google_chat.posts
    assert post["body"]["text"].startswith("Artifact watch — gc") and "business class" in post["body"]["text"]
    assert job["id"] in post["params"]["requestId"]
    assert artifact_watches_repo().get_channel(ch["id"])["failure_count"] == 0

    user_preferences_repo().set_google_chat_notifications(READER, False)
    assert d.relay_agent_result_outcome(payload) == d.RELAY_PERMANENT
    row = artifact_watches_repo().get_channel(ch["id"])
    assert row["failure_count"] == 1 and row["active"] is False
    assert "Google Chat" in row["last_error"] and "notification settings" in row["last_error"]

    user_preferences_repo().set_google_chat_notifications(READER, True)
    posted = len(google_chat.posts)
    d.relay_agent_result({**payload, "attempt": 1})
    assert len(google_chat.posts) == posted

    def resume():
        with pg_engine.begin() as conn:
            conn.execute(sa.text("UPDATE artifact_watch_channels SET active = TRUE WHERE id = :id"), {"id": ch["id"]})

    resume()
    google_chat.post_error = httpx.ConnectError("down")
    assert d.relay_agent_result_outcome(payload) == d.RELAY_RETRY

    google_chat.post_error = None
    google_chat.post_status = google_chat.dm_status = 404
    assert d.relay_agent_result_outcome(payload) == d.RELAY_RETRY
    row = artifact_watches_repo().get_channel(ch["id"])
    assert row["failure_count"] == 3 and "Google Chat" in row["last_error"]

    d.relay_agent_result(payload)
    [again] = _jobs(pg_engine, "artifact-watch-relay")
    assert again["payload"] == {**payload, "attempt": 1}
    d.relay_agent_result({**payload, "attempt": d.GOOGLE_CHAT_RELAY_RETRIES})
    assert len(_jobs(pg_engine, "artifact-watch-relay")) == 1

    google_chat_bindings_repo().delete(READER)
    google_chat.post_status = google_chat.dm_status = 200
    resume()
    tried = {**payload, "job_id": _finished_run(pg_engine, ch["id"], test=True)["id"]}
    google_chat.post_status = 500
    assert d.relay_agent_result_outcome(tried) == d.RELAY_RETRY
    google_chat.post_status = 200
    assert d.relay_agent_result_outcome(tried) == d.RELAY_DELIVERED
    assert artifact_watches_repo().get_channel(ch["id"])["failure_count"] == 5
    d.relay_agent_result({**payload, "attempt": 1})
    row = artifact_watches_repo().get_channel(ch["id"])
    assert len(google_chat.posts) > posted
    assert row["failure_count"] == 0 and row["last_error"] is None


def test_a_redirecting_receiver_is_a_failure_that_names_its_status(env, monkeypatch):
    import app.chat.webhook_delivery as wd
    import src.artifacts.watches as w
    from app.artifacts.watch_delivery import deliver_digest
    from src.repositories import artifact_watches_repo

    monkeypatch.setattr(wd, "validate_and_resolve", lambda url: "203.0.113.7")
    monkeypatch.setattr(wd, "_post_status_to_pinned_ip", lambda url, key, ip, body, extra_headers=None: 302)
    pub = _artifact(env)
    ch = w.create_channel(READER, name="hook", target_kind="url", url="https://example.com/hook")
    env.create_watch(actor={"id": READER}, artifact_id=pub["id"], channel="hook")
    _new_version(env, pub["id"], "# x\n\nv2\n", 1)

    with pytest.raises(RuntimeError):
        deliver_digest({"channel_id": ch["id"]})

    row = artifact_watches_repo().get_channel(ch["id"])
    assert "HTTP 302" in row["last_error"] and "redirect" in row["last_error"]
    assert row["failure_count"] == 1 and row["pending_count"] == 1
