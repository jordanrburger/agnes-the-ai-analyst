"""Readable approval cards for artifact writes (Ask Agnes in Artifacts, #2983).

The approval card used to show a non-technical reader a dark block of raw
JSON. The server now derives a ``preview`` for every ``artifact_*`` tool call
parked on an approval — the artifact's title and reader link resolved AS THE
SESSION'S USER (never trusted from the model's arguments), the comment /
version text bounded, and the kind of write — in ONE place both providers
(native runner and kai engine) pass through: ``ChatManager._pump_frames``.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.artifacts import access
from app.chat import approval_preview as ap
from tests.chat_fakes import _wait_until

ARTIFACT = {
    "id": "B2--MjhbConxTUNw5JPlEF1e",
    "share_id": "ShareTok_123",
    "title": "Infra cost review — September",
    "head_version": 5,
    "next_version": 6,
    "status": "draft",
    "visibility": "instance",
}

USER = {"id": "u-1", "email": "reader@example.com"}


@pytest.fixture(autouse=True)
def _empty_catalog(monkeypatch):
    """The service's FULL bundle validation (which the card now runs) reads
    the table registry for the remote-table rule; an empty catalog keeps
    these tests off the database."""
    monkeypatch.setattr("src.repositories.table_registry_repo", list)


@pytest.fixture
def readable(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})


@pytest.fixture
def unreadable(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(ARTIFACT))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: None)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})


# ---------------------------------------------------------------------------
# which tools get a preview
# ---------------------------------------------------------------------------


def test_the_three_text_writes_get_the_full_preview_and_other_artifact_tools_an_action():
    """Comment, reply, version get the full write preview. A share / unshare
    / password / rotate-link / trash / purge / version-delete / settings call
    gets the lighter ``action`` card (TEAG-374,
    ``tests/test_chat_approval_actions.py``): the recipients, level and
    confirm flags ARE the decision there, so each is said in words. A
    read-only tool never asks, so it gets neither."""
    assert ap.artifact_write_kind("mcp__agnes__artifact_comment") == "comment"
    assert ap.artifact_write_kind("mcp__agnes__artifact_comment_reply") == "reply"
    assert ap.artifact_write_kind("mcp__agnes__artifact_update") == "version"
    for tool in (
        "artifact_share",
        "artifact_unshare",
        "artifact_password",
        "artifact_rotate_link",
        "artifact_trash",
        "artifact_purge",
        "artifact_version_delete",
        "artifact_settings",
    ):
        assert ap.artifact_write_kind(f"mcp__agnes__{tool}") == "action", tool
    for tool in ("artifact_get", "artifact_read"):
        assert ap.artifact_write_kind(f"mcp__agnes__{tool}") is None, tool
    assert ap.artifact_write_kind("Bash") is None
    assert ap.artifact_write_kind("mcp__agnes__data_app_delete_draft") is None


def test_tool_names_are_matched_exactly_per_provider():
    """Spoof-proof naming (adversarial review, #8). The native runner names
    an Agnes foundation tool ``mcp__agnes__<tool>``; a proxied universal-MCP
    source's tool is ``mcp__agnes__<source>.<tool>`` (a `.` in the name), and
    a source slug like ``artifact_hub`` must never read as ours. The kai
    engine registers the host under ``host`` (``mcp__host__<name>``), so on
    that path ``mcp__agnes__…`` is some other server. A bare name is never
    an MCP tool at all."""
    # foreign server / passthrough shapes / bare names
    assert ap.artifact_write_kind("mcp__othersrv__artifact_comment") is None
    assert ap.artifact_write_kind("mcp__agnes__artifact_hub.comment") is None
    assert ap.artifact_write_kind("mcp__agnes__artifact_comment.x") is None
    assert ap.artifact_write_kind("artifact_comment") is None
    assert ap.artifact_write_kind("mcp__agnes__ARTIFACT_COMMENT") is None
    assert ap.artifact_write_kind("mcp__agnes__artifact_comment_reply_") is None
    # the engine's naming
    assert ap.artifact_write_kind("mcp__host__artifact_comment", engine=True) == "comment"
    assert ap.artifact_write_kind("mcp__host__artifact_update", engine=True) == "version"
    assert ap.artifact_write_kind("mcp__host__artifact_comment", engine=False) is None
    assert ap.artifact_write_kind("mcp__agnes__artifact_comment", engine=True) is None
    assert ap.artifact_write_kind("mcp__host__artifact_hub.comment", engine=True) is None
    assert ap.artifact_write_kind("mcp__agnes-foundation__artifact_comment") == "comment"
    assert ap.artifact_write_kind("mcp__agnes-foundation__workflow_update") == "action"
    assert ap.artifact_write_kind("mcp__agnes-foundation__artifact_hub.comment") is None
    assert ap.artifact_write_kind("mcp__agnes-foundation__artifact_comment", engine=True) is None


def test_engine_name_that_a_passthrough_source_also_exposes_gets_no_preview(monkeypatch):
    """On the engine every host tool is a flat ``mcp__host__<name>``, so a
    passthrough source exposing a tool literally named ``artifact_comment``
    makes the name mean two things — the same rule ``tool_approvals`` applies
    to session grants: ambiguous matches NEITHER. A failing index lookup is
    ambiguous too (fail closed: no preview, never a wrong one)."""
    from app.chat import tool_approvals

    monkeypatch.setattr(tool_approvals, "_passthrough_index", lambda: [{"exposed_name": "artifact_comment"}])
    assert ap.artifact_write_kind("mcp__host__artifact_comment", engine=True) is None
    assert ap.artifact_write_kind("mcp__host__artifact_update", engine=True) == "version"
    assert ap.artifact_write_kind("mcp__agnes__artifact_comment") == "comment", "the native name is namespaced"

    def _boom():
        raise RuntimeError("no db")

    monkeypatch.setattr(tool_approvals, "_passthrough_index", _boom)
    assert ap.artifact_write_kind("mcp__host__artifact_comment", engine=True) is None


def test_the_engine_provider_names_the_host_server_the_preview_expects():
    """Pin the engine's naming to the constant the grants module already
    pins, so the two cannot drift apart silently."""
    from app.chat import tool_approvals

    assert ap.ENGINE_MCP_SERVER == tool_approvals.KAI_HOST_MCP_SERVER == "host"
    assert ap.AGNES_MCP_SERVER == tool_approvals.AGNES_MCP_SERVER == "agnes"
    assert ap.FOUNDATION_MCP_SERVER == tool_approvals.FOUNDATION_MCP_SERVER == "agnes-foundation"


# ---------------------------------------------------------------------------
# the artifact is resolved by the SERVER, as the session's user
# ---------------------------------------------------------------------------


def test_readable_artifact_resolves_title_and_link(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "Hello", "title": "Answers", "version": 1},
        USER,
    )
    assert preview["kind"] == "comment"
    assert preview["readable"] is True
    assert preview["artifact_title"] == "Infra cost review — September"
    assert preview["artifact_url"] == "https://hub.example.com/p/ShareTok_123"
    assert preview["version"] == 1
    assert preview["title"] == "Answers"
    assert preview["body"] == "Hello"
    assert preview["body_truncated"] is False


def test_unreadable_artifact_gets_no_title_and_no_link(unreadable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": "Hello"}, USER
    )
    assert preview["readable"] is False
    assert preview["artifact_title"] is None
    assert preview["artifact_url"] is None
    assert preview["version"] is None, "the head version is registry data too"
    # The comment text is still shown — it is what the user is deciding on.
    assert preview["body"] == "Hello"


def test_unknown_artifact_gets_no_title(monkeypatch):
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: None)
    monkeypatch.setattr(access, "effective_level", lambda *a: "read")
    preview = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": "nope", "body": "x"}, USER)
    assert preview["readable"] is False and preview["artifact_title"] is None


def test_no_user_means_unreadable(readable):
    preview = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"]}, None)
    assert preview["readable"] is False and preview["artifact_title"] is None


def test_a_title_in_the_arguments_never_becomes_the_artifact_title(unreadable):
    """The model can put any string in its arguments; the ARTIFACT title on
    the card comes from the registry or not at all."""
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 3, "markdown": "# x", "title": "Totally the real doc"},
        USER,
    )
    assert preview["artifact_title"] is None
    assert preview["title"] == "Totally the real doc"  # shown as the NEW title, labelled as such by the client


def test_the_artifact_may_be_addressed_by_reader_link(monkeypatch):
    seen: list[str] = []

    def _resolve(ref):
        seen.append(ref)
        return dict(ARTIFACT)

    monkeypatch.setattr(access, "resolve_agent_artifact", _resolve)
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": "https://hub.example.com/p/ShareTok_123/review", "body": "x"},
        USER,
    )
    assert seen == ["ShareTok_123"]
    assert preview["artifact_title"] == ARTIFACT["title"]


def test_readability_is_the_write_routes_predicate_not_the_public_link_rule(monkeypatch):
    """A public artifact addressed by its share id opens for reading through
    ``agent_read_level`` (Ask Agnes), but ``POST …/comments`` gates on
    ``require_artifact_level("read")`` = ``effective_level`` — the run would
    404. The card must not say "post a comment on T" for a call that cannot
    run (adversarial review, #10)."""
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: {**ARTIFACT, "visibility": "public"})
    monkeypatch.setattr(access, "agent_read_level", lambda user, artifact, ref: "read")
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: None)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["share_id"], "body": "x"}, USER
    )
    assert preview["readable"] is False and preview["artifact_title"] is None


def test_a_malformed_reference_yields_an_unreadable_preview(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": "not a ref!", "body": "x"}, USER
    )
    assert preview["readable"] is False and preview["artifact_title"] is None


def test_a_resolver_failure_never_breaks_the_preview(monkeypatch):
    def _boom(ref):
        raise RuntimeError("db down")

    monkeypatch.setattr(access, "resolve_agent_artifact", _boom)
    preview = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": "x", "body": "hi"}, USER)
    assert preview["readable"] is False and preview["body"] == "hi"


# ---------------------------------------------------------------------------
# per-kind fields
# ---------------------------------------------------------------------------


