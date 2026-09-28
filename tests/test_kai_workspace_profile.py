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
