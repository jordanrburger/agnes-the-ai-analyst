from __future__ import annotations

import threading
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from src.duckdb_conn import _open_duckdb
from src.source_access.principal import PassthroughHuman
from src.source_access.refusals import SourceAccessRefusal
from tests._wait import wait_until

REPO_ROOT = Path(__file__).resolve().parents[2]
STARTER = PassthroughHuman(user_id="u_s", email="s@x.com")
OTHER = PassthroughHuman(user_id="u_p", email="p@x.com")


def _upgrade(pg_engine, target: str = "head") -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, target)


@pytest.fixture
def repo(pg_engine, monkeypatch):
    _upgrade(pg_engine)
    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    from app.chat.persistence import ChatRepository

    chat = ChatRepository(_open_duckdb(":memory:"))
    assert chat._sessions_pg is not None
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email) VALUES ('u_s', 's@x.com'), ('u_p', 'p@x.com'), ('u_o', 'o@x.com')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO agents (id, owner_user_id, name, slug) VALUES "
                "('ag_own', 'u_s', 'mine', 'mine'), ('ag_shared', 'u_o', 'shared', 'shared')"
            )
        )
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: chat)
    audits: list[dict] = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: audits.append(kw))
    chat.audits = audits
    chat.engine = pg_engine
    return chat


def _lock_waiters(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()"
            )
        ).scalar_one()


def _claim(session_id, person=STARTER):
    from src.source_access.session_audience import claim_private

    claim_private(session_id, person)


def _private_since(repo, sid):
    return repo.get_session(sid).private_since


def test_a_web_session_of_the_starter_becomes_private_once(repo):
    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    _claim(s.id)
    first = _private_since(repo, s.id)
    assert first is not None
    _claim(s.id)
    assert _private_since(repo, s.id) == first
    assert [a["action"] for a in repo.audits] == ["source_access.session_private"]


def test_the_starter_is_matched_whatever_the_email_case(repo):
    s = repo.create_session(user_email="S@X.com", surface=Surface.WEB, origin="session")
    _claim(s.id)
    assert _private_since(repo, s.id) is not None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"surface": Surface.WEB, "origin": "foreign_driver"},
        {"surface": Surface.WEB, "origin": "shared"},
        {"surface": Surface.API, "agent_id": "ag_own", "origin": None},
        {"surface": Surface.SLACK_THREAD, "origin": "slack_thread"},
        {"surface": Surface.SLACK_THREAD, "origin": "session"},
        {"surface": Surface.API, "agent_id": "ag_shared", "origin": "session"},
        {"surface": Surface.API, "agent_id": "ag_missing", "origin": "session"},
        {"surface": Surface.TEAMS_DM, "origin": None},
    ],
)
def test_ineligible_sessions_refuse_the_delegated_read(repo, kwargs):
    s = repo.create_session(user_email="s@x.com", **kwargs)
    with pytest.raises(SourceAccessRefusal) as exc:
        _claim(s.id)
    assert exc.value.reason == "session_not_private"
    assert exc.value.status_code == 403
    assert _private_since(repo, s.id) is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"surface": Surface.WEB, "origin": None},
        {"surface": Surface.SLACK_DM, "origin": "slack_dm"},
        {"surface": Surface.API, "agent_id": "ag_own", "origin": "user_pat"},
        {"surface": Surface.API, "agent_id": "ag_own", "origin": "schedule"},
    ],
)
def test_eligible_sessions_become_private(repo, kwargs):
    s = repo.create_session(user_email="s@x.com", **kwargs)
    _claim(s.id)
    assert _private_since(repo, s.id) is not None


def test_someone_else_reading_in_the_starters_session_is_refused(repo):
    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    with pytest.raises(SourceAccessRefusal):
        _claim(s.id, OTHER)


def test_a_session_with_a_live_participant_is_never_private(repo):
    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    repo.add_session_participant(session_id=s.id, user_email="p@x.com", user_id="u_p", role="collaborator")
    with pytest.raises(SourceAccessRefusal):
        _claim(s.id)