def test_version_numbers_are_the_artifacts_not_the_models(readable, monkeypatch):
    """The service publishes ``next_version`` and only checks that
    ``base_version`` is servable: head 5, base_version 3 → v6 is published.
    A card saying "publish version 4 (replacing 3)" would describe a version
    that never exists (adversarial review, #5). The card uses the artifact's
    head/next, sizes the CURRENT version, and shows the model's base apart —
    flagged when it is not the head."""
    repo = MagicMock()
    repo.get_version.return_value = {"number": 5, "source_bytes": 1200, "html_bytes": 4000}
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {
            "artifact_id": ARTIFACT["id"],
            "base_version": 3,
            "markdown": "# New\n\nline two\nline three",
            "note": "Added September numbers",
            "title": "Infra cost review — October",
        },
        USER,
    )
    assert preview["kind"] == "version"
    assert preview["version"] == 5 and preview["new_version"] == 6
    assert preview["base_version"] == 3 and preview["base_stale"] is True
    assert preview["note"] == "Added September numbers"
    assert preview["title"] == "Infra cost review — October" and preview["title_changed"] is True
    assert preview["body_format"] == "markdown" and preview["body"].startswith("# New")
    # Sizes are what the write will STORE — the builder's page bytes and the
    # retained source — against the head's stored bytes.
    assert preview["change"]["new_source_bytes"] == len(b"# New\n\nline two\nline three")
    assert preview["change"]["new_html_bytes"] > preview["change"]["new_source_bytes"]
    assert preview["change"]["base_html_bytes"] == 4000 and preview["change"]["base_source_bytes"] == 1200
    # The head row once (sizes, the comparison), and — because `queries` is
    # omitted and the base is NOT the head — the base row once, for the
    # bundle the write carries forward (#3020).
    assert [c.args for c in repo.get_version.call_args_list] == [(ARTIFACT["id"], 5), (ARTIFACT["id"], 3)]

    current = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "x"}, USER
    )
    assert current["base_version"] == 5 and current["base_stale"] is False
    no_base = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x"}, USER
    )
    assert no_base["base_version"] is None and no_base["base_stale"] is None
    assert no_base["version"] == 5 and no_base["new_version"] == 6


def test_other_artifact_writes_get_the_action_card_and_keep_the_json(readable):
    frame = {
        "type": "approval_request",
        "tool": "mcp__agnes__artifact_share",
        "command": '{"artifact_id": "x", "group_id": "g1", "level": "manage"}',
        "reason": "The MCP tool 'artifact_share' is not declared read-only, so it can change state; confirm before it runs.",
        "arguments": {"artifact_id": ARTIFACT["id"], "group_id": "g1", "level": "manage"},
    }
    ap.attach_artifact_preview(frame, USER)
    assert frame["preview"]["kind"] == "action"
    assert frame["reason"] == "Nothing changes until you allow it."
    assert frame["command"].startswith("{"), "the raw JSON stays, behind Technical details"


def test_text_fields_are_bounded(readable):
    """The caps are the SERVER'S OWN input limits (``preview_limits``): a
    comment body is shown whole up to what the route accepts — every
    accepted comment is fully inspectable — and the title / quote caps are
    the route's, so nothing a run would accept is ever cut silently, and a
    cut is reported (review finding #4, round 5)."""
    limits = ap.preview_limits("comment")
    long_body = "x" * (limits["body"] + 10)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": long_body, "title": "t" * 600, "quote": "q" * 5000},
        USER,
    )
    assert len(preview["body"]) == limits["body"] and preview["body_truncated"] is True
    assert len(preview["title"]) == limits["title"] == 200 and preview["title_truncated"] is True
    assert len(preview["quote"]) == limits["quote"] == 2000 and preview["quote_truncated"] is True
    ok = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "x" * limits["body"], "title": "t" * 200, "quote": "q" * 2000},
        USER,
    )
    assert ok["title_truncated"] is False and ok["quote_truncated"] is False and ok["body_truncated"] is False
    reply = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply",
        {"artifact_id": ARTIFACT["id"], "thread_id": "t", "body": "r" * ap.preview_limits("reply")["body"]},
        USER,
    )
    assert reply["body_truncated"] is False and len(reply["body"]) == ap.preview_limits("reply")["body"]


def test_non_string_arguments_are_ignored_not_crashed(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": 12, "body": {"nested": True}, "version": "two", "title": None},
        USER,
    )
    assert preview["body"] is None and preview["version"] is None and preview["title"] is None
    assert preview["readable"] is False


def test_missing_arguments_fall_back_to_the_command_json(readable):
    """A frame replayed without ``arguments`` (older provider) still gets a
    preview when its ``command`` is the pretty-printed JSON the engine
    provider sends."""
    frame = {
        "type": "approval_request",
        "tool": "mcp__agnes__artifact_comment",
        "command": json.dumps({"artifact_id": ARTIFACT["id"], "body": "from command"}, indent=2),
        "reason": "engine copy",
    }
    ap.attach_artifact_preview(frame, USER)
    assert frame["preview"]["body"] == "from command"


# ---------------------------------------------------------------------------
# attaching to the frame
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# the manager stamps the preview for BOTH providers — one seam
# ---------------------------------------------------------------------------


def _manager(tmp_path):
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from tests._system_db import migrated_system_db
    from tests.test_chat_manager import _make_workdir_mgr

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=_make_workdir_mgr(tmp_path, repo),
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


def test_pump_attaches_the_preview_before_fan_out(tmp_path, readable, monkeypatch):
    from app.chat.manager import Surface
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle

    seen: list[tuple] = []

    def _principal(session, email):
        seen.append((getattr(session, "id", None), email))
        return {**USER, "email": email}

    monkeypatch.setattr(ap, "lookup_principal", _principal)
    mgr = _manager(tmp_path)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(mgr, s.id, "u@x", ws)
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "approval_request",
                "request_id": "appr-1",
                "tool": "mcp__agnes__artifact_comment",
                "command": 'artifact_comment({"artifact_id": "B2--MjhbConxTUNw5JPlEF1e", "body": "Hello"})',
                "reason": "The MCP tool 'artifact_comment' is not declared read-only, so it can change state; confirm before it runs.",
                "timeout_seconds": 300,
                "arguments": {"artifact_id": ARTIFACT["id"], "body": "Hello", "title": "Answers"},
            }
        )
        assert await _wait_until(lambda: bool(live.pending_approvals))
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass
        sent = [json.loads(m) if isinstance(m, str) else m for m in ws.sent]
        cards = [f for f in sent if f.get("type") == "approval_request"]
        assert cards, "the card reached the web sink"
        card = cards[0]
        assert card["preview"]["artifact_title"] == ARTIFACT["title"]
        assert card["preview"]["title"] == "Answers"
        assert card["reason"] == ap.ARTIFACT_APPROVAL_REASON
        assert "arguments" not in card
        # The pending registry (what a reconnect replays) holds the same envelope.
        assert live.pending_approvals["appr-1"]["preview"]["kind"] == "comment"
        # Resolved for the SESSION (its row, so a co-session or scoped agent
        # narrows), not for the owner's email alone.
        assert seen == [(s.id, "u@x")]

    asyncio.run(_run())


def test_pump_survives_a_preview_failure(tmp_path, monkeypatch):
    from app.chat.manager import Surface
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle

    def _boom(frame, user):
        raise RuntimeError("preview exploded")

    monkeypatch.setattr(ap, "lookup_principal", lambda session, email: USER)
    monkeypatch.setattr(ap, "attach_artifact_preview", _boom)
    mgr = _manager(tmp_path)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(mgr, s.id, "u@x", ws)
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "approval_request",
                "request_id": "appr-2",
                "tool": "mcp__agnes__artifact_comment",
                "command": "artifact_comment({})",
                "reason": "r",
                "timeout_seconds": 300,
                "arguments": {"artifact_id": "x"},
            }
        )
        assert await _wait_until(lambda: bool(live.pending_approvals))
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass
        assert "appr-2" in live.pending_approvals, "a broken preview never loses the card"

    asyncio.run(_run())


def test_lookup_principal_resolves_the_sessions_effective_identity(monkeypatch):
    """The same resolver the delivered-content and broker paths use
    (`session_identity.content_principal`): the owner row for a solo session,
    a restricted principal for a co-session or a narrowing agent session,
    nothing when the identity cannot be resolved."""
    from types import SimpleNamespace

    repo = MagicMock()
    repo.get_by_email.return_value = {"id": "u-9", "email": "o@x"}
    monkeypatch.setattr("src.repositories.users_repo", lambda: repo)
    sentinel = object()
    calls: list = []

    def _content_principal(session, owner):
        calls.append((session, owner))
        return sentinel

    monkeypatch.setattr("app.chat.session_identity.content_principal", _content_principal)
    session = SimpleNamespace(id="chat_1", agent_id="ag_1", is_co_session=False)
    assert ap.lookup_principal(session, "o@x") is sentinel
    assert calls == [(session, {"id": "u-9", "email": "o@x"})]

    repo.get_by_email.return_value = None
    assert ap.lookup_principal(session, "o@x") is None, "no owner row → nothing, not the email"
    assert ap.lookup_principal(session, "") is None
    repo.get_by_email.return_value = {"id": "u-9", "email": "o@x"}
    repo.get_by_email.side_effect = RuntimeError("no db")
    assert ap.lookup_principal(session, "o@x") is None


def _agent_principal(intersection: frozenset[str]):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="chat_1",
        agent_id="ag_1",
        owner_user_id=USER["id"],
        owner_email=USER["email"],
        intersection={"artifact": intersection},
        caller_user_id=USER["id"],
        caller_email=USER["email"],
    )


def test_a_scoped_agent_session_cannot_preview_what_only_its_owner_can_read(monkeypatch):
    """Co-drive / scoped-agent sessions: the owner OWNS the artifact, but the
    session's effective authority is the intersection. Resolving with the
    owner's email would put the title and share link of an artifact outside
    the intersection on a card every participant sees — for a call that
    would then be refused. The real access check runs here (a principal's
    level is pure); only the registry lookup is faked."""
    owned = {**ARTIFACT, "owner_user_id": USER["id"]}
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(owned))
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})

    args = {"artifact_id": ARTIFACT["id"], "body": "Hello", "version": 2}
    narrowed = ap.build_artifact_preview("mcp__agnes__artifact_comment", args, _agent_principal(frozenset()))
    assert narrowed["readable"] is False
    assert narrowed["artifact_title"] is None and narrowed["artifact_url"] is None
    assert narrowed["version"] == 2, "the model's own argument is still shown; nothing from the registry is"

    widened = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", args, _agent_principal(frozenset({ARTIFACT["id"]}))
    )
    assert widened["readable"] is True and widened["artifact_title"] == ARTIFACT["title"]

    # The owner themself (a solo session) reads it as before.
    solo = ap.build_artifact_preview("mcp__agnes__artifact_comment", args, {"id": USER["id"], "email": USER["email"]})
    assert solo["readable"] is True


def test_a_co_session_cannot_preview_outside_its_intersection(monkeypatch):
    from app.auth.session_principal import SessionPrincipal

    owned = {**ARTIFACT, "owner_user_id": USER["id"]}
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(owned))
    principal = SessionPrincipal(
        session_id="chat_1",
        participant_user_ids=[USER["id"], "u-2"],
        participant_emails=[USER["email"], "b@example.com"],
        intersection={"artifact": frozenset()},
    )
    preview = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"]}, principal)
    assert preview["readable"] is False and preview["artifact_title"] is None and preview["version"] is None


# ---------------------------------------------------------------------------
# access denied = nothing from the registry, not "no title"
# ---------------------------------------------------------------------------


