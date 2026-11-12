"""Chat profiles on the ``kai-agent`` provider.

That provider reads no session directory: the engine's whole workspace —
``CLAUDE.md`` included — is the tarball ``GET /api/kai/workspace`` packs
(``app/api/kai.py::_build_workspace_archive``). A static chat profile (Discuss
in Agnes, the agent builder, the data-package builder, the Studio authors)
used to be materialized only into the native session directory, so on this
provider every one of them was dropped and the agent answered "there's no
artifact attached to this conversation". Both paths now resolve the profile
through ONE helper, ``app/chat/profile_context.py::resolve_session_profile``,
from the session row and the shared coordination KV — never from a
filesystem the api role may not share with the gateway.
"""

from __future__ import annotations

import dataclasses
import io
import json
import tarfile
import uuid

import pytest

from app.chat.profiles import AGENT_BUILDER_SLUG, ARTIFACT_DISCUSS_SLUG, get_profile
from tests.test_artifacts_companion_context import (
    PIN_FP,
    PIN_ID,
    PIN_PROMPT,
    _agent,
    _ArtifactsRepo,
    _pub,
)


def _members(archive: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def _session(*, profile=None, subject=None, persona="You are the revenue analyst."):
    """A solo web session bound to an agent WITH a persona — the case where
    the kai path used to let the agent's persona win over the profile."""
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="analyst1",
        name="Persona",
        slug=f"persona-{agent_id[:8]}",
        system_prompt=persona,
    )
    s = chat_session_repo().create_session(
        user_email="analyst@test.com",
        surface=Surface.WEB,
        session_id=str(uuid.uuid4()),
        agent_id=agent_id,
    )
    # `profile`/`profile_subject_id` are Postgres-only columns (A3); the
    # DuckDB-backed fixture drops them on write, so they are set on the row
    # object the route would hand the builder.
    return dataclasses.replace(s, profile=profile, profile_subject_id=subject)


@pytest.fixture
def readable_artifact(monkeypatch):
    pub = {
        "id": "art1",
        "share_id": "shr_1",
        "owner_user_id": "owner",
        "head_version": 4,
        "visibility": "instance",
        "status": "live",
        "title": "Q3",
    }
    repo = type(
        "R", (), {"get": lambda self, ref: pub if ref == "art1" else None, "get_by_share_id": lambda self, ref: None}
    )()
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, p: "read")
    return pub


def _build(session) -> dict[str, bytes]:
    from app.api.kai import _build_workspace_archive

    archive = _build_workspace_archive(session)
    assert archive is not None
    return _members(archive)


def test_artifact_discuss_reaches_the_engine_over_the_agent_persona(seeded_app, readable_artifact):
    members = _build(_session(profile=ARTIFACT_DISCUSS_SLUG, subject="art1"))
    prof = get_profile(ARTIFACT_DISCUSS_SLUG)

    claude_md = members["CLAUDE.md"].decode("utf-8")
    assert claude_md.startswith(prof.claude_md.rstrip())
    assert "This conversation is about the artifact with id art1" in claude_md
    assert "head version 4" in claude_md
    assert "You are the revenue analyst." not in claude_md, "an explicit profile beats the default agent's persona"

    # No bundled skill survives: only the profile's own (native parity with
    # `WorkdirManager._materialize_profile`, which leaves the workspace's
    # bundled skills behind). No marketplace skill is granted here.
    skills = {n.split("/")[2] for n in members if n.startswith(".claude/skills/")}
    assert skills == {prof.skill_name}
    assert members[f".claude/skills/{prof.skill_name}/SKILL.md"].decode("utf-8") == prof.skill_body
    # ...and not the agent's identity skill either: the persona yielded.
    assert ".claude/skills/agnes-agent-context/SKILL.md" not in members


def test_a_profiled_workspace_keeps_the_callers_marketplace_skills(
    seeded_app, readable_artifact, monkeypatch, tmp_path
):
    """Only the workspace's BUNDLED skills yield to the profile. The caller's
    marketplace skills stay — natively `.claude/agnes-marketplace` is still
    copied into a profiled session — and a Discuss session needs
    artifact-publisher to comment on or publish the artifact."""
    import app.api.kai as kai_mod

    skill = tmp_path / "SKILL.md"
    skill.write_text("---\nname: artifact-publisher\n---\nPublish.\n", encoding="utf-8")
    ref = tmp_path / "tools.md"
    ref.write_text("tools", encoding="utf-8")
    overlay = {
        ".claude/skills/artifact-publisher/SKILL.md": skill,
        ".claude/skills/artifact-publisher/references/tools.md": ref,
    }
    monkeypatch.setattr(kai_mod, "_marketplace_components", lambda conn, owner: (overlay, {}, {}))

    members = _build(_session(profile=ARTIFACT_DISCUSS_SLUG, subject="art1"))

    prof = get_profile(ARTIFACT_DISCUSS_SLUG)
    skills = {n.split("/")[2] for n in members if n.startswith(".claude/skills/")}
    assert skills == {prof.skill_name, "artifact-publisher"}
    assert members[".claude/skills/artifact-publisher/SKILL.md"].startswith(b"---\nname: artifact-publisher")
    assert ".claude/skills/artifact-publisher/references/tools.md" in members