def test_a_co_session_is_never_private(repo):
    src = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    co = repo.fork_session_as_co_session(
        src.id,
        owner_email="s@x.com",
        owner_user_id="u_s",
        invitee_email="p@x.com",
        invitee_user_id="u_p",
        origin="session",
    )
    with pytest.raises(SourceAccessRefusal):
        _claim(co.id)


def test_sharing_a_private_session_is_refused_and_sharing_first_refuses_the_read(repo):
    from src.source_access.session_audience import mark_shared

    private = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    _claim(private.id)
    with pytest.raises(SourceAccessRefusal) as exc:
        mark_shared(private.id)
    assert exc.value.reason == "session_private"

    shared = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    mark_shared(shared.id)
    assert repo.get_session(shared.id).origin == "shared"
    with pytest.raises(SourceAccessRefusal):
        _claim(shared.id)


def test_sharing_keeps_a_stronger_refused_origin(repo):
    from src.source_access.session_audience import mark_shared

    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="foreign_driver")
    mark_shared(s.id)
    assert repo.get_session(s.id).origin == "foreign_driver"


@pytest.mark.parametrize("first", ["invite", "read"])
def test_a_concurrent_invite_and_delegated_read_never_both_win(repo, first):
    from src.source_access.session_audience import mark_shared

    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    outcome: dict[str, str] = {}

    def _invite():
        try:
            mark_shared(s.id)
            outcome["invite"] = "won"
        except SourceAccessRefusal:
            outcome["invite"] = "refused"

    def _read():
        try:
            _claim(s.id)
            outcome["read"] = "won"
        except SourceAccessRefusal:
            outcome["read"] = "refused"

    holder = repo.engine.connect()
    tx = holder.begin()
    if first == "invite":
        holder.execute(sa.text("UPDATE chat_sessions SET origin = 'shared' WHERE id = :id"), {"id": s.id})
        racer = threading.Thread(target=_read)
    else:
        holder.execute(sa.text("UPDATE chat_sessions SET private_since = now() WHERE id = :id"), {"id": s.id})
        racer = threading.Thread(target=_invite)
    racer.start()
    wait_until(lambda: _lock_waiters(repo.engine) == 1, timeout=10)
    assert racer.is_alive()
    tx.commit()
    holder.close()
    racer.join(10)
    assert not racer.is_alive()
    assert list(outcome.values()) == ["refused"]
    final = repo.get_session(s.id)
    assert not (final.origin == "shared" and final.private_since is not None)


def test_a_foreign_drive_of_a_private_session_is_refused_and_keeps_it_private(repo):
    from src.source_access.session_origin import mark_driven_by_foreign_principal

    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    _claim(s.id)
    with pytest.raises(SourceAccessRefusal) as exc:
        mark_driven_by_foreign_principal(s.id, "u_p")
    assert exc.value.reason == "session_private"
    final = repo.get_session(s.id)
    assert (final.origin, final.private_since is not None) == ("session", True)


@pytest.mark.parametrize("first", ["drive", "read"])
def test_a_concurrent_foreign_drive_and_delegated_read_never_both_win(repo, first):
    from src.source_access.session_origin import mark_driven_by_foreign_principal

    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    outcome: dict[str, str] = {}

    def _drive():
        try:
            mark_driven_by_foreign_principal(s.id, "u_p")
            outcome["drive"] = "won"
        except SourceAccessRefusal:
            outcome["drive"] = "refused"

    def _read():
        try:
            _claim(s.id)
            outcome["read"] = "won"
        except SourceAccessRefusal:
            outcome["read"] = "refused"

    holder = repo.engine.connect()
    tx = holder.begin()
    if first == "drive":
        holder.execute(sa.text("UPDATE chat_sessions SET origin = 'foreign_driver' WHERE id = :id"), {"id": s.id})
        racer = threading.Thread(target=_read)
    else:
        holder.execute(sa.text("UPDATE chat_sessions SET private_since = now() WHERE id = :id"), {"id": s.id})
        racer = threading.Thread(target=_drive)
    racer.start()
    wait_until(lambda: _lock_waiters(repo.engine) == 1, timeout=10)
    assert racer.is_alive()
    tx.commit()
    holder.close()
    racer.join(10)
    assert not racer.is_alive()
    assert list(outcome.values()) == ["refused"]
    final = repo.get_session(s.id)
    assert not (final.origin == "foreign_driver" and final.private_since is not None)