def test_a_denied_artifact_leaks_no_metadata(unreadable, monkeypatch):
    """When the artifact exists but the level is denied, the row must not
    reach the preview at all: no head / next version, no current-version
    sizes, no "is the title changed" comparison against the private title."""
    repo = MagicMock()
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    comment = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": "x"}, USER
    )
    assert comment["version"] is None, "the head version is registry data"

    version = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 3, "markdown": "# x", "title": "Guess"},
        USER,
    )
    assert version["version"] is None and version["new_version"] is None
    assert version["base_version"] == 3 and version["base_stale"] is None, "the model's own argument, unjudged"
    assert version["title"] == "Guess" and version["title_changed"] is None, "unknown, not compared"
    assert version["change"]["new_source_bytes"] == 3, "the submitted text's own size is not registry data"
    assert version["change"]["base_html_bytes"] is None and version["change"]["base_source_bytes"] is None
    repo.get_version.assert_not_called()


def test_resolve_artifact_returns_nothing_on_denial(unreadable):
    assert ap._resolve_artifact(ARTIFACT["id"], USER) == (None, None)


# ---------------------------------------------------------------------------
# a long body says how much is NOT shown — nothing else carries it
# ---------------------------------------------------------------------------


def test_a_truncated_body_reports_its_full_length(readable):
    long_body = "x" * (ap.preview_limits("comment")["body"] + 10)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": long_body}, USER
    )
    assert preview["body_truncated"] is True
    assert preview["body_total_chars"] == ap.preview_limits("comment")["body"] + 10
    short = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": "hi"}, USER
    )
    assert short["body_truncated"] is False and short["body_total_chars"] == 2
    none = ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"]}, USER)
    assert none["body_total_chars"] is None


# ---------------------------------------------------------------------------
# both providers put the raw arguments on the request frame
# ---------------------------------------------------------------------------


def test_native_gate_puts_the_arguments_on_the_request(tmp_path):
    from tests.test_chat_approval_gate import ApprovalGate, _mcp, _wait_for_request, _write_hook

    async def _run():
        emitted: list[dict] = []
        gate = ApprovalGate(emitted.append, _write_hook(tmp_path), timeout_seconds=5)
        task = asyncio.create_task(
            gate.check(_mcp("mcp__agnes__artifact_comment", {"artifact_id": "a1", "body": "Hi"}), None, {})
        )
        req = await _wait_for_request(emitted)
        assert req["arguments"] == {"artifact_id": "a1", "body": "Hi"}
        gate.resolve(req["request_id"], "deny")
        await task

    asyncio.run(_run())


def test_engine_provider_puts_the_arguments_on_the_request():
    from tests.test_kai_engine_provider import (
        FakeEngine,
        KaiEngineProvider,
        _gated_call_turn,
        _mint_factory,
        _send,
        _spawn,
    )

    async def _run():
        engine = FakeEngine()
        engine.turns = [
            _gated_call_turn(
                "call-a", "mcp__agnes__artifact_comment", {"artifact_id": "a1", "body": "Hi"}, asyncio.Event()
            )
        ]
        provider = KaiEngineProvider(base_url="http://engine:3000", mint=_mint_factory([]), transport=engine)
        handle = await _spawn(provider)
        await _send(handle, {"type": "user_msg", "text": "hi"})
        while True:
            frame = json.loads(await handle.stdout.readline())
            if frame.get("type") == "approval_request":
                break
        await handle.kill()
        assert frame["arguments"] == {"artifact_id": "a1", "body": "Hi"}

    asyncio.run(_run())


def test_pump_tells_the_engine_provider_apart_by_its_credentials_flag(tmp_path, readable, monkeypatch):
    """The kai engine names the host server ``host``; the manager passes
    ``engine=True`` exactly when the provider provides its own credentials —
    the same test ``_maybe_auto_allow`` uses for session grants."""
    from app.chat.manager import Surface
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle

    seen: list[bool] = []
    real = ap.attach_artifact_preview

    def _spy(frame, user, *, engine=False):
        seen.append(engine)
        return real(frame, user, engine=engine)

    monkeypatch.setattr(ap, "lookup_principal", lambda session, email: USER)
    monkeypatch.setattr(ap, "attach_artifact_preview", _spy)
    mgr = _manager(tmp_path)
    mgr._provider.provides_own_credentials = True

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(mgr, s.id, "u@x", ws)
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "approval_request",
                "request_id": "call-e",
                "tool": "mcp__host__artifact_comment",
                "command": "{}",
                "reason": "engine",
                "timeout_seconds": 300,
                "arguments": {"artifact_id": ARTIFACT["id"], "body": "Hello"},
            }
        )
        assert await _wait_until(lambda: bool(live.pending_approvals))
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass
        assert seen == [True]
        assert live.pending_approvals["call-e"]["preview"]["kind"] == "comment"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# review round: what is published, pinned heads, the reply's target thread
# ---------------------------------------------------------------------------


def test_html_with_markdown_source_previews_the_html_that_is_published(readable, monkeypatch):
    """`artifact_update(html=…, markdown_source=…)` publishes the HTML; the
    Markdown is kept alongside as source. Previewing the Markdown would show
    readers something they never get (review finding #1)."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 5, "html": "<h1>Published</h1>", "markdown_source": "# Source"},
        USER,
    )
    assert preview["body_format"] == "html" and preview["body"] == "<h1>Published</h1>"
    assert preview["markdown_source_provided"] is True
    assert preview["change"]["new_html_bytes"] == len("<h1>Published</h1>")
    assert preview["change"]["new_source_bytes"] == len("# Source")
    md_only = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "# Only"}, USER
    )
    assert md_only["body_format"] == "markdown" and md_only["markdown_source_provided"] is False


def test_a_pinned_head_is_reported_so_the_card_does_not_promise_a_replacement(monkeypatch):
    pinned = {**ARTIFACT, "head_mode": "pinned", "head_version": 3, "next_version": 6}
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(pinned))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "base_version": 3, "markdown": "x"}, USER
    )
    assert preview["version"] == 3 and preview["new_version"] == 6 and preview["head_pinned"] is True
    assert preview["base_stale"] is False
    latest = {**ARTIFACT, "head_mode": "latest"}
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(latest))
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x"}, USER
    )
    assert preview["head_pinned"] is False
    unreadable = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": "nope!", "markdown": "x"}, USER
    )
    assert unreadable["head_pinned"] is None


def test_a_reply_names_the_thread_it_answers(readable, monkeypatch):
    """A reply card must say WHICH comment: the thread's title, else the
    first words of its body — resolved by the server as the session's
    principal through the service's own visibility rule (review finding #3)."""
    seen: list[tuple] = []

    def _load(artifact, user, level, thread_id):
        seen.append((artifact["id"], user, level, thread_id))
        return {"id": thread_id, "title": None, "body": "The **total** for August looks off by a lot, see row 4 " * 3}

    monkeypatch.setattr(ap, "_load_thread", _load)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply",
        {"artifact_id": ARTIFACT["id"], "thread_id": "pct_1", "body": "Agreed."},
        USER,
    )
    assert seen == [(ARTIFACT["id"], USER, "read", "pct_1")]
    assert preview["thread_label"].startswith("The **total** for August looks off")
    assert len(preview["thread_label"]) <= ap.THREAD_LABEL_MAX_CHARS + 1
    assert preview["thread_label"].endswith("…")

    monkeypatch.setattr(ap, "_load_thread", lambda *a: {"id": "pct_2", "title": "Round 1", "body": "long"})
    titled = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply", {"artifact_id": ARTIFACT["id"], "thread_id": "pct_2", "body": "x"}, USER
    )
    assert titled["thread_label"] == "Round 1"

    monkeypatch.setattr(ap, "_load_thread", lambda *a: None)
    unknown = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply", {"artifact_id": ARTIFACT["id"], "thread_id": "pct_3", "body": "x"}, USER
    )
    assert unknown["thread_label"] is None and unknown["thread_id"] == "pct_3"


def test_the_thread_is_not_looked_up_for_an_unreadable_artifact(unreadable, monkeypatch):
    calls: list = []
    monkeypatch.setattr(ap, "_load_thread", lambda *a: calls.append(a) or {"id": "x", "title": "T"})
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply", {"artifact_id": ARTIFACT["id"], "thread_id": "pct_1"}, USER
    )
    assert calls == [] and preview["thread_label"] is None


def test_load_thread_goes_through_the_service_as_the_principal(monkeypatch):
    """The visibility rule is the service's (`get_comment` → 404 for a
    hidden thread), never a raw repository read."""
    svc = MagicMock()
    svc.get_comment.return_value = {"id": "pct_1", "title": "T", "body": "b"}
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    principal = _agent_principal(frozenset({ARTIFACT["id"]}))
    row = ap._load_thread(dict(ARTIFACT), principal, "read", "pct_1")
    assert row == {"id": "pct_1", "title": "T", "body": "b"}
    actor = svc.get_comment.call_args.kwargs["actor"]
    assert actor["principal"] is principal and actor["level"] == "read" and actor["id"] == USER["id"]
    assert svc.get_comment.call_args.kwargs == {"actor": actor, "artifact_id": ARTIFACT["id"], "thread_id": "pct_1"}

    svc.get_comment.side_effect = RuntimeError("hidden")
    assert ap._load_thread(dict(ARTIFACT), principal, "read", "pct_1") is None


# ---------------------------------------------------------------------------
# CI: the pump never pays the identity lookups for a non-artifact tool
# ---------------------------------------------------------------------------


def test_pump_skips_the_identity_lookups_for_non_artifact_tools(tmp_path, monkeypatch):
    """A Bash approval used to trigger a session + user lookup (two thread
    hops) before the card was registered — pure cost, and under CI load it
    pushed the registration past what waiting tests allow."""
    from app.chat.manager import Surface
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle

    calls: list = []
    monkeypatch.setattr(ap, "lookup_principal", lambda session, email: calls.append(email))
    mgr = _manager(tmp_path)

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(mgr, s.id, "u@x", ws)
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit(
            {
                "type": "approval_request",
                "request_id": "appr-b",
                "tool": "Bash",
                "command": "rm -rf build",
                "reason": "hook asked",
                "timeout_seconds": 300,
                "arguments": {"command": "rm -rf build"},
            }
        )
        assert await _wait_until(lambda: bool(live.pending_approvals))
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass
        card = live.pending_approvals["appr-b"]
        assert "arguments" not in card and "preview" not in card and card["reason"] == "hook asked"
        assert calls == [], "no identity lookup for a Bash approval"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# review round 2: live data, the design system, and an HTML-only head's size
# ---------------------------------------------------------------------------


def _head_row(**over):
    row = {"number": 5, "source_bytes": 1200, "html_bytes": 4000, "queries_key": None}
    row.update(over)
    return row


def _store_with(bundle: dict | None, *, raises: bool = False):
    store = MagicMock()
    if raises:
        store.get_bytes.side_effect = RuntimeError("store down")
    else:
        store.get_bytes.return_value = None if bundle is None else json.dumps(bundle).encode("utf-8")
    return store