def test_agent_builder_persona_and_its_shared_context_reach_the_engine(seeded_app):
    """The builder's context (the unsaved draft) is rendered once at create
    time and shared through the coordination KV — the api process serving
    /workspace reads it there, the same place a second gateway does."""
    from app.chat.profile_context import PROFILE_KV_PREFIX
    from app.coordination.factory import coordination

    session = _session(profile=AGENT_BUILDER_SLUG, subject="agent-x")
    coordination().kv_set(
        PROFILE_KV_PREFIX + session.id,
        json.dumps({"profile": AGENT_BUILDER_SLUG, "context": "## Draft\nname: revenue bot"}),
        ttl_s=60,
    )
    try:
        claude_md = _build(session)["CLAUDE.md"].decode("utf-8")
    finally:
        coordination().kv_delete(PROFILE_KV_PREFIX + session.id)

    assert claude_md.startswith(get_profile(AGENT_BUILDER_SLUG).claude_md.rstrip())
    assert "name: revenue bot" in claude_md
    assert "You are the revenue analyst." not in claude_md


def test_a_context_that_cannot_render_drops_the_profile_entirely(seeded_app, readable_artifact, monkeypatch):
    """The `artifact-discuss` persona only reads sensibly together with the
    context naming the artifact. Access revoked since spawn → the rebuild
    fails → the whole profile is dropped, not just the context, so the
    workspace falls back to the caller's ordinary agent persona — the SAME
    CLAUDE.md an unprofiled session would get — never the bare, now-dangling
    artifact-discuss instructions ("read it with artifact_read")."""
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, p: None)  # lost access → 404

    claude_md = _build(_session(profile=ARTIFACT_DISCUSS_SLUG, subject="art1"))["CLAUDE.md"].decode("utf-8")

    assert claude_md.startswith("You are the revenue analyst.")
    assert claude_md != get_profile(ARTIFACT_DISCUSS_SLUG).claude_md
    assert ".claude/skills/agnes-agent-context/SKILL.md" in _build(
        _session(profile=ARTIFACT_DISCUSS_SLUG, subject="art1")
    )


def test_a_session_without_a_profile_is_unchanged(seeded_app, monkeypatch):
    """No profile, no difference: the archive is byte-identical to one built
    with the profile resolution switched off entirely."""
    import app.chat.profile_context as pc

    session = _session()
    with_feature = _build(session)
    monkeypatch.setattr(pc, "resolve_session_profile", lambda *a, **k: None)
    without_feature = _build(session)

    assert with_feature == without_feature
    assert with_feature["CLAUDE.md"].decode("utf-8").startswith("You are the revenue analyst.")
    assert ".claude/skills/agnes-agent-context/SKILL.md" in with_feature


def test_resolve_session_profile_prefers_the_callers_hints_then_kv_then_row(seeded_app, readable_artifact):
    from app.chat.profile_context import resolve_session_profile

    session = _session(profile=ARTIFACT_DISCUSS_SLUG, subject="art1")

    # The row alone: persona + a rebuilt context.
    prof = resolve_session_profile(session)
    assert prof is not None and "artifact with id art1" in prof.claude_md

    # A cached in-process hint does NOT win for artifact-discuss: its
    # rendered text is the result of an access check performed once, at
    # spawn, so it is always rebuilt fresh instead of reused verbatim (see
    # test_a_cached_artifact_discuss_context_is_revalidated_not_reused below).
    hinted = resolve_session_profile(session, slug=ARTIFACT_DISCUSS_SLUG, context="ctx from memory")
    assert "ctx from memory" not in hinted.claude_md
    assert "artifact with id art1" in hinted.claude_md

    # No profile anywhere → None.
    assert resolve_session_profile(dataclasses.replace(session, profile=None, profile_subject_id=None)) is None