def test_the_corpus_walks_leave_private_sessions_out(repo):
    from datetime import UTC, datetime, timedelta

    from src.conversation_export import ConversationExportRepoBundle, records_for_session_ids

    now = datetime.now(UTC)
    plain = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    private = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    _claim(private.id)
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_sessions SET last_message_at = :t WHERE id = ANY(:ids)"),
            {"t": now - timedelta(minutes=1), "ids": [plain.id, private.id]},
        )

    rows = repo._sessions_pg.list_completed_between(now - timedelta(hours=1), now + timedelta(hours=1))
    assert [r["id"] for r in rows] == [plain.id]

    class _Empty:
        def __getattr__(self, name):
            return lambda *a, **k: {}

    bundle = ConversationExportRepoBundle(
        sessions=repo,
        messages=_Empty(),
        calls=_Empty(),
        feedback=_Empty(),
        memories=_Empty(),
        users=_Empty(),
        content_mode="full",
    )
    records = records_for_session_ids(bundle, [plain.id, private.id])
    assert len(records) == 1
    assert private.id not in str(records)
    assert plain.id in str(records)


def _child(repo, parent_id, *, agent_id="ag_own", private=False, delegated_from=True):
    return repo.create_session(
        user_email="s@x.com",
        surface=Surface.API,
        agent_id=agent_id,
        delegation_depth=1,
        origin="session",
        delegated_from=parent_id if delegated_from else None,
        private=private,
    )


def test_a_child_on_the_starters_own_agent_under_a_parent_on_someone_elses_agent_is_refused(repo):
    parent = repo.create_session(user_email="s@x.com", surface=Surface.API, agent_id="ag_shared", origin="session")
    child = _child(repo, parent.id)
    with pytest.raises(SourceAccessRefusal) as exc:
        _claim(child.id)
    assert exc.value.reason == "session_not_private"
    assert _private_since(repo, parent.id) is None
    assert _private_since(repo, child.id) is None
    assert repo.audits == []


def test_a_childs_read_makes_its_eligible_parent_private_with_it(repo):
    parent = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    child = _child(repo, parent.id)
    _claim(child.id)
    assert _private_since(repo, parent.id) is not None
    assert _private_since(repo, child.id) is not None
    assert sorted(a["params"]["session_id"] for a in repo.audits) == sorted([parent.id, child.id])


def test_a_child_whose_parent_was_shared_first_is_refused(repo):
    from src.source_access.session_audience import mark_shared

    parent = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    child = _child(repo, parent.id)
    mark_shared(parent.id)
    with pytest.raises(SourceAccessRefusal):
        _claim(child.id)
    assert _private_since(repo, child.id) is None


def test_a_child_of_a_private_parent_is_created_private_and_reads(repo):
    parent = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    _claim(parent.id)
    child = _child(repo, parent.id, private=True)
    assert child.private_since is not None
    assert child.delegated_from == parent.id
    _claim(child.id)
    assert [a["params"]["session_id"] for a in repo.audits] == [parent.id]


def test_a_child_on_someone_elses_agent_never_reads_even_under_a_private_parent(repo):
    parent = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    _claim(parent.id)
    child = _child(repo, parent.id, agent_id="ag_shared")
    with pytest.raises(SourceAccessRefusal):
        _claim(child.id)


def test_a_delegate_child_with_no_recorded_parent_is_refused(repo):
    child = _child(repo, None, delegated_from=False)
    with pytest.raises(SourceAccessRefusal):
        _claim(child.id)


def test_a_child_whose_parent_belongs_to_someone_else_is_refused(repo):
    parent = repo.create_session(user_email="p@x.com", surface=Surface.WEB, origin="session")
    child = _child(repo, parent.id)
    with pytest.raises(SourceAccessRefusal):
        _claim(child.id)
    assert _private_since(repo, parent.id) is None