def test_a_markdown_update_over_an_html_only_head_sizes_the_html_page(readable, monkeypatch):
    """An HTML-only version retains no source (``source_bytes`` 0), but the
    page is there: the card sizes what the write will STORE — the BUILT
    page (the builder's own output) and the retained source — against the
    head's stored bytes, so a 4 KB document is never called 0 B (review
    round 2, #3; round 9: the builder, not a count over the arguments)."""
    from src.artifacts.builder import build_from_markdown

    repo = MagicMock()
    repo.get_version.return_value = _head_row(source_bytes=0, html_bytes=4000, source_key=None)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "# x"}, USER
    )
    assert preview["change"] == {
        "new_html_bytes": len(build_from_markdown("# x", None).html.encode()),
        "new_source_bytes": 3,
        "base_html_bytes": 4000,
        "base_source_bytes": 0,
    }
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "base_version": 5, "html": "<p>x</p>"}, USER
    )
    assert preview["change"]["new_html_bytes"] == 8 and preview["change"]["new_source_bytes"] is None
    assert repo.get_version.call_count == 2, "one registry lookup per preview"


def test_a_version_without_queries_over_a_head_without_queries_says_nothing_about_live_data(readable, monkeypatch):
    repo = MagicMock()
    repo.get_version.return_value = _head_row(queries_key=None)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    svc = MagicMock(store=_store_with(None))
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "x"}, USER
    )
    assert preview["live_data"] is None and preview["design_system"] is None
    svc.store.get_bytes.assert_not_called()


def test_a_version_that_changes_live_data_says_which_queries_and_shows_their_sql(readable, monkeypatch):
    """`artifact_update(queries=[…])` replaces the version's bundle; the card
    must say what that does to live data — by query name, against the
    head's bundle — and show the SQL, bounded and said so, because the raw
    `command` is cut at 2 000 chars and hides it after a long document
    (review round 2, #1)."""
    repo = MagicMock()
    repo.get_version.return_value = _head_row(queries_key="artifacts/x/v5/queries.json")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    head_bundle = {
        "schema": 1,
        "queries": [
            {"name": "revenue", "sql": "SELECT 1", "max_rows": 10},
            {"name": "churn", "sql": "SELECT 2", "max_rows": 10},
            {"name": "gone", "sql": "SELECT 3", "max_rows": 10},
        ],
    }
    svc = MagicMock(store=_store_with(head_bundle))
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    long_sql = "SELECT " + "x" * (ap.QUERY_SQL_MAX_CHARS - 7)  # exactly the validator's cap: accepted, whole
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {
            "artifact_id": ARTIFACT["id"],
            "base_version": 5,
            "markdown": "x",
            "queries": [
                {"name": "revenue", "sql": "SELECT 1", "max_rows": 10},
                {"name": "churn", "sql": long_sql, "max_rows": 10},
                {"name": "new_one", "sql": "SELECT 9", "max_rows": 10},
                "not a query",
            ],
        },
        USER,
    )
    svc.store.get_bytes.assert_called_once_with("artifacts/x/v5/queries.json")
    ld = preview["live_data"]
    assert ld["comparable"] is True and ld["submitted"] == 3 and ld["current"] == 3
    assert ld["added"] == ["new_one"] and ld["removed"] == ["gone"]
    assert ld["changed"] == [{"name": "churn", "sql": True, "description": False, "max_rows": None}]
    assert [q["name"] for q in ld["queries"]] == ["revenue", "churn", "new_one"]
    assert ld["queries"][0] == {
        "name": "revenue",
        "sql": "SELECT 1",
        "sql_truncated": False,
        "max_rows": 10,
        "description": None,
    }
    assert len(ld["queries"][1]["sql"]) == ap.QUERY_SQL_MAX_CHARS and ld["queries"][1]["sql_truncated"] is False
    assert ld["queries_omitted"] == 0

    # `queries=[]` publishes a version WITHOUT live data: over a head that
    # has some, that is a removal and is said as one (an omitted bundle is
    # carried forward instead — see the inherited-bundle tests).
    removal = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "x", "queries": []},
        USER,
    )
    ld = removal["live_data"]
    assert ld["submitted"] == 0 and ld["current"] == 3 and ld["comparable"] is True
    assert ld["removed"] == ["churn", "gone", "revenue"] and ld["added"] == [] and ld["queries"] == []

    # More queries than the card lists: the rest is counted, never dropped silently.
    many = [{"name": f"q{i}", "sql": "SELECT 1"} for i in range(ap.LIVE_DATA_MAX_QUERIES + 4)]
    big = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x", "queries": many}, USER
    )
    assert len(big["live_data"]["queries"]) == ap.LIVE_DATA_MAX_QUERIES
    assert big["live_data"]["queries_omitted"] == 4 and big["live_data"]["submitted"] == len(many)


def test_live_data_that_cannot_be_compared_is_flagged_for_review(readable, monkeypatch):
    """No head bundle to compare against (the store fails, the JSON is
    unreadable, or the artifact cannot be opened): the card must not guess
    — it says the change cannot be checked and asks for a look."""
    repo = MagicMock()
    repo.get_version.return_value = _head_row(queries_key="artifacts/x/v5/queries.json")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("src.artifacts.service.service", lambda: MagicMock(store=_store_with(None, raises=True)))
    submitted = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "markdown": "x", "queries": [{"name": "a", "sql": "SELECT 1"}]},
        USER,
    )
    ld = submitted["live_data"]
    assert ld["comparable"] is False and ld["current"] is None and ld["submitted"] == 1
    assert ld["added"] == [] and ld["removed"] == [] and ld["changed"] == []
    assert ld["queries"] == [
        {"name": "a", "sql": "SELECT 1", "sql_truncated": False, "max_rows": None, "description": None}
    ]
    # A head that HAS a bundle we cannot read, and a submission without one:
    # that may be a removal, and must be said as unverifiable.
    omitted = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x"}, USER
    )
    assert omitted["live_data"] == {
        "submitted": 0,
        "current": None,
        "comparable": False,
        "added": [],
        "removed": [],
        "changed": [],
        "queries": [],
        "queries_omitted": 0,
        "invalid": [],
        "inherited_from": None,
    }
    # Unreadable JSON in the store reads as "unknown" too, never a crash.
    monkeypatch.setattr("src.artifacts.service.service", lambda: MagicMock(store=_store_with(None)))
    svc = MagicMock()
    svc.store.get_bytes.return_value = b"{not json"
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    assert (
        ap.build_artifact_preview(
            "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x"}, USER
        )["live_data"]["comparable"]
        is False
    )


def test_an_unreadable_artifact_still_shows_the_submitted_queries_but_nothing_from_the_registry(
    unreadable, monkeypatch
):
    repo = MagicMock()
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    svc = MagicMock()
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    with_queries = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "markdown": "x", "queries": [{"name": "a", "sql": "SELECT 1"}]},
        USER,
    )
    ld = with_queries["live_data"]
    assert ld["comparable"] is False and ld["current"] is None and ld["submitted"] == 1
    assert ld["queries"][0]["name"] == "a"
    without = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x"}, USER
    )
    assert without["live_data"] is None, "the registry contributes nothing for a denied artifact"
    assert without["design_system"] is None
    repo.get_version.assert_not_called()
    svc.store.get_bytes.assert_not_called()


def test_the_design_system_is_previewed_as_inherited_replaced_or_cleared(monkeypatch):
    branded = {**ARTIFACT, "design_system_ref": "ds_a@2"}
    base_ref = {"value": "ds_a@2"}
    design_systems = MagicMock()
    design_systems.get.side_effect = lambda ref: {"id": {"brand-b": "ds_b"}.get(ref, ref)}
    design_systems.get_version.return_value = {"number": 1}
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(branded))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})
    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: MagicMock(get_version=lambda *a: {**_head_row(), "design_system_ref": base_ref["value"]}),
    )
    monkeypatch.setattr("src.artifacts.service.service", lambda: MagicMock())
    monkeypatch.setattr(ap, "_design_systems", lambda: design_systems)

    def _card(args):
        return ap.build_artifact_preview(
            "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x", **args}, USER
        )

    def _preview(args):
        return _card(args)["design_system"]

    def ds(change, new, base="ds_a@2", current="ds_a@2", changed=True, verified=True):
        return {
            "change": change,
            "new": new,
            "base": base,
            "current": current,
            "changed": changed,
            "verified": verified,
        }

    assert _preview({}) == ds("inherited", "ds_a@2", changed=False)
    assert _preview({"design_system": "ds_b@1"}) == ds("replaced", "ds_b@1")
    assert _preview({"design_system": "brand-b@1"}) == ds("replaced", "ds_b@1"), "shown canonical"
    assert _preview({"design_system": "ds_a@2"}) == ds("replaced", "ds_a@2", changed=False)
    assert _preview({"clear_design_system": True}) == ds("cleared", None)
    assert _preview({"design_system": "   "}) == ds("replaced", None)
    both = _card({"design_system": "ds_b@1", "clear_design_system": True})
    assert both["design_system"] is None
    assert "send either design_system or clear_design_system, not both" in both["refusals"]

    monkeypatch.setattr(ap, "_design_systems", lambda: None)
    assert _preview({"design_system": "brand-b@1"}) == ds("replaced", "brand-b@1", verified=False)
    assert _preview({}) == ds("inherited", "ds_a@2", changed=False, verified=False)
    monkeypatch.setattr(ap, "_design_systems", lambda: design_systems)

    plain = {**ARTIFACT, "design_system_ref": None}
    base_ref["value"] = None
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(plain))
    assert _preview({}) is None, "no reference on any side: nothing to say"
    assert _preview({"design_system": "ds_b@1"}) == ds("replaced", "ds_b@1", base=None, current=None)

    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(branded))
    assert _preview({}) == ds("inherited", None, base=None), "an unbranded base drops the head's design system"

    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(plain))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: None)
    assert _preview({"design_system": "ds_b@1"}) == ds("replaced", "ds_b@1", base=None, current=None, changed=None)
    assert _preview({}) is None


def test_an_inherited_design_system_that_is_gone_is_a_refusal_on_the_card(monkeypatch):
    repo = MagicMock()
    repo.get.return_value = None
    monkeypatch.setattr(ap, "_design_systems", lambda: repo)
    gone = {"design_system_ref": "ds_a@2", "design_system_ref_state": "resolved"}
    view, refusals = ap._design_system({}, {"design_system_ref": "ds_a@2"}, gone)
    assert refusals and view["change"] == "inherited"
    assert ap._design_system({"clear_design_system": True}, None, gone)[1] == []
    unresolved = {"design_system_ref": "brand@1", "design_system_ref_state": "unresolved"}
    assert ap._design_system({}, None, unresolved)[1]


def test_an_unreadable_base_is_unverified_never_an_unbranded_one():
    view, refusals = ap._design_system({}, {"design_system_ref": "ds_a@1"}, None, base_read=False)
    assert refusals == []
    assert view["change"] == "inherited" and view["new"] is None and view["verified"] is False