def test_a_cached_artifact_discuss_context_is_revalidated_not_reused(seeded_app, readable_artifact, monkeypatch):
    """A cached/KV context for `artifact-discuss` is a spawn-time snapshot of
    an access check. If a reader loses access after that spawn, a respawn
    (a second gateway attach, a reconnect) must not reuse the stale, still
    naming the artifact id/version — it must re-check access as of NOW and,
    on refusal, fall back to the persona alone."""
    from app.chat.profile_context import resolve_session_profile

    session = _session(profile=ARTIFACT_DISCUSS_SLUG, subject="art1")

    # Access still held: the cached string is ignored but re-rendered fresh.
    prof = resolve_session_profile(session, slug=ARTIFACT_DISCUSS_SLUG, context="stale cached context")
    assert "artifact with id art1" in prof.claude_md
    assert "stale cached context" not in prof.claude_md

    # Access revoked since spawn: the rebuild's access check now fails, and
    # the cached string must NOT be shipped as a fallback either. The whole
    # profile is dropped (its persona is unusable without the context that
    # names the artifact), so the session falls back to no profile at all —
    # same as an unprofiled session, never the bare artifact-discuss persona.
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, p: None)
    revoked = resolve_session_profile(session, slug=ARTIFACT_DISCUSS_SLUG, context="stale cached context")
    assert revoked is None


# ---------------------------------------------------------------------------
# artifact-companion (Ask Agnes phase 2, B1/B6/B7 on the kai-agent provider)
# ---------------------------------------------------------------------------

COMPANION_BINDING = {"artifact_id": "shr_cur", "version": 3, "agent_id": PIN_ID, "pin_fingerprint": PIN_FP}


@pytest.fixture
def companion_world(seeded_app, monkeypatch):
    """Readable artifact, switch on, chat on, live pin; the reader's default
    agent is POPULATED (a persona and a memory) so the test can prove none of
    it ships (B1)."""
    from app.chat.profiles import ARTIFACT_COMPANION_SLUG

    state = {
        "artifacts": _ArtifactsRepo(_pub()),
        "switch": True,
        "level": "read",
    }
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: state["artifacts"])
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: state["level"])
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: state["switch"])
    monkeypatch.setattr("src.initial_workspace.resolve_agent_prompt", lambda row: None)

    # The pinned agent lives in the real agents table beside the reader's
    # default agent, so `_agent_workspace_members` reads a real row for the
    # default agent and the validator a real row for the pin.
    from types import SimpleNamespace

    from src.repositories import agents_repo

    pin = _agent()
    agents_repo().create(
        id=pin["id"], owner_user_id="pin-owner", name=pin["name"], slug=pin["slug"], system_prompt=pin["system_prompt"]
    )
    session = _session(profile=ARTIFACT_COMPANION_SLUG, subject="shr_cur", persona="DEFAULT AGENT PERSONA")
    reader_note = {"id": str(uuid.uuid4()), "content": "READER DEFAULT AGENT MEMORY", "activated_at": None}
    monkeypatch.setattr(
        "src.repositories.memory_notes_repo", lambda: SimpleNamespace(list_active=lambda *, reader: [reader_note])
    )
    monkeypatch.setattr("app.chat.user_memory.personal_mode", lambda user_id: "auto")
    state["session"] = dataclasses.replace(session, profile_context=COMPANION_BINDING)
    state["client"] = seeded_app["client"]
    return state


def test_the_companion_persona_reaches_the_engine_without_memories_or_the_identity_skill(companion_world):
    from app.chat.artifact_companion import COMPANION_FIXED_RULES_HEADING, PIN_BLOCK_OPEN
    from app.chat.profiles import ARTIFACT_COMPANION_SLUG, get_profile

    members = _build(companion_world["session"])
    prof = get_profile(ARTIFACT_COMPANION_SLUG)

    claude_md = members["CLAUDE.md"].decode("utf-8")
    assert claude_md.startswith(prof.claude_md.rstrip())
    assert PIN_PROMPT in claude_md and PIN_BLOCK_OPEN in claude_md
    assert claude_md.index(PIN_BLOCK_OPEN) < claude_md.index(COMPANION_FIXED_RULES_HEADING)
    assert "DEFAULT AGENT PERSONA" not in claude_md
    assert ".claude/rules/agent_memory.md" not in members, "no notebook: neither the pin owner's nor the default agent's"
    assert ".claude/skills/agnes-agent-context/SKILL.md" not in members
    skills = {n.split("/")[2] for n in members if n.startswith(".claude/skills/")}
    assert skills == {prof.skill_name}
    assert b"READER DEFAULT AGENT MEMORY" not in b"".join(members.values())


