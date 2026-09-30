"""A builder conversation belongs to the draft it builds, not to the rail.

Postgres-only (migration 0145, A3 ratchet): the DuckDB app-state backend
stores no marker and keeps its pre-0145 behaviour, which
``test_chat_sessions_contract.py`` pins from the other side — accept the
marker, drop it, answer "not a builder session".

What is under test is one reported pair of symptoms with one cause. Four
"Agent builder · Untitled" rows sat in a user's chat rail, and clicking the
draft they belonged to opened a fresh conversation instead of that one,
because nothing on the row said which builder a session was or what it was
building.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]

AGENT = "agent-builder"


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    return ChatSessionPgRepository(pg_engine)


def _builder(repo, *, user="owner@x", subject="agent-1", title="Agent builder · Untitled"):
    return repo.create_session(
        user_email=user,
        surface=Surface.WEB,
        title=title,
        profile=AGENT,
        profile_subject_id=subject,
    )


def _plain(repo, *, user="owner@x", title="A real conversation"):
    return repo.create_session(user_email=user, surface=Surface.WEB, title=title)


def test_a_builder_session_is_not_in_the_history(repo):
    plain = _plain(repo)
    _builder(repo)

    listed = [s.id for s in repo.list_sessions("owner@x")]

    assert listed == [plain.id]


def test_include_profiled_sees_every_session(repo):
    """The cross-gateway enumerator counts sessions, not history: a builder
    conversation held elsewhere is as live as any other and must be visible,
    or its turns route to a gateway that is not holding it."""
    plain = _plain(repo)
    builder = _builder(repo)

    listed = {s.id for s in repo.list_sessions("owner@x", include_profiled=True)}

    assert listed == {plain.id, builder.id}


def test_the_marker_survives_the_round_trip(repo):
    builder = _builder(repo, subject="agent-7")

    fetched = repo.get_session(builder.id)

    assert fetched is not None
    assert (fetched.profile, fetched.profile_subject_id) == (AGENT, "agent-7")


def test_a_plain_session_carries_no_marker(repo):
    fetched = repo.get_session(_plain(repo).id)

    assert fetched is not None
    assert fetched.profile is None
    assert fetched.profile_subject_id is None


def test_the_builder_finds_its_own_conversation_again(repo):
    builder = _builder(repo, subject="agent-1")
    _builder(repo, subject="agent-2")

    found = repo.find_profile_session("owner@x", AGENT, "agent-1")

    assert found is not None and found.id == builder.id


def test_lookup_is_scoped_to_the_owner(repo):
    _builder(repo, user="owner@x", subject="agent-1")

    assert repo.find_profile_session("someone.else@x", AGENT, "agent-1") is None


def test_lookup_finds_nothing_for_an_unbuilt_draft(repo):
    _builder(repo, subject="agent-1")

    assert repo.find_profile_session("owner@x", AGENT, "agent-99") is None


def test_an_archived_builder_conversation_is_not_resumed(repo):
    """Archiving one is how an owner says "start over" — it must not come
    back under them on the next open."""
    builder = _builder(repo, subject="agent-1")
    repo.archive_session(builder.id)

    assert repo.find_profile_session("owner@x", AGENT, "agent-1") is None


def test_the_newest_conversation_wins(repo):
    """Two tabs on one draft, or a row predating 0145 that carries no marker
    at all: the transcript the page shows is the most recent one."""
    _builder(repo, subject="agent-1")
    newer = _builder(repo, subject="agent-1")
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_sessions SET started_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) + timedelta(minutes=5), "id": newer.id},
        )

    found = repo.find_profile_session("owner@x", AGENT, "agent-1")

    assert found is not None and found.id == newer.id


def test_the_corpus_export_skips_builder_conversations(repo):
    """`list_completed_between` feeds the conversation export AND the
    chat-corpus facet extraction, which bills an LLM call per conversation.
    Configuring an agent is not a conversation about data."""
    now = datetime.now(UTC)
    plain = _plain(repo)
    builder = _builder(repo)
    with repo._engine.begin() as conn:
        for sid in (plain.id, builder.id):
            conn.execute(
                sa.text("UPDATE chat_sessions SET last_message_at = :t WHERE id = :id"),
                {"t": now - timedelta(minutes=1), "id": sid},
            )

    rows = repo.list_completed_between(now - timedelta(hours=1), now + timedelta(hours=1))

    assert [r["id"] for r in rows] == [plain.id]


def test_a_builder_with_no_way_back_stays_in_the_history(repo):
    """Hiding is earned by the restore path, not by being a builder.

    Only the agent builder's page can find its conversation again. A
    data-package or skill-author session hidden the same way would be
    unreachable — the rail is the only way back to it (Devin Review, #2736).
    """
    other = repo.create_session(
        user_email="owner@x",
        surface=Surface.WEB,
        title="Data package builder · Untitled",
        profile="data-package-builder",
        profile_subject_id=None,
    )
    hidden = _builder(repo)

    listed = [s.id for s in repo.list_sessions("owner@x")]

    assert other.id in listed
    assert hidden.id not in listed


def test_the_corpus_export_skips_every_builder_resumable_or_not(repo):
    """The corpus asks a different question: configuring anything is not a
    conversation about the owner's data, whoever can reach it afterwards."""
    now = datetime.now(UTC)
    other = repo.create_session(
        user_email="owner@x",
        surface=Surface.WEB,
        title="Skill author · Untitled",
        profile="skill-author",
        profile_subject_id=None,
    )
    plain = _plain(repo)
    with repo._engine.begin() as conn:
        for sid in (other.id, plain.id):
            conn.execute(
                sa.text("UPDATE chat_sessions SET last_message_at = :t WHERE id = :id"),
                {"t": now - timedelta(minutes=1), "id": sid},
            )

    rows = repo.list_completed_between(now - timedelta(hours=1), now + timedelta(hours=1))

    assert [r["id"] for r in rows] == [plain.id]


def test_the_legacy_export_sweep_skips_builders_too(repo):
    """`list_recently_active` feeds the file-based session processors, and
    left builders in while `list_completed_between` left them out. Same two
    reasons apply: it is not a conversation about the owner's data, and its
    page is CAPPED — a burst of builder sessions would starve older analyst
    ones out of every sweep (Devin Review, #2736)."""
    now = datetime.now(UTC)
    plain = _plain(repo)
    builder = _builder(repo)
    with repo._engine.begin() as conn:
        for sid in (plain.id, builder.id):
            conn.execute(
                sa.text("UPDATE chat_sessions SET last_message_at = :t WHERE id = :id"),
                {"t": now - timedelta(minutes=1), "id": sid},
            )

    ids = [s.id for s in repo.list_recently_active(limit=50)]

    assert plain.id in ids
    assert builder.id not in ids


def test_a_builder_session_with_no_subject_stays_in_the_history(repo):
    """Hiding is earned by reachability, and the lookup keys on the subject.

    `POST /api/chat/sessions` accepts `profile` without `profile_context`, so
    a builder session can exist with no subject at all — hidden by profile
    alone it would be reachable from nowhere (Devin Review, #2736).
    """
    orphan = repo.create_session(
        user_email="owner@x",
        surface=Surface.WEB,
        title="Agent builder · Untitled",
        profile=AGENT,
        profile_subject_id=None,
    )
    hidden = _builder(repo, subject="agent-1")

    listed = [s.id for s in repo.list_sessions("owner@x")]

    assert orphan.id in listed
    assert hidden.id not in listed
    # It is still a builder conversation for every other purpose.
    assert repo.get_session(orphan.id).profile == AGENT


def test_deleting_the_draft_hands_its_conversation_back(repo):
    """The marker hides a conversation on the promise that the builder can
    hand it back — which a deleted draft's builder cannot. Releasing the
    subject returns it to a listing the owner can reach (Devin Review,
    #2736); archived, because the work it was about is over."""
    doomed = _builder(repo, subject="agent-gone")
    other = _builder(repo, subject="agent-stays")

    repo.set_pinned(doomed.id, True)

    released = repo.release_profile_subject("agent-gone")

    assert released == 1
    row = repo.get_session(doomed.id)
    assert row.profile_subject_id is None
    assert row.archived is True
    # Archiving unpins — the invariant `archive_session` keeps, which a bulk
    # archive bypassing it has to keep itself, or a later restore revives a
    # pin for a draft that no longer exists.
    assert row.pinned_at is None
    # ...reachable in the archive, and still marked as what it was.
    assert doomed.id in [s.id for s in repo.list_sessions("owner@x", archived_only=True)]
    assert row.profile == AGENT
    # The sibling is untouched.
    assert repo.get_session(other.id).profile_subject_id == "agent-stays"


# ---------------------------------------------------------------------------
# 0171: the artifact-companion binding (Ask Agnes phase 2, spec §5.4)
# ---------------------------------------------------------------------------

COMPANION = "artifact-companion"
_BINDING = {"artifact_id": "shr_abc", "version": 3, "agent_id": "agent-pin", "pin_fingerprint": "a" * 64}


def _companion(repo, *, user="reader@x", subject="shr_abc", binding=_BINDING):
    return repo.create_session(
        user_email=user,
        surface=Surface.WEB,
        title="Ask Agnes",
        profile=COMPANION,
        profile_subject_id=subject,
        profile_context=binding,
    )


def test_the_companion_binding_survives_the_round_trip(repo):
    s = _companion(repo)

    fetched = repo.get_session(s.id)

    assert fetched is not None
    assert fetched.profile == COMPANION
    assert fetched.profile_subject_id == "shr_abc"
    assert fetched.profile_context == _BINDING


def test_a_null_pin_is_stored_as_an_explicit_null(repo):
    """Explicit ``null`` (no agent pinned at creation) is distinguishable from
    a missing key: the validator treats a missing key as malformed."""
    s = _companion(repo, binding={"artifact_id": "shr_abc", "version": 1, "agent_id": None, "pin_fingerprint": None})

    fetched = repo.get_session(s.id)

    assert fetched is not None
    assert fetched.profile_context == {
        "artifact_id": "shr_abc",
        "version": 1,
        "agent_id": None,
        "pin_fingerprint": None,
    }
    assert "agent_id" in fetched.profile_context


def test_every_other_session_carries_no_binding(repo):
    assert repo.get_session(_plain(repo).id).profile_context is None
    assert repo.get_session(_builder(repo).id).profile_context is None


def test_a_legacy_companion_session_is_listed_in_the_rail(repo):
    """Ask Agnes opens the artifact's conversation in the chat now (#2983)
    and no companion page is left to find a companion conversation again:
    the rows created before that are ordinary rail entries — reachable in
    ``/chat``, still under their own per-turn gates. (Not a resumable
    builder profile either, so nothing else hides them.)"""
    from app.chat.profiles import RESUMABLE_PROFILES

    assert COMPANION not in RESUMABLE_PROFILES
    plain = _plain(repo, user="reader@x")
    companion = _companion(repo)

    listed = {s.id for s in repo.list_sessions("reader@x")}

    assert listed == {plain.id, companion.id}


def test_the_cross_gateway_enumerator_still_counts_a_companion(repo):
    plain = _plain(repo, user="reader@x")
    companion = _companion(repo)

    listed = {s.id for s in repo.list_sessions("reader@x", include_profiled=True)}

    assert listed == {plain.id, companion.id}


def test_the_corpus_export_skips_companion_conversations(repo):
    """Private to the reader (spec D6): never analysed, never billed a facet
    call."""
    now = datetime.now(UTC)
    plain = _plain(repo, user="reader@x")
    companion = _companion(repo)
    with repo._engine.begin() as conn:
        for sid in (plain.id, companion.id):
            conn.execute(
                sa.text("UPDATE chat_sessions SET last_message_at = :t WHERE id = :id"),
                {"t": now - timedelta(minutes=1), "id": sid},
            )

    rows = repo.list_completed_between(now - timedelta(hours=1), now + timedelta(hours=1))

    assert [r["id"] for r in rows] == [plain.id]


# ---------------------------------------------------------------------------
# #2983: the artifact-bound Discuss lookup — aliases + newest bound row
# ---------------------------------------------------------------------------

DISCUSS = "artifact-discuss"


def _bound_discuss(repo, *, user="reader@x", subject="shr_abc", binding=None):
    return repo.create_session(
        user_email=user,
        surface=Surface.WEB,
        title="Discuss",
        profile=DISCUSS,
        profile_subject_id=subject,
        profile_context=binding
        or {"kind": "artifact_chat", "artifact_id": subject, "agent_id": None, "pin_fingerprint": None},
    )


def test_the_bound_lookup_matches_any_alias_and_answers_the_newest(repo):
    older = _bound_discuss(repo, subject="shr_abc")
    newer = _bound_discuss(repo, subject="art-1")
    for subject, aliases in (("shr_abc", ["art-1"]), ("art-1", ["shr_abc"])):
        found = repo.find_profile_session("reader@x", DISCUSS, subject, subject_aliases=aliases, artifact_bound=True)
        assert found is not None and found.id == newer.id
    only_share = repo.find_profile_session("reader@x", DISCUSS, "shr_abc", artifact_bound=True)
    assert only_share is not None and only_share.id == older.id


def test_the_bound_lookup_skips_unbound_rows_and_other_readers(repo):
    repo.create_session(
        user_email="reader@x", surface=Surface.WEB, title="Discuss", profile=DISCUSS, profile_subject_id="shr_abc"
    )
    _bound_discuss(repo, user="someone.else@x")
    assert repo.find_profile_session("reader@x", DISCUSS, "shr_abc", artifact_bound=True) is None
    # The unbound row is still what the plain lookup finds.
    assert repo.find_profile_session("reader@x", DISCUSS, "shr_abc") is not None


def test_the_bound_lookup_skips_an_archived_row(repo):
    s = _bound_discuss(repo)
    repo.archive_session(s.id)
    assert repo.find_profile_session("reader@x", DISCUSS, "shr_abc", artifact_bound=True) is None


@pytest.mark.parametrize("stored", ["'[]'::jsonb", "'\"shr_abc\"'::jsonb", "'42'::jsonb", "'true'::jsonb"])
def test_a_non_object_binding_is_refused_never_read_as_unbound(repo, pg_engine, stored):
    """A discuss row whose ``profile_context`` holds JSON that is not an
    object must not read back as ``None`` — that is an UNBOUND Discuss
    conversation, which would then spawn without its artifact's gates. It
    reads back as a malformed binding, which every seam refuses."""
    from app.chat.artifact_chat import is_artifact_bound, validate_bound_session
    from app.chat.artifact_companion import CompanionRefused
    from app.chat.profile_context import resolve_session_profile

    s = _bound_discuss(repo)
    with pg_engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE chat_sessions SET profile_context = {stored} WHERE id = :id"), {"id": s.id})
    row = repo.get_session(s.id)
    assert row.profile_context is not None
    assert is_artifact_bound(row) is True
    with pytest.raises(CompanionRefused) as refused:
        validate_bound_session(row)
    assert refused.value.reason == "artifact_chat_context_malformed"
    with pytest.raises(CompanionRefused):
        resolve_session_profile(row)


def test_a_sql_null_binding_still_reads_as_none(repo):
    s = repo.create_session(
        user_email="reader@x", surface=Surface.WEB, title="Discuss", profile=DISCUSS, profile_subject_id="shr_abc"
    )
    assert repo.get_session(s.id).profile_context is None