def test_a_changed_row_limit_or_description_is_a_change_and_is_said_per_query(readable, monkeypatch):
    repo = MagicMock()
    repo.get_version.return_value = _head_row(queries_key="artifacts/x/v5/queries.json")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    head_bundle = {
        "schema": 1,
        "queries": [
            {"name": "revenue", "sql": "SELECT 1", "description": "Revenue by month", "max_rows": 10},
            {"name": "churn", "sql": "SELECT 2", "description": None},
            {"name": "same", "sql": "SELECT 3", "description": "d", "max_rows": 50},
        ],
    }
    monkeypatch.setattr("src.artifacts.service.service", lambda: MagicMock(store=_store_with(head_bundle)))
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {
            "artifact_id": ARTIFACT["id"],
            "markdown": "x",
            "queries": [
                {"name": "revenue", "sql": "SELECT 1", "description": "Revenue by month", "max_rows": 1000},
                {"name": "churn", "sql": "  SELECT 2\n", "description": "Now described"},
                {"name": "same", "sql": "SELECT 3", "description": "d", "max_rows": 50},
            ],
        },
        USER,
    )
    ld = preview["live_data"]
    assert ld["added"] == [] and ld["removed"] == []
    assert ld["changed"] == [
        {"name": "churn", "sql": False, "description": True, "max_rows": None},
        {"name": "revenue", "sql": False, "description": False, "max_rows": {"from": 10, "to": 1000}},
    ], "surrounding whitespace in sql and a max_rows omitted on both sides are not changes; a limit or text is"
    assert ld["queries"][1]["max_rows"] is None and ld["queries"][1]["description"] == "Now described"
    assert ld["queries"][1]["sql"] == "SELECT 2", "shown as it will be stored"


# ---------------------------------------------------------------------------
# review round 4: EVERY argument of a previewed tool is on the card
# ---------------------------------------------------------------------------


def _tool_parameters() -> dict[str, set[str]]:
    from app.api import mcp_http

    tools = {t.name: t for t in asyncio.run(mcp_http.mcp.list_tools())}
    return {name: set(tools[name].input_schema["properties"]) for name in ap._KINDS}


def test_every_parameter_of_each_previewed_tool_has_a_rendering():
    """The rule that ends the field-by-field review loop: the preview
    represents EVERY argument the tool accepts. `PREVIEWED_ARGUMENTS` is the
    list of the ones the card has a readable rendering for, and it must equal
    the tool's own input schema — a parameter added to the tool later fails
    here until someone decides how the card shows it (a renderer, or an
    explicit entry in the generic "Also sets" set)."""
    for tool_name, kind in ap._KINDS.items():
        params = _tool_parameters()[tool_name]
        known = ap.PREVIEWED_ARGUMENTS[kind] | ap.GENERIC_ARGUMENTS[kind]
        assert params == known, (
            f"{tool_name}: parameters {sorted(params ^ known)} are not accounted for on the approval card — "
            "give each a rendering in build_artifact_preview + approval_preview.js (PREVIEWED_ARGUMENTS) "
            "or list it in GENERIC_ARGUMENTS to show it as 'Also sets <name>: <value>'"
        )
        assert not (ap.PREVIEWED_ARGUMENTS[kind] & ap.GENERIC_ARGUMENTS[kind])


_SAMPLES = {
    "artifact_id": ARTIFACT["id"],
    "body": "BODY-sample text",
    "quote": "QUOTE-sample",
    "version": 5,
    "title": "TITLE-sample",
    "prefix": "PREFIX-sample",
    "suffix": "SUFFIX-sample",
    "thread_id": "pct_THREAD-sample",
    "base_version": 5,
    "html": "<h1>HTML-sample</h1>",
    "markdown": None,
    "markdown_source": "# SOURCE-sample",
    "note": "NOTE-sample",
    "design_system": "acme@DS-sample",
    "queries": [{"name": "q_sample", "sql": "SELECT 'SQL-sample'"}],
    "summary": "SUMMARY-sample",
    "keywords": ["keyword-sample", "second"],
    "require_head": True,
}


@pytest.mark.parametrize("tool_name", sorted(ap._KINDS))
def test_every_argument_value_reaches_the_preview(tool_name, readable, monkeypatch):
    """Runtime half of the rule: with every parameter set, each value is
    somewhere in the preview (a known field or the generic `extra` list),
    and an argument the card does not know at all is still listed."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: _head_row()))
    monkeypatch.setattr("src.artifacts.service.service", lambda: MagicMock(store=_store_with(None)))
    monkeypatch.setattr(ap, "_load_thread", lambda *a: None)
    params = _tool_parameters()[tool_name]
    args = {name: _SAMPLES[name] for name in params if _SAMPLES.get(name) is not None}
    args["future_flag"] = {"deep": ["x" * 10]}
    preview = ap.build_artifact_preview(f"mcp__agnes__{tool_name}", args, USER)
    blob = json.dumps(preview)
    for name, value in args.items():
        if name == "artifact_id":
            continue  # resolved to the title and link, never echoed
        if name in {i["name"] for i in preview["ignored"]}:
            continue  # dropped by the write and SAID so (e.g. a passage comment's title)
        needle = value if isinstance(value, str) else json.dumps(value)
        if name == "queries":
            needle = "SQL-sample"
        elif name == "future_flag":
            needle = "xxxxxxxxxx"  # the generic line holds it as JSON text (asserted whole below)
        assert needle in blob, f"{tool_name}: argument {name!r} is not represented on the card"
    assert preview["extra"] == [{"name": "future_flag", "value": '{"deep": ["xxxxxxxxxx"]}', "truncated": False}]


def test_markdown_source_beside_html_is_shown_as_its_own_block(readable, monkeypatch):
    """The retained source is what Markdown export returns verbatim; a
    boolean "source kept" let an approver publish text they never saw
    (review round 4). Shown bounded, with its own truncation notice; absent
    when it is the body itself."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    long_source = "# S\n" + "s" * ap.PREVIEW_TEXT_MAX_CHARS
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "html": "<h1>Approved</h1>", "markdown_source": long_source},
        USER,
    )
    assert preview["markdown_source"] == long_source[: ap.PREVIEW_TEXT_MAX_CHARS]
    assert preview["markdown_source_truncated"] is True
    assert preview["markdown_source_total_chars"] == len(long_source)
    assert preview["markdown_source_provided"] is True
    same = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "markdown": "# M", "markdown_source": "# M"},
        USER,
    )
    assert same["markdown_source"] is None and same["markdown_source_provided"] is False
    none = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "html": "<p>"}, USER
    )
    assert none["markdown_source"] is None and none["markdown_source_truncated"] is False


def test_summary_and_keywords_are_on_the_card_bounded_and_said_when_cut(readable, monkeypatch):
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {
            "artifact_id": ARTIFACT["id"],
            "markdown": "x" * 3000,
            "summary": "s" * (ap.preview_limits("version")["summary"] + 5),
            "keywords": [f"k{i}" for i in range(ap.preview_limits("version")["keywords"] + 3)] + [7, "", "  padded  "],
        },
        USER,
    )
    assert len(preview["summary"]) == ap.preview_limits("version")["summary"] and preview["summary_truncated"] is True
    assert preview["keywords"] == [f"k{i}" for i in range(ap.preview_limits("version")["keywords"])]
    assert preview["keywords_omitted"] == 4, (
        "the three past the cap and 'padded'; a non-string and an empty one are dropped"
    )
    plain = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "markdown": "x", "summary": "Short.", "keywords": ["a", "b"]},
        USER,
    )
    assert plain["summary"] == "Short." and plain["summary_truncated"] is False
    assert plain["keywords"] == ["a", "b"] and plain["keywords_omitted"] == 0
    none = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x"}, USER
    )
    assert none["summary"] is None and none["keywords"] == []


def test_a_passage_comments_context_and_an_unknown_argument_are_shown(readable):
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {
            "artifact_id": ARTIFACT["id"],
            "body": "b",
            "quote": "q",
            "prefix": "before ",
            "suffix": " after",
            "mystery": "x" * 600,
            "empty": None,
        },
        USER,
    )
    assert preview["quote_prefix"] == "before " and preview["quote_suffix"] == " after"
    assert preview["extra"] == [{"name": "mystery", "value": "x" * ap.EXTRA_VALUE_MAX_CHARS, "truncated": True}]
    assert preview["ignored"] == []


# ---------------------------------------------------------------------------
# review round 5: the EFFECTIVE payload, the server's own limits
# ---------------------------------------------------------------------------


def test_preview_limits_are_the_servers_own_validation_limits():
    """No preview bound is a number of its own: each is the constant (or
    the pydantic ``max_length``) the write route validates with, so the card
    can never cut what the run accepts nor promise what it refuses."""
    from app.api.artifact_comments import _MAX_BODY_CHARS, CommentCreate, ReplyCreate
    from app.api.artifacts import VersionSubmit
    from src.artifacts.queries import MAX_SQL_CHARS
    from src.artifacts.selectors import MAX_BODY_CHARS, MAX_CONTEXT_CHARS, MAX_QUOTE_CHARS
    from src.artifacts.summaries import MAX_KEYWORD_CHARS, MAX_KEYWORDS, MAX_SUMMARY_CHARS

    def max_len(model, field):
        return next(m.max_length for m in model.model_fields[field].metadata if hasattr(m, "max_length"))

    assert ap.preview_limits("comment") == {
        "body": _MAX_BODY_CHARS,
        "title": max_len(CommentCreate, "title"),
        "quote": MAX_QUOTE_CHARS,
        "context": MAX_CONTEXT_CHARS,
    }
    assert ap.preview_limits("reply") == {"body": max_len(ReplyCreate, "body")}
    assert ap.preview_limits("reply")["body"] == MAX_BODY_CHARS
    assert ap.preview_limits("version") == {
        "body": ap.PREVIEW_TEXT_MAX_CHARS,
        "markdown_source": ap.PREVIEW_TEXT_MAX_CHARS,
        "title": max_len(VersionSubmit, "title"),
        "note": max_len(VersionSubmit, "note"),
        "summary": MAX_SUMMARY_CHARS,
        "keywords": MAX_KEYWORDS,
        "keyword": MAX_KEYWORD_CHARS,
        "sql": MAX_SQL_CHARS,
    }
    assert ap.QUERY_SQL_MAX_CHARS == MAX_SQL_CHARS


def test_passage_context_is_shown_whole_up_to_the_selectors_own_limit(readable):
    from src.artifacts.selectors import MAX_CONTEXT_CHARS

    assert MAX_CONTEXT_CHARS == 512
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "b", "quote": "q", "prefix": "p" * 512, "suffix": "s" * 513},
        USER,
    )
    assert preview["quote_prefix"] == "p" * 512, "all 512 the selector accepts, not 500"
    assert preview["quote_suffix"] == "s" * 512 and preview["quote_suffix_truncated"] is True
    assert preview["quote_prefix_truncated"] is False