def test_two_concurrent_first_claims_audit_once(repo):
    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    errors: list[BaseException] = []

    def _read():
        try:
            _claim(s.id)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    holder = repo.engine.connect()
    tx = holder.begin()
    holder.execute(sa.text("SELECT id FROM chat_sessions WHERE id = :id FOR UPDATE"), {"id": s.id})
    racers = [threading.Thread(target=_read) for _ in range(2)]
    for racer in racers:
        racer.start()
    wait_until(lambda: _lock_waiters(repo.engine) == 2, timeout=10)
    assert all(racer.is_alive() for racer in racers)
    tx.commit()
    holder.close()
    for racer in racers:
        racer.join(10)
    assert errors == []
    assert _private_since(repo, s.id) is not None
    assert [a["action"] for a in repo.audits] == ["source_access.session_private"]


def test_only_a_claimed_session_withholds_its_run_summary(repo, monkeypatch):
    from app.chat.agent_run_close import close_agent_run_for_job
    from src import repositories

    calls: list[dict] = []

    class FakeRuns:
        def close_by_job_id(self, job_id, status, **kw):
            calls.append(kw)
            return True

    monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRuns())
    claimed = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    open_session = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    _claim(claimed.id)

    for sid in (claimed.id, open_session.id):
        close_agent_run_for_job(
            {"id": f"job_{sid}", "kind": "agent_response"},
            "completed",
            result={"answer": "rows: 42", "session_id": sid, "parsed": {"rows": 42}},
        )

    assert [c["summary"] for c in calls] == [None, "rows: 42"]
    assert [c["outcome"] for c in calls] == [None, {"rows": 42}]
    assert [c["session_id"] for c in calls] == [claimed.id, open_session.id]


def test_only_a_claimed_session_withholds_its_sync_run_summary_and_outcome(repo, monkeypatch):
    from app.api import agent_runtime as runtime

    calls: list[dict] = []

    class FakeRuns:
        def close_run(self, run_id, status, **kw):
            calls.append({"status": status, **kw})
            return True

    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: FakeRuns())
    monkeypatch.setattr(runtime, "measured_cost_usd", lambda *a: None)
    claimed = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    open_session = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    _claim(claimed.id)

    for sid in (claimed.id, open_session.id):
        runtime._close_sync_run(
            f"run_{sid}",
            {"id": "agent_1"},
            {"answer": "rows: 42", "chat_id": sid},
            {"input": 1, "output": 2},
            200,
            {},
            outcome={"rows": 42},
        )

    assert [c["status"] for c in calls] == ["succeeded", "succeeded"]
    assert [c["summary"] for c in calls] == [None, "rows: 42"]
    assert [c["outcome"] for c in calls] == [None, {"rows": 42}]
    assert [c["tokens_input"] for c in calls] == [1, 1]


def test_a_read_refused_for_a_missing_credential_leaves_the_session_shareable(repo, pg_engine, monkeypatch):
    from connectors.bigquery import delegated as sa_bq
    from connectors.bigquery.access import BqProjects
    from src.repositories.source_user_credentials_pg import SourceUserCredentialsPgRepository
    from src.source_access import credentials
    from src.source_access.session_audience import mark_shared

    class _Service:
        projects = BqProjects(billing="billing-proj", data="data-proj")

    monkeypatch.setenv("AGNES_VAULT_KEY", "TWMxHbnAmXbo9lHXNfLC8_ItqIYWatKQ_rOx1Vgg1yA=")
    credentials.reset_for_tests()
    monkeypatch.setattr(credentials, "_repo", lambda: SourceUserCredentialsPgRepository(pg_engine))
    monkeypatch.setattr(sa_bq, "resolve_passthrough_human", lambda user: STARTER)
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: _Service())

    s = repo.create_session(user_email="s@x.com", surface=Surface.WEB, origin="session")
    with pytest.raises(SourceAccessRefusal) as exc:
        sa_bq.user_bq_access({"id": "u_s", "email": "s@x.com"}, session_id=s.id)
    assert exc.value.reason == "credential_missing"
    assert _private_since(repo, s.id) is None
    assert repo.audits == []

    mark_shared(s.id)
    assert repo.get_session(s.id).origin == "shared"