@pytest.mark.parametrize("flip", ["level", "switch", "binding_missing"])
def test_a_companion_whose_binding_no_longer_holds_is_refused_never_an_empty_overlay(companion_world, flip):
    """The kai twin of "never fall back to plain chat": `_profile_workspace_
    members` must not swallow the refusal into `{}` (which would ship the
    default agent's persona), and the archive builder must raise."""
    from app.api.kai import _build_workspace_archive, _profile_workspace_members
    from app.chat.artifact_companion import CompanionRefused

    session = companion_world["session"]
    if flip == "level":
        companion_world["level"] = None
    elif flip == "switch":
        companion_world["switch"] = False
    else:
        session = dataclasses.replace(session, profile_context=None)

    with pytest.raises(CompanionRefused):
        _profile_workspace_members(session)
    with pytest.raises(CompanionRefused):
        _build_workspace_archive(session)


def test_a_companion_is_refused_before_the_missing_root_early_return(companion_world, monkeypatch, tmp_path):
    """B6: validation runs BEFORE the `root.is_dir()` early return — a
    companion never resolves to "no workspace" (204 → plain engine defaults),
    neither when refused nor when the template tree is missing."""
    import app.api.kai as kai_mod
    from app.chat.artifact_companion import CompanionRefused

    monkeypatch.setattr(kai_mod, "_workspace_source", lambda: (tmp_path / "does-not-exist", False))
    companion_world["switch"] = False
    with pytest.raises(CompanionRefused) as refused:
        kai_mod._build_workspace_archive(companion_world["session"])
    assert refused.value.reason == "artifact_chat_disabled"

    companion_world["switch"] = True
    with pytest.raises(CompanionRefused) as missing:
        kai_mod._build_workspace_archive(companion_world["session"])
    assert missing.value.reason == "companion_workspace_unavailable"


def test_the_workspace_route_answers_non_200_non_204_for_a_refused_companion(companion_world, monkeypatch):
    """The engine treats anything but 200/204 as fatal for the turn — which
    is exactly what a refused companion must be."""
    import app.api.kai as kai_mod
    from app.api.kai import mint_engine_session_token
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo
    from tests.test_kai_host import KAI_SECRET, _claims

    monkeypatch.setenv("KAI_HOST_JWT_SECRET", KAI_SECRET)
    monkeypatch.setenv("KAI_HOST_JWT_ISSUER", "agnes-test")
    monkeypatch.setenv("KAI_HOST_JWT_AUDIENCE", "kai-agent-test")
    monkeypatch.setenv("KAI_TENANT_ID", "tenant-test")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    session = companion_world["session"]
    real_repo = kai_mod.chat_session_repo

    class _Overlay:
        """The PG-only columns overlaid on the DuckDB harness's rows."""

        def get_session(self, sid):
            row = real_repo().get_session(sid)
            if row is not None and sid == session.id:
                return dataclasses.replace(
                    row, profile=session.profile, profile_subject_id="shr_cur", profile_context=COMPANION_BINDING
                )
            return row

    monkeypatch.setattr(kai_mod, "chat_session_repo", lambda: _Overlay())
    token, _ = mint_engine_session_token("analyst@test.com", session.id)
    headers = {"Authorization": f"Bearer {_claims(token)['downstream_credential']}"}
    client = companion_world["client"]

    ok = client.get("/api/kai/workspace", headers=headers)
    assert ok.status_code == 200, ok.text
    assert PIN_PROMPT.encode("utf-8") in _members(ok.content)["CLAUDE.md"]

    companion_world["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))  # pin cleared
    refused = client.get("/api/kai/workspace", headers=headers)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"error": "companion_pin_changed"}


def test_a_pin_prompt_edit_renders_into_the_next_workspace_fetch(companion_world):
    """B7 on this provider: the tarball the engine fetches for a fresh SDK
    process always carries the pin's CURRENT instructions."""
    from src.repositories import agents_repo

    before = _build(companion_world["session"])["CLAUDE.md"].decode("utf-8")
    assert PIN_PROMPT in before
    agents_repo().update(PIN_ID, system_prompt="NEW INSTRUCTIONS v2")
    after = _build(companion_world["session"])["CLAUDE.md"].decode("utf-8")
    assert "NEW INSTRUCTIONS v2" in after and PIN_PROMPT not in after