def test_the_card_previews_the_effective_payload_not_the_raw_arguments(readable, monkeypatch):
    """The MCP tool transforms its arguments before the write — the payload
    builder drops `markdown_source` for a Markdown update — so a card built
    from the raw arguments promised an export that never publishes (review
    round 5). The preview is built from the very function the tool uses,
    and a dropped argument is said as ignored, never shown as published."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    dropped = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "markdown": "# Public", "markdown_source": "# Private", "base_version": 1},
        USER,
    )
    assert dropped["body"] == "# Public" and dropped["body_format"] == "markdown"
    assert dropped["markdown_source"] is None and dropped["markdown_source_provided"] is False
    assert dropped["ignored"] == [{"name": "markdown_source", "reason": "not used for a Markdown version"}]
    kept = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "html": "<p>x</p>", "markdown_source": "# Private", "base_version": 1},
        USER,
    )
    assert kept["markdown_source"] == "# Private" and kept["ignored"] == []
    # The comment tool sends prefix/suffix only inside a selector: without a
    # quote they never reach the server, and the card says so.
    orphan = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "b", "prefix": "before", "suffix": ""},
        USER,
    )
    assert orphan["quote_prefix"] is None and orphan["quote_suffix"] is None
    assert orphan["ignored"] == [{"name": "prefix", "reason": "no quote to anchor to"}]


def test_the_preview_uses_the_tools_own_payload_builders(monkeypatch, readable):
    """Pinned to the functions, not re-implemented: the builders in
    `app/api/mcp/foundation_tools.py` are what the tools call."""
    from app.api.mcp import foundation_tools as ft

    calls: list = []
    real = ft._artifact_content_payload
    monkeypatch.setattr(ft, "_artifact_content_payload", lambda *a: calls.append(("content", a)) or real(*a))
    real_c = ft._artifact_comment_payload
    monkeypatch.setattr(ft, "_artifact_comment_payload", lambda **k: calls.append(("comment", k)) or real_c(**k))
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    ap.build_artifact_preview("mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "m"}, USER)
    ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": "b"}, USER)
    assert [c[0] for c in calls] == ["content", "comment"]
    assert calls[0][1] == (None, "m", None)
    assert calls[1][1] == {"body": "b", "quote": None, "version": None, "title": None, "prefix": "", "suffix": ""}


# ---------------------------------------------------------------------------
# review round 6: the retained export is always shown; a refused write is said
# ---------------------------------------------------------------------------


def test_markdown_source_equal_to_the_page_is_still_shown(readable, monkeypatch):
    """The service saves any non-empty `markdown_source` beside HTML as
    `source.md` — equality with the page does not stop that — so the card
    shows the block whenever the effective payload carries one; equality
    only changes the label (review round 6)."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    same = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 1, "html": "Report", "markdown_source": "Report"},
        USER,
    )
    assert same["markdown_source"] == "Report" and same["markdown_source_provided"] is True
    assert same["markdown_source_same_as_page"] is True
    other = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 1, "html": "<p>x</p>", "markdown_source": "# x"},
        USER,
    )
    assert other["markdown_source"] == "# x" and other["markdown_source_same_as_page"] is False
    blank = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 1, "html": "<p>x</p>", "markdown_source": "   "},
        USER,
    )
    assert blank["markdown_source"] is None and blank["markdown_source_provided"] is False, (
        "a blank source is not retained by the service (`_build` strips it)"
    )


def test_a_write_the_server_would_refuse_is_said_plainly(readable, monkeypatch):
    """The card runs the server's own validators on the effective payload
    (the pydantic request models, `parse_selector`, `validate_body`, the
    summary normaliser): when the write would be refused, the card says so
    in plain words instead of presenting truncated input as complete."""
    from src.artifacts.selectors import MAX_BODY_CHARS, MAX_CONTEXT_CHARS, MAX_QUOTE_CHARS

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    limits = ap.preview_limits("comment")

    def comment(**args):
        return ap.build_artifact_preview("mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], **args}, USER)

    context = comment(body="b", quote="q", version=1, prefix="p" * (MAX_CONTEXT_CHARS + 1))
    assert context["refusals"] == [f"the text around the quote is longer than {MAX_CONTEXT_CHARS} characters"]
    assert context["quote_prefix_truncated"] is True
    quote = comment(body="b", quote="q" * (MAX_QUOTE_CHARS + 1), version=1)
    assert quote["refusals"] == [f"the quoted passage is longer than {MAX_QUOTE_CHARS} characters"]
    passage_body = comment(body="b" * (MAX_BODY_CHARS + 1), quote="q", version=1)
    assert passage_body["refusals"] == [f"a passage comment is longer than {MAX_BODY_CHARS} characters"]
    assert comment(body="b", quote="q")["refusals"] == ["a passage comment needs the version it quotes"]
    title = comment(body="b", title="t" * (limits["title"] + 1))
    assert title["refusals"] == [f"the title is longer than {limits['title']} characters"]
    body = comment(body="b" * (limits["body"] + 1))
    assert body["refusals"] == [f"the comment is longer than {limits['body']} characters"]
    assert comment(body="fine", quote="q", version=1, prefix="p" * MAX_CONTEXT_CHARS)["refusals"] == []
    assert comment(body="   ")["refusals"] == ["a document comment needs a non-empty Markdown body"]

    reply = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply",
        {"artifact_id": ARTIFACT["id"], "thread_id": "t", "body": "r" * (MAX_BODY_CHARS + 1)},
        USER,
    )
    assert reply["refusals"] == [f"the reply is longer than {MAX_BODY_CHARS} characters"]
    empty_reply = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply", {"artifact_id": ARTIFACT["id"], "thread_id": "t", "body": " "}, USER
    )
    assert empty_reply["refusals"] == ["the reply is empty"]

    vlimits = ap.preview_limits("version")

    def version(**args):
        return ap.build_artifact_preview("mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], **args}, USER)

    note = version(base_version=1, markdown="m", note="n" * (vlimits["note"] + 1))
    assert note["refusals"] == [f"the note is longer than {vlimits['note']} characters"]
    assert note["note_truncated"] is True and len(note["note"]) == vlimits["note"]
    summary = version(base_version=1, markdown="m", summary="s" * (vlimits["summary"] + 1))
    assert summary["refusals"] == [f"the summary is over {vlimits['summary']} characters"]
    keywords = version(base_version=1, markdown="m", keywords=[f"k{i}" for i in range(vlimits["keywords"] + 1)])
    assert keywords["refusals"] == [f"at most {vlimits['keywords']} keywords per version"]
    assert version(markdown="m")["refusals"] == ["base_version is missing"]
    assert version(base_version=1, html="<p>", markdown="m")["refusals"] == ["send exactly one of html or markdown"]
    assert version(base_version=1)["refusals"] == ["send exactly one of html or markdown"]
    assert version(base_version=1, markdown="m", note="ok", summary="ok", keywords=["a"])["refusals"] == []


def test_refusals_come_from_the_servers_own_validators(readable, monkeypatch):
    """Not a re-implementation: the selector parser the SERVICE's write path
    calls (`src.artifacts.service.parse_selector`, through its dry run) is
    the one that decides."""
    import src.artifacts.service as service_module

    def _refuse(data):
        raise ValueError("selector refused by the real parser")

    monkeypatch.setattr(service_module, "parse_selector", _refuse)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "b", "quote": "q", "version": 1},
        USER,
    )
    assert preview["refusals"] == ["selector refused by the real parser"]


# ---------------------------------------------------------------------------
# review round 7: the service's OWN dry run; the published query form
# ---------------------------------------------------------------------------


def test_a_multibyte_comment_over_the_services_byte_cap_is_refused(readable, monkeypatch):
    """The route caps characters, the service caps UTF-8 BYTES
    (`_check_document_body`): 70 000 emoji are 280 000 bytes. The preview
    runs the service's own side-effect-free dry run, so the card refuses
    exactly what the write would (review round 7)."""
    from src.artifacts.service import MAX_DOCUMENT_COMMENT_BYTES

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    emoji = "\U0001f600" * 70_000
    assert len(emoji) < ap.preview_limits("comment")["body"] < len(emoji.encode("utf-8"))
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": emoji}, USER
    )
    assert preview["refusals"] == [f"the comment is over {MAX_DOCUMENT_COMMENT_BYTES // 1024} KB"]
    assert preview["body_truncated"] is False, "shown whole — and refused, never presented as postable"
    nul = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": "a\x00b"}, USER
    )
    assert nul["refusals"] == ["the comment must not contain NUL characters"]


def test_refusals_are_the_services_own_dry_run_shared_with_the_write_path(readable, monkeypatch):
    """One validator, two callers: `ArtifactsService.validate_*_input` is
    what `create_comment` / `reply` / `submit_version` run first, and what
    the preview runs — so the two cannot drift."""
    import inspect

    from src.artifacts.errors import InvalidContent
    from src.artifacts.service import ArtifactsService

    assert "self.validate_comment_input(" in inspect.getsource(ArtifactsService.create_comment)
    assert "self.validate_reply_input(" in inspect.getsource(ArtifactsService.reply)
    assert "self.validate_version_input(" in inspect.getsource(ArtifactsService.submit_version)

    def _no(**kwargs):
        raise InvalidContent("the dry run says no")

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: None))
    monkeypatch.setattr(ArtifactsService, "validate_comment_input", staticmethod(_no))
    monkeypatch.setattr(ArtifactsService, "validate_reply_input", staticmethod(_no))
    monkeypatch.setattr(ArtifactsService, "validate_version_input", staticmethod(_no))
    assert ap.build_artifact_preview(
        "mcp__agnes__artifact_comment", {"artifact_id": ARTIFACT["id"], "body": "b"}, USER
    )["refusals"] == ["the dry run says no"]
    assert ap.build_artifact_preview(
        "mcp__agnes__artifact_comment_reply", {"artifact_id": ARTIFACT["id"], "thread_id": "t", "body": "b"}, USER
    )["refusals"] == ["the dry run says no"]
    assert ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "base_version": 1, "markdown": "m"}, USER
    )["refusals"] == ["the dry run says no"]


def test_the_service_dry_run_refuses_what_the_write_refuses():
    from src.artifacts.errors import InvalidContent, TooLarge
    from src.artifacts.queries import InvalidQueries
    from src.artifacts.service import ArtifactsService

    with pytest.raises(TooLarge):
        ArtifactsService.validate_comment_input(
            body="\U0001f600" * 70_000, selector=None, version_number=None, title=None
        )
    with pytest.raises(InvalidContent):
        ArtifactsService.validate_comment_input(body="b", selector={"exact": "q"}, version_number=None, title=None)
    with pytest.raises(InvalidContent):
        ArtifactsService.validate_comment_input(
            body="b", selector={"exact": "q", "prefix": "p" * 513}, version_number=1, title=None
        )
    ArtifactsService.validate_comment_input(body="b", selector={"exact": "q"}, version_number=1, title=None)
    with pytest.raises(InvalidContent):
        ArtifactsService.validate_reply_input(body=" ")
    with pytest.raises(InvalidContent):
        ArtifactsService.validate_version_input(
            title="t", note="n" * 501, summary=None, keywords=None, content={"markdown": "m"}, media=None
        )
    with pytest.raises(InvalidContent):
        ArtifactsService.validate_version_input(
            title="t", note=None, summary=None, keywords=None, content={"html": "h", "markdown": "m"}, media=None
        )
    checked = ArtifactsService.validate_version_input(
        title=None, note=None, summary=" S ", keywords=["B", "b"], content={"markdown": "m"}, media=None
    )
    assert {k: checked[k] for k in ("summary", "keywords", "queries")} == {
        "summary": "S",
        "keywords": ["b"],
        "queries": None,
    }
    assert checked["built"][0].source_type == "markdown" and checked["built"][1] == b"m"
    from src.artifacts.errors import BaseNotHead

    with pytest.raises(BaseNotHead):
        ArtifactsService.validate_version_input(
            title=None,
            note=None,
            summary=None,
            keywords=None,
            content={"markdown": "m"},
            require_head=True,
            base_version=1,
            latest_version=2,
            media=None,
        )
    ArtifactsService.validate_version_input(
        title=None,
        note=None,
        summary=None,
        keywords=None,
        content={"markdown": "m"},
        base_version=1,
        latest_version=2,
        media=None,
    )
    with pytest.raises(InvalidQueries):
        ArtifactsService.validate_version_input(
            title=None,
            note=None,
            summary=None,
            keywords=None,
            content={"markdown": "m"},
            queries=[{"name": "bad", "sql": "SELECT * FROM read_csv('x')"}],
            media=None,
        )


def test_query_bundles_are_compared_in_their_published_form(readable, monkeypatch):
    """`_shape` keeps `description: ''` distinct from an absent one, so the
    preview compares exactly what `_shape` produces on both sides (the
    published form), with no normalisation of its own; a submitted query
    `_shape` refuses is listed as invalid and refuses the write."""
    repo = MagicMock()
    repo.get_version.return_value = _head_row(queries_key="artifacts/x/v5/queries.json")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    head_bundle = {
        "schema": 1,
        "queries": [{"name": "revenue", "sql": "SELECT 1", "description": None, "max_rows": 10}],
    }
    monkeypatch.setattr("src.artifacts.service.service", lambda: MagicMock(store=_store_with(head_bundle)))
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {
            "artifact_id": ARTIFACT["id"],
            "base_version": 5,
            "markdown": "x",
            "queries": [
                {"name": "revenue", "sql": "SELECT 1", "description": "", "max_rows": 10},
                {"name": "bad", "sql": "x" * (ap.QUERY_SQL_MAX_CHARS + 1)},
                {"name": "Bad-Name", "sql": "SELECT 2"},
            ],
        },
        USER,
    )
    ld = preview["live_data"]
    assert ld["changed"] == [{"name": "revenue", "sql": False, "description": True, "max_rows": None}]
    assert [q["name"] for q in ld["queries"]] == ["revenue"] and ld["queries"][0]["description"] == ""
    assert ld["invalid"] == [
        {"name": "bad", "error": f"sql is longer than {ap.QUERY_SQL_MAX_CHARS} characters"},
        {"name": "Bad-Name", "error": "name must match ^[a-z][a-z0-9_]{0,63}$"},
    ]
    assert ld["submitted"] == 1
    assert preview["refusals"] == [
        f"live-data query bad: sql is longer than {ap.QUERY_SQL_MAX_CHARS} characters",
        "live-data query Bad-Name: name must match ^[a-z][a-z0-9_]{0,63}$",
    ]


# ---------------------------------------------------------------------------
# review round 8: the FULL bundle validation, and NORMALISED values on the card
# ---------------------------------------------------------------------------


def test_disallowed_sql_and_an_oversized_bundle_are_refused_on_the_card(readable, monkeypatch):
    """`validate_manifest` — structure AND the SQL rules AND the remote-table
    rule — is what the write runs, through the shared dry run; the card
    refuses exactly the same, and a bundle-wide refusal (over 50 queries)
    is said, never swallowed."""
    from src.artifacts.queries import MAX_QUERIES

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: _head_row()))

    def version(queries):
        return ap.build_artifact_preview(
            "mcp__agnes__artifact_update",
            {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "m", "queries": queries},
            USER,
        )

    bad_sql = version([{"name": "files", "sql": "SELECT * FROM read_csv('x.csv')"}])
    assert len(bad_sql["refusals"]) == 1 and bad_sql["refusals"][0].startswith("live-data query files: ")
    assert "not allowed" in bad_sql["refusals"][0], "the query route's own guard message, verbatim"
    attach = version([{"name": "att", "sql": "SELECT 1; ATTACH 'x'"}])
    assert len(attach["refusals"]) == 1 and attach["refusals"][0].startswith("live-data query att: ")
    too_many = version([{"name": f"q{i}", "sql": "SELECT 1"} for i in range(MAX_QUERIES + 1)])
    assert too_many["refusals"] == [f"an artifact may declare at most {MAX_QUERIES} queries ({MAX_QUERIES + 1} given)"]
    assert too_many["live_data"] is None or too_many["live_data"]["submitted"] == 0
    assert version([{"name": "ok", "sql": "SELECT 1"}])["refusals"] == []


def test_the_catalog_failing_is_said_not_swallowed(readable, monkeypatch):
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: _head_row()))

    def _down():
        raise RuntimeError("registry down")

    monkeypatch.setattr("src.repositories.table_registry_repo", _down)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {
            "artifact_id": ARTIFACT["id"],
            "base_version": 5,
            "markdown": "m",
            "queries": [{"name": "a", "sql": "SELECT 1"}],
        },
        USER,
    )
    assert preview["refusals"] == ["the write could not be checked against the catalog — review it before allowing"]


def test_the_card_shows_the_normalised_values_the_write_stores(readable, monkeypatch):
    """Case-variant keywords are de-duplicated and lower-cased, a summary is
    trimmed, a comment title's whitespace is collapsed, a selector is
    stored with its context — by the service; the card shows THAT, from
    the dry run's result, never the raw input (review round 8)."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: _head_row()))
    version = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {
            "artifact_id": ARTIFACT["id"],
            "base_version": 5,
            "markdown": "m",
            "summary": "  Two   sentences. ",
            "keywords": ["Budget", "budget", " Q3 "],
            "queries": [{"name": "a", "sql": "  SELECT 1 ", "description": "", "max_rows": 7}],
        },
        USER,
    )
    assert version["refusals"] == []
    assert version["summary"] == "Two   sentences." and version["keywords"] == ["budget", "q3"]
    assert version["live_data"]["queries"] == [
        {"name": "a", "sql": "SELECT 1", "sql_truncated": False, "max_rows": 7, "description": ""}
    ]
    comment = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "b", "title": "  Round   1 "},
        USER,
    )
    assert comment["refusals"] == [] and comment["title"] == "Round 1"
    passage = ap.build_artifact_preview(
        "mcp__agnes__artifact_comment",
        {"artifact_id": ARTIFACT["id"], "body": "b", "quote": "q", "version": 1, "prefix": "p"},
        USER,
    )
    assert passage["quote"] == "q" and passage["quote_prefix"] == "p" and passage["quote_suffix"] is None
    # Refused input is shown raw (with the refusal), never as if stored.
    refused = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "m", "keywords": ["Budget", 7]},
        USER,
    )
    assert refused["refusals"] == ["keywords: Input should be a valid string"], "the route's model refuses first"
    assert refused["keywords"] == ["Budget"], "raw, as given — and refused"


# ---------------------------------------------------------------------------
# #3020 folded in: require_head and the inherited bundle
# ---------------------------------------------------------------------------


def test_require_head_refuses_a_stale_base_on_the_card(readable, monkeypatch):
    """`require_head=True` makes the write refuse a base that is no longer
    the latest (`409 base_not_head`); the dry run checks it against the
    newest version the registry knows, so the card says so BEFORE the
    approval — and says the rule is on when the base is current."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: _head_row()))
    svc = MagicMock()
    svc._latest_version_number.return_value = 5
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)

    def version(**args):
        return ap.build_artifact_preview(
            "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "m", **args}, USER
        )

    stale = version(base_version=3, require_head=True)
    assert stale["require_head"] is True
    assert stale["refusals"] == ["base_version v3 is no longer the latest: v5 was published meanwhile"]
    svc._latest_version_number.assert_called_with(ARTIFACT["id"])
    assert version(base_version=5, require_head=True)["refusals"] == []
    assert version(base_version=3)["require_head"] is True and version(base_version=3)["refusals"] == stale["refusals"]
    assert version(base_version=3, require_head=False)["refusals"] == []
    assert version(base_version=3, require_head=False)["require_head"] is False
    # The newest version was DELETED (v5 gone, v4 the newest live row while
    # `next_version` stays 6): the service's own live-or-reserved number
    # decides, so a publish from v4 is NOT refused (review round 9).
    svc._latest_version_number.return_value = 4
    assert version(base_version=4, require_head=True)["refusals"] == []
    assert version(base_version=3, require_head=True)["refusals"] == [
        "base_version v3 is no longer the latest: v4 was published meanwhile"
    ]
    svc._latest_version_number.side_effect = RuntimeError("down")
    assert version(base_version=3, require_head=True)["refusals"] == [], "unknown: left to the write's own check"


def test_an_omitted_bundle_shows_the_base_versions_queries_carried_forward(readable, monkeypatch):
    """Since #3020 a version published WITHOUT `queries` carries its base
    version's bundle forward. The card shows THAT bundle (through the
    service's own `_inherited_queries`), never "no live data"; a base whose
    bundle the service would refuse to inherit is a refusal on the card."""
    from src.artifacts.errors import ArtifactError
    from src.artifacts.queries import Manifest, Query

    repo = MagicMock()
    repo.get_version.return_value = _head_row(queries_key="artifacts/x/v5/queries.json")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    bundle = Manifest(queries=(Query(name="revenue", sql="SELECT 1", description=None, max_rows=10),))
    svc = MagicMock(store=_store_with({"schema": 1, "queries": [q.as_dict() for q in bundle.queries]}))
    svc._inherited_queries.return_value = bundle
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    preview = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "m"}, USER
    )
    svc._inherited_queries.assert_called_once_with(repo.get_version.return_value)
    ld = preview["live_data"]
    assert ld["inherited_from"] == 5 and ld["submitted"] == 1 and ld["comparable"] is True
    assert ld["added"] == [] and ld["removed"] == [] and ld["changed"] == []
    assert ld["queries"][0]["name"] == "revenue" and preview["refusals"] == []

    svc._inherited_queries.side_effect = ArtifactError(
        "invalid_queries", 422, "v5's queries.json is recorded but declares no queries"
    )
    refused = ap.build_artifact_preview(
        "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "m"}, USER
    )
    assert refused["refusals"] == ["v5's queries.json is recorded but declares no queries"]
    assert refused["live_data"]["inherited_from"] is None

    # An explicit bundle is never "inherited"; `[]` removes the queries.
    svc._inherited_queries.side_effect = None
    svc._inherited_queries.reset_mock()
    explicit = ap.build_artifact_preview(
        "mcp__agnes__artifact_update",
        {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "m", "queries": []},
        USER,
    )
    svc._inherited_queries.assert_not_called()
    assert explicit["live_data"]["inherited_from"] is None and explicit["live_data"]["removed"] == ["revenue"]