def test_a_companion_never_ships_without_its_overlay_on_any_error(companion_world, monkeypatch):
    """Fail closed: a profile resolution that dies with anything other than
    a ``CompanionRefused`` used to become ``{}`` and the archive shipped the
    reader's default-agent persona — a plain chat under the companion's name."""
    import app.chat.profile_context as pc
    from app.api.kai import _build_workspace_archive
    from app.chat.artifact_companion import CompanionRefused

    def _boom(*a, **k):
        raise RuntimeError("template unreadable")

    monkeypatch.setattr(pc, "resolve_session_profile", _boom)
    with pytest.raises(CompanionRefused) as refused:
        _build_workspace_archive(companion_world["session"])
    assert refused.value.reason == "companion_persona_unavailable"


# ---------------------------------------------------------------------------
# artifact-bound Discuss (#2983): the same fail-closed workspace as a companion
# ---------------------------------------------------------------------------

BOUND_DISCUSS_BINDING = {
    "kind": "artifact_chat",
    "artifact_id": "shr_cur",
    "agent_id": PIN_ID,
    "pin_fingerprint": PIN_FP,
}


@pytest.fixture
def bound_discuss_world(companion_world):
    """The companion world's reader, artifact and pin, on an
    ``artifact-discuss`` row carrying the ``artifact_chat`` binding."""
    companion_world["session"] = dataclasses.replace(
        companion_world["session"], profile=ARTIFACT_DISCUSS_SLUG, profile_context=BOUND_DISCUSS_BINDING
    )
    return companion_world


def test_the_bound_discuss_persona_reaches_the_engine_without_memories(bound_discuss_world):
    from app.chat.artifact_chat import ARTIFACT_CHAT_FIXED_RULES_HEADING
    from app.chat.artifact_companion import COMPANION_FIXED_RULES_HEADING, PIN_BLOCK_OPEN

    members = _build(bound_discuss_world["session"])
    prof = get_profile(ARTIFACT_DISCUSS_SLUG)

    claude_md = members["CLAUDE.md"].decode("utf-8")
    assert claude_md.startswith(prof.claude_md.rstrip())
    assert PIN_PROMPT in claude_md and PIN_BLOCK_OPEN in claude_md
    assert claude_md.index(PIN_BLOCK_OPEN) < claude_md.index(ARTIFACT_CHAT_FIXED_RULES_HEADING)
    assert COMPANION_FIXED_RULES_HEADING not in claude_md
    assert "DEFAULT AGENT PERSONA" not in claude_md
    assert ".claude/rules/agent_memory.md" not in members, "no notebook for a conversation an artifact's pin steers"
    assert b"READER DEFAULT AGENT MEMORY" not in b"".join(members.values())
    skills = {n.split("/")[2] for n in members if n.startswith(".claude/skills/")}
    assert skills == {prof.skill_name}


@pytest.mark.parametrize("flip", ["level", "switch", "chat_enabled", "pin_changed", "malformed"])
def test_a_bound_discuss_whose_binding_no_longer_holds_is_refused_never_the_plain_persona(bound_discuss_world, flip):
    """Never the unbound Discuss persona, never an empty overlay: the
    workspace refuses, so the engine treats the fetch as fatal."""
    from app.api.kai import _build_workspace_archive, _profile_workspace_members
    from app.chat.artifact_companion import CompanionRefused

    session = bound_discuss_world["session"]
    if flip == "level":
        bound_discuss_world["level"] = None
    elif flip == "switch":
        bound_discuss_world["switch"] = False
    elif flip == "chat_enabled":
        bound_discuss_world["artifacts"] = _ArtifactsRepo(_pub(chat_enabled=False))
    elif flip == "pin_changed":
        bound_discuss_world["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))
    else:
        session = dataclasses.replace(session, profile_context={"kind": "artifact_chat", "artifact_id": "shr_cur"})

    with pytest.raises(CompanionRefused):
        _profile_workspace_members(session)
    with pytest.raises(CompanionRefused):
        _build_workspace_archive(session)


def test_a_bound_discuss_is_refused_before_the_missing_root_early_return(bound_discuss_world, monkeypatch, tmp_path):
    import app.api.kai as kai_mod
    from app.chat.artifact_companion import CompanionRefused

    monkeypatch.setattr(kai_mod, "_workspace_source", lambda: (tmp_path / "does-not-exist", False))
    with pytest.raises(CompanionRefused) as missing:
        kai_mod._build_workspace_archive(bound_discuss_world["session"])
    assert missing.value.reason == "companion_workspace_unavailable"