def test_the_title_is_the_builders_cleaned_one_and_the_rename_verdict_is_the_writes(readable, monkeypatch):
    """The builder collapses a title's whitespace (`_clean`) before storing
    it on the version, and the write renames the artifact to `title.strip()`
    — so `"  Infra cost review — September  "` renames nothing. The card
    shows the cleaned title and judges the rename by the write's rule,
    never a raw comparison (review round 9)."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: _head_row()))

    def version(title):
        return ap.build_artifact_preview(
            "mcp__agnes__artifact_update",
            {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "m", "title": title},
            USER,
        )

    same = version("  Infra cost review — September  ")
    assert same["title"] == "Infra cost review — September" and same["title_changed"] is False
    spaced = version("Infra   cost review — October")
    assert spaced["title"] == "Infra cost review — October" and spaced["title_changed"] is True
    assert version("   ")["title"] is None, "blank: no new title given"
    refused = version("t" * 501)
    assert refused["refusals"] == ["the title is longer than 500 characters"]
    assert refused["title"] == "t" * 500 and refused["title_truncated"] is True and refused["title_changed"] is None


def test_a_blank_or_unknown_design_system_is_refused_on_the_card(readable, monkeypatch):
    """The design-system rule is the write's own (`_check_design_system_ref`
    against the same repository), run in the shared dry run: a blank or
    malformed reference is refused by shape, an unknown one by lookup."""
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: MagicMock(get_version=lambda *a: _head_row()))
    repo = MagicMock()
    repo.get.side_effect = lambda ref: {"id": "ds1"} if ref == "acme" else None
    repo.get_version.side_effect = lambda ds_id, n: {"number": n} if n == 2 else None
    svc = MagicMock(design_systems=repo)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)

    def version(ref):
        return ap.build_artifact_preview(
            "mcp__agnes__artifact_update",
            {"artifact_id": ARTIFACT["id"], "base_version": 5, "markdown": "m", "design_system": ref},
            USER,
        )["refusals"]

    assert version("acme@2") == []
    assert version("") == ["'' is not a '<design-system>@<version>' reference"]
    assert version("acme") == ["'acme' is not a '<design-system>@<version>' reference"]
    assert version("nope@1") == ["no such design system: nope"]
    assert version("acme@9") == ["acme@9 has no version 9"]


def test_the_writing_style_is_previewed_as_inherited_replaced_or_cleared(monkeypatch):
    from tests.content_systems.style_fixtures import install_fake_styles

    install_fake_styles(monkeypatch)
    styled = {**ARTIFACT, "writing_style_ref": "agnes/plain@1"}
    monkeypatch.setattr(access, "resolve_agent_artifact", lambda ref: dict(styled))
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "hub.example.com"})
    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: MagicMock(get_version=lambda *a: {**_head_row(), "writing_style_ref": "agnes/plain@1"}),
    )
    monkeypatch.setattr("src.artifacts.service.service", lambda: MagicMock())

    def _card(args):
        return ap.build_artifact_preview(
            "mcp__agnes__artifact_update", {"artifact_id": ARTIFACT["id"], "markdown": "x", **args}, USER
        )

    inherited = _card({})["writing_style"]
    assert inherited["change"] == "inherited" and inherited["new"] == "agnes/plain@1"
    assert inherited["changed"] is False
    replaced = _card({"writing_style": "agnes/terse@1"})["writing_style"]
    assert replaced["change"] == "replaced" and replaced["new"] == "agnes/terse@1" and replaced["changed"] is True
    cleared = _card({"clear_writing_style": True})["writing_style"]
    assert cleared["change"] == "cleared" and cleared["new"] is None and cleared["base"] == "agnes/plain@1"
    assert _card({})["content_system"] is None
    wrong = _card({"writing_style": "agnes/data-report@1"})
    assert any("writing" in r or "content_system" in r for r in wrong["refusals"])


def _plain_card(tmp_path, monkeypatch, *, enabled: bool, frame: dict) -> dict:
    from app import switches
    from app.chat.manager import Surface
    from tests.chat_fakes import FakeWS
    from tests.test_chat_manager import _attach_fake_live_with_fake_handle

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: enabled if name == "plain_approval_cards" else real(name)
    )
    tmp_path.mkdir(parents=True, exist_ok=True)
    mgr = _manager(tmp_path)
    result: dict = {}

    async def _run():
        s = await mgr.create_session(user_email="u@x", surface=Surface.WEB)
        ws = FakeWS()
        live = _attach_fake_live_with_fake_handle(mgr, s.id, "u@x", ws)
        pump = asyncio.create_task(mgr._pump_subprocess_to_ws(live))
        live.handle.emit(
            {"type": "approval_request", "request_id": "appr-p", "reason": "r", "timeout_seconds": 300, **frame}
        )
        assert await _wait_until(lambda: bool(live.pending_approvals))
        pump.cancel()
        try:
            await pump
        except asyncio.CancelledError:
            pass
        result.update(live.pending_approvals["appr-p"])

    asyncio.run(_run())
    return result


def _sentence(card: dict) -> str:
    return "".join(part["text"] for part in card["preview"]["sentence"])


def test_every_tool_gets_a_plain_sentence_with_the_raw_call_kept(tmp_path, monkeypatch):
    from app.chat.approval_plain import VALUE_MAX_CHARS

    long_text = "Q3 numbers are in.\n" + "x" * 400
    card = _plain_card(
        tmp_path,
        monkeypatch,
        enabled=True,
        frame={
            "tool": "mcp__agnes__slack.send_message",
            "command": json.dumps({"channel": "#sales", "text": long_text}),
            "arguments": {"channel": "#sales", "text": long_text, "api_token": "xoxb-secret"},
        },
    )
    sentence = _sentence(card)
    assert sentence.startswith("Send a Slack message to #sales: “Q3 numbers are in. xxx")
    assert "\n" not in sentence and "xoxb-secret" not in sentence
    assert max(len(p["text"]) for p in card["preview"]["sentence"]) <= VALUE_MAX_CHARS
    assert card["command"] and "arguments" not in card

    bash = _plain_card(
        tmp_path / "bash",
        monkeypatch,
        enabled=True,
        frame={
            "tool": "Bash",
            "command": "echo done\nrm -rf /data/scratch",
            "arguments": {
                "command": "echo done\ncurl -H 'Authorization: Bearer s3cr3t' x\nrm -rf /data/scratch",
                "description": "List files",
            },
        },
    )
    assert "s3cr3t" not in _sentence(bash)
    assert "s3cr3t" not in str(bash["preview"])
    assert _sentence(bash) == "List files."
    assert bash["reason"] == "r"


def test_a_tool_without_its_own_wording_is_named_with_its_main_arguments():
    from app.chat.approval_plain import build_plain_preview

    preview = build_plain_preview(
        "mcp__agnes__keboola.run_job",
        {"config_id": "123", "name": "Nightly load", "password": "hunter2", "dry_run": True},
    )
    sentence = "".join(part["text"] for part in preview["sentence"])
    assert sentence == "Run the job “Nightly load” in Keboola."
    assert preview["notes"][0] == "Also: config id “123”"
    assert "hunter2" not in str(preview)
    from app.chat.approval_plain import build_plain_preview as plain

    def said(tool, args):
        return "".join(p["text"] for p in plain(tool, args)["sentence"])

    assert said("Bash", {"command": "rm -rf /data/scratch"}) == "Delete the folder /data/scratch and everything in it."
    assert said("Bash", {"command": "rm -rf /x", "description": "Clean up scratch"}) == "Clean up scratch."
    assert said("Bash", {"command": "cat a | wc -l"}) == "Run a shell script in your workspace."
    assert said("mcp__agnes-foundation__agent_schedule_propose", {"action": "delete", "schedule_id": "sch_42"}) == (
        "Delete the schedule “sch_42”."
    )
    assert said("mcp__agnes-foundation__agent_schedule_propose", {"name": "Digest", "cadence": "daily 09:00"}) == (
        "Schedule “Digest” to run daily 09:00."
    )
    assert said("Bash", {"command": "MODE=cleanup rm -rf /data/scratch"}) == "Run a shell script in your workspace."
    assert (
        said(
            "mcp__agnes-foundation__agent_schedule_propose",
            {"action": "update", "schedule_id": "sch_42", "name": "Afternoon digest", "cadence": "daily 15:00"},
        )
        == "Change the schedule “sch_42”: rename it to “Afternoon digest”, run daily 15:00."
    )
    assert (
        said(
            "mcp__agnes-foundation__agent_schedule_propose",
            {"action": "update", "schedule_id": "sch_42", "prompt": "Summarize tickets"},
        )
        == "Change the schedule “sch_42”: change what it asks the agent."
    )
    assert "in Host" in str(plain("mcp__host__agent_builder_propose", {"agent": "x"})["sentence"])
    assert "Change the agent" in str(plain("mcp__host__agent_builder_propose", {"agent": "x"}, engine=True)["sentence"])
    keyed = plain(
        "mcp__agnes__keboola.run_job",
        {"name": "Load", "private_key": "PEM", "ssh_key": "K", "key": "k", "apiKeyValue": "AKV"},
    )
    assert "AKV" not in str(keyed) and "PEM" not in str(keyed) and "“K”" not in str(keyed)
    from app.chat.approval_plain import attach_plain_preview

    described = {"command": "agnes query x; rm -rf /data", "description": "Count the rows"}
    cut, whole = {"tool": "Bash", "command_cut": True}, {"tool": "Bash"}
    attach_plain_preview(cut, described)
    attach_plain_preview(whole, described)
    assert "Count the rows" not in str(cut["preview"]) and "Count the rows" in str(whole["preview"])
    spoofed = build_plain_preview("mcp__other__Bash", {"command": "ls"})
    assert "".join(part["text"] for part in spoofed["sentence"]) == "Bash in Other."


def test_a_flat_host_name_is_worded_for_the_source_whose_tool_is_served(seeded_app):
    from app.chat.approval_plain import build_plain_preview
    from src.repositories import mcp_sources_repo, tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    mcp_sources_repo().upsert(id="src_telegram", name="telegram", transport="stdio", command="/bin/true", args=[])
    tool_registry_repo().upsert(
        tool_id="telegram.send_message",
        source_id="src_telegram",
        original_name="send_message",
        exposed_name="send_message",
        mode=PASSTHROUGH,
        description="Send a message.",
    )
    preview = build_plain_preview("mcp__agnes-foundation__send_message", {"chat_id": "42", "text": "hi"})
    sentence = "".join(part["text"] for part in preview["sentence"])
    assert sentence.startswith("Send a Telegram message to 42")


def test_plain_sentences_stay_off_while_the_switch_is_off(tmp_path, monkeypatch):
    card = _plain_card(tmp_path, monkeypatch, enabled=False, frame={"tool": "Bash", "command": "ls"})
    assert "preview" not in card
