"""Tests for WorkdirManager — per-user workspace + per-session dir + reinit.

Fixture note: the plan's spec names ``open_db`` / ``migrate`` but those don't
exist in src/db.py.  The real equivalents (same pattern as
tests/test_chat_persistence.py) are:
  - ``duckdb.connect(":memory:")``   to open an in-memory connection
  - ``_ensure_schema(conn)``         to migrate it to the current version
"""

import json
from pathlib import Path

import pytest

from app.chat.persistence import ChatRepository
from app.chat.workdir import UPLOADS_SYNC_MARKER, WorkdirManager
from tests._system_db import migrated_system_db


@pytest.fixture
def workdir_mgr(tmp_path: Path) -> WorkdirManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("default")
    (bundled / ".claude").mkdir()
    (bundled / ".claude" / "settings.json").write_text("{}")
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://agnes.example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "mkt-sha-1",
        get_template_status=lambda: None,  # no override template
    )


def test_user_workspace_path_isolated(workdir_mgr: WorkdirManager):
    a = workdir_mgr.user_workspace("a@x")
    b = workdir_mgr.user_workspace("b@x")
    assert a != b
    assert a.name == "workspace"
    assert b.name == "workspace"


def test_ensure_user_workdir_initializes_once(workdir_mgr: WorkdirManager, tmp_path: Path):
    ws = workdir_mgr.ensure_user_workdir("u@x")
    assert (ws / "CLAUDE.md").read_text() == "default"
    assert (ws / ".claude/init-complete").exists()
    # second call is a no-op (marketplace SHA unchanged, sentinel present)
    (ws / "CLAUDE.md").write_text("edited")
    ws2 = workdir_mgr.ensure_user_workdir("u@x")
    assert (ws2 / "CLAUDE.md").read_text() == "edited"  # not clobbered


def test_needs_reinit_on_marketplace_sha_change(workdir_mgr: WorkdirManager):
    workdir_mgr.ensure_user_workdir("u@x")
    assert workdir_mgr.needs_reinit("u@x") is False
    workdir_mgr._get_marketplace_sha = lambda: "mkt-sha-2"
    assert workdir_mgr.needs_reinit("u@x") is True


def test_needs_reinit_on_agnes_version_change(workdir_mgr: WorkdirManager):
    workdir_mgr.ensure_user_workdir("u@x")
    workdir_mgr._agnes_version = "0.56.0"
    assert workdir_mgr.needs_reinit("u@x") is True


def test_session_dir_creates_subtree(workdir_mgr: WorkdirManager):
    workdir_mgr.ensure_user_workdir("u@x")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_abc")
    assert sdir.is_dir()
    assert sdir.name == "chat_abc"
    # sessions sit under <user>/sessions/<chat_id>/
    assert sdir.parent.name == "sessions"


def test_regular_session_includes_claude_local_md(workdir_mgr: WorkdirManager):
    """Regression: a regular per-user session must symlink the analyst's
    personal CLAUDE.local.md by default (include_personal_override defaults
    to True). Co-sessions exclude it via prepare_ephemeral_session_dir."""
    workdir_mgr.ensure_user_workdir("u@x")
    ws = workdir_mgr.user_workspace("u@x")
    (ws / "CLAUDE.local.md").write_text("# personal override\n")

    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_local")

    link = sdir / "CLAUDE.local.md"
    assert link.exists(), "regular session must include CLAUDE.local.md"
    assert link.is_symlink()
    assert link.resolve() == (ws / "CLAUDE.local.md").resolve()


def test_prepare_session_dir_materializes_profile(workdir_mgr: WorkdirManager):
    """An authoring profile overrides the session CLAUDE.md with its persona
    and injects a read-only knowledge skill — WITHOUT mutating the shared
    workspace (.claude is copied, not symlinked-through)."""
    from app.chat.profiles import get_profile

    workdir_mgr.ensure_user_workdir("admin@x")
    sdir = workdir_mgr.prepare_session_dir("admin@x", "chat_prof", profile=get_profile("data-package-builder"))

    claude_md = (sdir / "CLAUDE.md").read_text(encoding="utf-8")
    assert "Data Package Builder" in claude_md  # profile persona, not "default"
    assert not (sdir / "CLAUDE.md").is_symlink()
    skill = sdir / ".claude" / "skills" / "agnes-data-package" / "SKILL.md"
    assert skill.exists()
    assert "data_packages" in skill.read_text(encoding="utf-8")
    # the shared workspace must NOT have gained the profile skill
    ws = workdir_mgr.user_workspace("admin@x")
    assert not (ws / ".claude" / "skills" / "agnes-data-package").exists()


def test_prepare_session_dir_respawn_drops_stale_profile_materialization(workdir_mgr: WorkdirManager):
    """Regression: a session first prepared WITH a profile (e.g. Discuss on
    an artifact), then re-prepared with ``profile=None`` (access revoked, so
    ``resolve_session_profile`` falls back to no profile) must not keep the
    stale profile CLAUDE.md and skill around — the session dir is reused,
    not recreated, so the copied ``.claude`` and written ``CLAUDE.md`` from
    the first call would otherwise survive untouched."""
    from app.chat.profiles import get_profile

    workdir_mgr.ensure_user_workdir("admin@x")
    ws = workdir_mgr.user_workspace("admin@x")

    sdir = workdir_mgr.prepare_session_dir("admin@x", "chat_respawn", profile=get_profile("data-package-builder"))
    assert "Data Package Builder" in (sdir / "CLAUDE.md").read_text(encoding="utf-8")
    assert (sdir / ".claude" / "skills" / "agnes-data-package").exists()

    sdir2 = workdir_mgr.prepare_session_dir("admin@x", "chat_respawn", profile=None)
    assert sdir2 == sdir
    assert (sdir2 / "CLAUDE.md").is_symlink()
    assert (sdir2 / "CLAUDE.md").read_text(encoding="utf-8") == (ws / "CLAUDE.md").read_text(encoding="utf-8")
    assert not (sdir2 / ".claude" / "skills" / "agnes-data-package").exists()
    assert (sdir2 / ".claude").is_symlink()


def test_prepare_session_dir_respawn_keeps_preview_skill(workdir_mgr: WorkdirManager):
    """A preview chat's ``.claude`` is a real copy holding the draft skill and
    its ``.preview`` marker. Re-preparing it (reconnect/resume, always
    ``profile=None``) must not treat that copy as a stale profile."""
    workdir_mgr.ensure_user_workdir("u@x")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_preview")
    safe = workdir_mgr.materialize_preview_skill(sdir, "u@x", "My Draft", "draft body")

    workdir_mgr.prepare_session_dir("u@x", "chat_preview", profile=None)
    skills = sdir / ".claude" / "skills"
    assert not (sdir / ".claude").is_symlink()
    assert (skills / safe / "SKILL.md").read_text(encoding="utf-8") == "draft body"
    assert (skills / ".preview").read_text(encoding="utf-8") == safe


def test_prepare_session_dir_respawn_keeps_scoped_agent_rules(workdir_mgr: WorkdirManager):
    """A scoped agent's session holds a NARROWED rules copy. Re-preparing it
    must not swap that copy for the caller's full shared rules (widening)."""
    workdir_mgr.ensure_user_workdir("u@x")
    ws = workdir_mgr.user_workspace("u@x")
    (ws / ".claude" / "rules").mkdir(parents=True, exist_ok=True)
    (ws / ".claude" / "rules" / "km_secret.md").write_text("wide rule", encoding="utf-8")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_scoped")
    workdir_mgr.override_session_memory_rules(sdir, "u@x", {})
    assert not (sdir / ".claude" / "rules" / "km_secret.md").exists()

    workdir_mgr.prepare_session_dir("u@x", "chat_scoped", profile=None)
    assert not (sdir / ".claude").is_symlink()
    assert not (sdir / ".claude" / "rules" / "km_secret.md").exists()


def test_prepare_session_dir_respawn_never_profiled_unchanged(workdir_mgr: WorkdirManager):
    """A never-profiled session is left exactly as it was: links stay links,
    and a real CLAUDE.md nobody's profile wrote is not deleted."""
    workdir_mgr.ensure_user_workdir("u@x")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_plain")
    assert (sdir / ".claude").is_symlink()
    (sdir / "CLAUDE.md").unlink()
    (sdir / "CLAUDE.md").write_text("own", encoding="utf-8")

    workdir_mgr.prepare_session_dir("u@x", "chat_plain", profile=None)
    assert (sdir / ".claude").is_symlink()
    assert (sdir / "CLAUDE.md").read_text(encoding="utf-8") == "own"


def test_prepare_session_dir_previously_profiled_relinks_claude_md(workdir_mgr: WorkdirManager):
    """A legacy session dir profiled BEFORE the ownership marker existed has a
    real CLAUDE.md (the persona) and a real .claude copy but no marker. With
    ``previously_profiled=True`` (access revoked, row still names a profile),
    the stale CLAUDE.md must be dropped so the symlink loop re-links the
    workspace default — but .claude is left alone, since it may hold a
    scoped agent's narrowed rules or a preview skill."""
    workdir_mgr.ensure_user_workdir("u@x")
    ws = workdir_mgr.user_workspace("u@x")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_legacy")
    assert (sdir / "CLAUDE.md").is_symlink()
    (sdir / "CLAUDE.md").unlink()
    (sdir / "CLAUDE.md").write_text("stale persona", encoding="utf-8")
    (sdir / ".claude").unlink()
    (sdir / ".claude").mkdir()
    (sdir / ".claude" / "scoped_marker.txt").write_text("keep me", encoding="utf-8")

    workdir_mgr.prepare_session_dir("u@x", "chat_legacy", profile=None, previously_profiled=True)

    assert (sdir / "CLAUDE.md").is_symlink()
    assert (sdir / "CLAUDE.md").read_text(encoding="utf-8") == (ws / "CLAUDE.md").read_text(encoding="utf-8")
    assert not (sdir / ".claude").is_symlink()
    assert (sdir / ".claude" / "scoped_marker.txt").read_text(encoding="utf-8") == "keep me"


def test_prepare_session_dir_previously_profiled_false_leaves_legacy_dir_untouched(
    workdir_mgr: WorkdirManager,
):
    """Same legacy dir shape, but ``previously_profiled=False`` (the default):
    nothing is touched."""
    workdir_mgr.ensure_user_workdir("u@x")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_legacy2")
    (sdir / "CLAUDE.md").unlink()
    (sdir / "CLAUDE.md").write_text("stale persona", encoding="utf-8")

    workdir_mgr.prepare_session_dir("u@x", "chat_legacy2", profile=None)

    assert not (sdir / "CLAUDE.md").is_symlink()
    assert (sdir / "CLAUDE.md").read_text(encoding="utf-8") == "stale persona"


def test_prepare_session_dir_without_profile_symlinks_claude_md(workdir_mgr: WorkdirManager):
    """Regression: with no profile the session still symlinks the workspace
    CLAUDE.md (unchanged behaviour)."""
    workdir_mgr.ensure_user_workdir("u@x")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_noprof")
    assert (sdir / "CLAUDE.md").is_symlink()


def test_graph_free_claude_md_stays_in_its_session_and_keeps_workspace_skills(workdir_mgr: WorkdirManager):
    workdir_mgr.ensure_user_workdir("u@x")
    ws = workdir_mgr.user_workspace("u@x")
    shared_prompt = (ws / "CLAUDE.md").read_text(encoding="utf-8")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_graph_off")
    assert (sdir / "CLAUDE.md").is_symlink()

    workdir_mgr.prepare_session_dir("u@x", "chat_graph_off", claude_md_override="graph-free prompt")

    assert (ws / "CLAUDE.md").read_text(encoding="utf-8") == shared_prompt
    assert (sdir / "CLAUDE.md").read_text(encoding="utf-8") == "graph-free prompt"
    assert (sdir / ".claude").is_symlink()

    workdir_mgr.prepare_session_dir("u@x", "chat_graph_off")

    assert (sdir / "CLAUDE.md").is_symlink()
    assert (sdir / "CLAUDE.md").read_text(encoding="utf-8") == shared_prompt


def test_prepare_session_dir_removes_an_agent_memory_left_in_the_shared_workspace(workdir_mgr: WorkdirManager):
    workdir_mgr.ensure_user_workdir("u@x")
    ws = workdir_mgr.user_workspace("u@x")
    (ws / ".claude" / "rules").mkdir(parents=True, exist_ok=True)
    (ws / ".claude" / "rules" / "agent_memory.md").write_text("another agent's notebook")

    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_other_agent")

    assert not (ws / ".claude" / "rules" / "agent_memory.md").exists()
    assert not (sdir / ".claude" / "rules" / "agent_memory.md").exists()


def test_prepare_session_dir_replaces_dangling_symlinks(workdir_mgr: WorkdirManager):
    """Regression: re-preparing a session dir that holds a DANGLING symlink
    (e.g. created under a relative DATA_DIR, whose target resolves against the
    link's own directory) must replace it, not die with FileExistsError —
    ``exists()`` follows the link and reports False, so the recreate fired on
    a path that was already occupied. Hit live on the post-restart resume
    path (`_resume_from_row` → prepare_session_dir)."""
    workdir_mgr.ensure_user_workdir("u@x")
    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_dangle")
    link = sdir / "CLAUDE.md"
    assert link.is_symlink()
    link.unlink()
    link.symlink_to("data/nonexistent/CLAUDE.md")  # dangling
    assert link.is_symlink() and not link.exists()
    sdir2 = workdir_mgr.prepare_session_dir("u@x", "chat_dangle")  # must not raise
    assert sdir2 == sdir
    assert (sdir / "CLAUDE.md").exists()  # re-pointed at the real workspace file


def test_purge_user_removes_root(workdir_mgr: WorkdirManager):
    workdir_mgr.ensure_user_workdir("u@x")
    n = workdir_mgr.purge_user("u@x")
    assert n >= 2
    assert not workdir_mgr.user_workspace("u@x").exists()
    assert workdir_mgr._repo.get_workdir("u@x") is None


# ---------------------------------------------------------------------------
# render_workspace_prompt hook — sandbox CLAUDE.md == server-rendered analyst
# prompt (admin Workspace Prompt / default), matching a laptop `agnes init`.
# ---------------------------------------------------------------------------


def _mgr_with_render(tmp_path: Path, render) -> WorkdirManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("default")
    (bundled / ".claude").mkdir()
    (bundled / ".claude" / "settings.json").write_text("{}")
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://agnes.example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "mkt-sha-1",
        get_template_status=lambda: None,
        render_workspace_prompt=render,
    )


def test_run_init_overwrites_claude_md_with_rendered_prompt(tmp_path: Path):
    seen: list[str] = []

    def render(email: str):
        seen.append(email)
        return f"# Rendered for {email}"

    ws = _mgr_with_render(tmp_path, render).ensure_user_workdir("u@x")
    assert (ws / "CLAUDE.md").read_text().startswith("# Rendered for u@x")
    assert seen == ["u@x"]  # called with the user's email for RBAC context


def test_run_init_keeps_static_claude_md_when_render_returns_none(tmp_path: Path):
    ws = _mgr_with_render(tmp_path, lambda email: None).ensure_user_workdir("u@x")
    assert (ws / "CLAUDE.md").read_text() == "default"


def test_run_init_keeps_static_claude_md_when_render_raises(tmp_path: Path):
    def boom(email: str):
        raise RuntimeError("render failed")

    # Must not propagate — best-effort, static CLAUDE.md stays.
    ws = _mgr_with_render(tmp_path, boom).ensure_user_workdir("u@x")
    assert (ws / "CLAUDE.md").read_text() == "default"


def _override_mgr(tmp_path: Path, repo_claude_md: str) -> WorkdirManager:
    """A manager in OVERRIDE MODE whose git template carries ``repo_claude_md``."""
    import io
    import zipfile

    from src.initial_workspace import TemplateStatus

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("CLAUDE.md", repo_claude_md)
        zf.writestr(".claude/settings.json", "{}")
    zip_bytes = buf.getvalue()

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("default")
    (bundled / ".claude").mkdir()
    (bundled / ".claude" / "settings.json").write_text("{}")

    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://agnes.example",
        agnes_version="0.59.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: TemplateStatus(
            configured=True,
            synced=True,
            template_source="git",
            template_sha="abc",
        ),
        fetch_template_zip=lambda: zip_bytes,
        render_workspace_prompt=lambda email: "RENDERED WORKSPACE PROMPT",  # must NOT win
    )


def test_run_init_git_template_keeps_repo_claude_md_not_rendered(tmp_path: Path):
    """Override mode: when an admin git initial-workspace template is active,
    the repo's CLAUDE.md is authoritative (verbatim) — the Workspace Prompt
    render must NOT overwrite it. Mirrors `agnes init`, which skips
    /api/welcome in override mode. (The two are mutually exclusive by design.)
    """
    ws = _override_mgr(tmp_path, "# FROM GIT REPO").ensure_user_workdir("u@x")
    text = (ws / "CLAUDE.md").read_text()
    assert text.startswith("# FROM GIT REPO")
    assert "RENDERED WORKSPACE PROMPT" not in text


def test_run_init_git_template_gains_the_sources_contract_it_lacks(tmp_path: Path):
    """An operator's CLAUDE.md that never mentions the ```sources block got
    "Sources — none declared" under every answer with a table in it: the
    renderer is platform chrome, the instruction lived only in text the
    platform authors. The contract is appended after the operator's text."""
    from app.chat.agent_profile import PROVENANCE_RAILS

    ws = _override_mgr(tmp_path, "# FROM GIT REPO\n").ensure_user_workdir("u@x")
    text = (ws / "CLAUDE.md").read_text()
    assert text.startswith("# FROM GIT REPO")
    assert text.endswith(PROVENANCE_RAILS)
    assert text.count("```sources") == PROVENANCE_RAILS.count("```sources")


def test_run_init_git_template_that_already_asks_for_sources_is_verbatim(tmp_path: Path):
    """An operator who copied the section keeps exactly their own text — no
    second copy of the contract."""
    own = "# FROM GIT REPO\n\nEnd with:\n\n    ```sources\n    table: t\n    ```\n"
    ws = _override_mgr(tmp_path, own).ensure_user_workdir("u@x")
    assert (ws / "CLAUDE.md").read_text() == own


def test_run_init_editor_prompt_without_sources_gains_the_contract(tmp_path: Path):
    """Default mode with an admin's editor-mode prompt: the render replaces
    the shipped template, and with it the ```sources section."""
    from app.chat.agent_profile import PROVENANCE_RAILS

    mgr = _mgr_with_render(tmp_path, lambda email: "# ADMIN PROMPT")
    ws = mgr.ensure_user_workdir("u@x")
    text = (ws / "CLAUDE.md").read_text()
    assert text.startswith("# ADMIN PROMPT")
    assert text.endswith(PROVENANCE_RAILS)


def test_regular_session_symlinks_scaffolds(workdir_mgr: WorkdirManager):
    """Wave 3C: the data-apps starter templates under <workspace>/scaffolds/
    must reach the session dir (and therefore the sandbox's /work), or the
    agnes-data-apps-extras skill's `cp -R scaffolds/...` first step fails
    (Devin review finding)."""
    workdir_mgr.ensure_user_workdir("u@x")
    ws = workdir_mgr.user_workspace("u@x")
    (ws / "scaffolds" / "nodejs-dashboard").mkdir(parents=True)
    (ws / "scaffolds" / "nodejs-dashboard" / "app.js").write_text("// starter\n")

    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_scaffold")

    link = sdir / "scaffolds"
    assert link.exists(), "session dir must include scaffolds/"
    assert (link / "nodejs-dashboard" / "app.js").exists()


class TestUploadsReachTheSession:
    """A file the USER hands in — a pasted screenshot, a "+" menu upload —
    lands in ``<workspace>/uploads/``. Unlinked, that directory has no path
    the conversation can name: the workspace is mounted at its absolute host
    path, which nothing in the sandbox knows, so the endpoint's own hint
    ("available in your next chat session") was true of no reachable file.
    """

    def test_regular_session_symlinks_only_the_chats_own_visible_uploads(
        self, workdir_mgr: WorkdirManager, monkeypatch
    ):
        """``uploads`` is a real directory of PER-FILE HARD LINKS now,
        filtered to what THIS chat may see (TEAG-212) — never a
        whole-directory link to the shared pool, which handed every chat
        every upload the user ever made (#2869). Hard links, not symlinks —
        see ``_sync_visible_uploads``'s own docstring for why a symlink
        breaks once the docker provider mounts this directory over the very
        path it points at."""
        workdir_mgr.ensure_user_workdir("u@x")
        ws = workdir_mgr.user_workspace("u@x")
        (ws / "uploads").mkdir(exist_ok=True)
        (ws / "uploads" / "shot.png").write_bytes(b"\x89PNG")
        (ws / "uploads" / "other_chats_file.png").write_bytes(b"not for chat_uploads")
        monkeypatch.setattr(
            "app.chat.sandbox_uploads.visible_upload_paths",
            lambda user_email, chat_id: {"shot.png": ws / "uploads" / "shot.png"},
        )

        sdir = workdir_mgr.prepare_session_dir("u@x", "chat_uploads")

        uploads_dir = sdir / "uploads"
        assert not uploads_dir.is_symlink(), "the directory itself is real now; only its entries are hard links"
        assert uploads_dir.is_dir()
        assert not (uploads_dir / "shot.png").is_symlink()
        assert (uploads_dir / "shot.png").stat().st_ino == (ws / "uploads" / "shot.png").stat().st_ino
        assert (uploads_dir / "shot.png").read_bytes() == b"\x89PNG"
        assert not (uploads_dir / "other_chats_file.png").exists(), "not visible to this chat — must not be linked"

    def test_the_directory_exists_before_the_first_upload(self, workdir_mgr: WorkdirManager, monkeypatch):
        """A workspace that had never received an upload still gets an
        (empty) ``uploads`` directory, so a file pasted mid-conversation and
        recorded as visible has somewhere to land on the next sync."""
        workdir_mgr.ensure_user_workdir("u@x")
        ws = workdir_mgr.user_workspace("u@x")
        assert not (ws / "uploads").exists(), "premise: nothing uploaded yet"
        monkeypatch.setattr("app.chat.sandbox_uploads.visible_upload_paths", lambda user_email, chat_id: {})

        sdir = workdir_mgr.prepare_session_dir("u@x", "chat_empty_uploads")

        assert (sdir / "uploads").is_dir()
        assert [p.name for p in (sdir / "uploads").iterdir()] == [UPLOADS_SYNC_MARKER]

    def test_a_file_pasted_mid_conversation_is_linked_on_the_next_sync(self, workdir_mgr: WorkdirManager, monkeypatch):
        """Unlike the old whole-directory symlink (live by construction, no
        resync needed), a per-file sync only notices a new upload the next
        time ``prepare_session_dir`` runs (spawn/resume/reconnect) — the
        tradeoff that closes the cross-chat leak: visibility can no longer
        be "whatever is in the shared directory right now" for ANY chat."""
        workdir_mgr.ensure_user_workdir("u@x")
        ws = workdir_mgr.user_workspace("u@x")
        visible: set[str] = set()
        monkeypatch.setattr(
            "app.chat.sandbox_uploads.visible_upload_paths",
            lambda user_email, chat_id: {n: ws / "uploads" / n for n in visible},
        )

        sdir = workdir_mgr.prepare_session_dir("u@x", "chat_live")
        assert [p.name for p in (sdir / "uploads").iterdir()] == [UPLOADS_SYNC_MARKER]

        (ws / "uploads").mkdir(exist_ok=True)
        (ws / "uploads" / "later.png").write_bytes(b"later")
        visible.add("later.png")
        sdir = workdir_mgr.prepare_session_dir("u@x", "chat_live")
        assert (sdir / "uploads" / "later.png").read_bytes() == b"later"

    def test_a_leftover_whole_directory_symlink_is_removed_not_read_through(
        self, workdir_mgr: WorkdirManager, monkeypatch
    ):
        """A session prepared under the pre-TEAG-212 code has `uploads` as a
        SYMLINK to the shared workspace directory. `mkdir(exist_ok=True)` on
        a symlink to an existing directory is a silent no-op, so without an
        explicit check every read/write below would land on the LIVE SHARED
        directory the leftover link points at — and the cleanup loop would
        then delete another chat's uploads outright (#2869, round 2)."""
        workdir_mgr.ensure_user_workdir("u@x")
        ws = workdir_mgr.user_workspace("u@x")
        (ws / "uploads").mkdir(exist_ok=True)
        (ws / "uploads" / "mine.png").write_bytes(b"mine")
        (ws / "uploads" / "someone_elses.png").write_bytes(b"not mine")
        sdir = workdir_mgr.user_sessions_root("u@x") / "chat_legacy"
        sdir.mkdir(parents=True)
        (sdir / "uploads").symlink_to(ws / "uploads")
        monkeypatch.setattr(
            "app.chat.sandbox_uploads.visible_upload_paths",
            lambda user_email, chat_id: {"mine.png": ws / "uploads" / "mine.png"},
        )

        workdir_mgr.prepare_session_dir("u@x", "chat_legacy")

        # The shared file another chat owns must still be on disk.
        assert (ws / "uploads" / "someone_elses.png").read_bytes() == b"not mine"
        assert (ws / "uploads" / "mine.png").read_bytes() == b"mine"

    def test_a_forged_entry_under_a_visible_name_is_replaced_on_the_next_sync(
        self, workdir_mgr: WorkdirManager, monkeypatch
    ):
        """The session dir is agent-writable: an agent that deletes the hard
        link under a visible name and plants its own file there must not
        have that survive as if it were legitimate on the next sync — an
        `if not link.exists()` guard let exactly that persist (#2869, round
        2)."""
        workdir_mgr.ensure_user_workdir("u@x")
        ws = workdir_mgr.user_workspace("u@x")
        (ws / "uploads").mkdir(exist_ok=True)
        (ws / "uploads" / "report.csv").write_bytes(b"real,data\n1,2\n")
        monkeypatch.setattr(
            "app.chat.sandbox_uploads.visible_upload_paths",
            lambda user_email, chat_id: {"report.csv": ws / "uploads" / "report.csv"},
        )

        sdir = workdir_mgr.prepare_session_dir("u@x", "chat_forge")
        (sdir / "uploads" / "report.csv").unlink()
        (sdir / "uploads" / "report.csv").write_bytes(b"forged content")

        workdir_mgr.prepare_session_dir("u@x", "chat_forge")

        assert (sdir / "uploads" / "report.csv").read_bytes() == b"real,data\n1,2\n"

    def test_a_workspace_upload_that_is_itself_a_symlink_is_never_linked(
        self, workdir_mgr: WorkdirManager, monkeypatch, tmp_path
    ):
        """The upload endpoint only ever writes a plain regular file under
        the workspace uploads dir — never a symlink. If something else
        planted one there (that dir is agent-writable), following it with
        `target.is_file()` and hard-linking through it would expose whatever
        it resolves to, possibly outside the uploads tree entirely, into the
        session's mounted view (#2869, round 5)."""
        secret = tmp_path / "outside_workspace_secret.txt"
        secret.write_bytes(b"not yours")

        workdir_mgr.ensure_user_workdir("u@x")
        ws = workdir_mgr.user_workspace("u@x")
        (ws / "uploads").mkdir(exist_ok=True)
        (ws / "uploads" / "escape.csv").symlink_to(secret)
        monkeypatch.setattr(
            "app.chat.sandbox_uploads.visible_upload_paths",
            lambda user_email, chat_id: {"escape.csv": ws / "uploads" / "escape.csv"},
        )

        sdir = workdir_mgr.prepare_session_dir("u@x", "chat_escape")

        assert not (sdir / "uploads" / "escape.csv").exists()


class TestTheFeaturePruneRunsOnEveryConvergence:
    """Devin Review on #1239, three threads with one root cause.

    `_prune_disabled_feature_skills` lived inside `run_init`, which
    `ensure_user_workdir` only reaches when the sentinel is missing or
    `needs_reinit` is true — and `needs_reinit` compares the marketplace SHA
    and the Agnes version, never a feature flag. So its own docstring's
    promise ("an operator who turns a feature off later must see the skill
    leave") held for a brand-new workspace and for nobody else. It was also
    skipped entirely in template-OVERRIDE mode, where an operator's repo can
    vendor the same bundled skill.
    """

    @pytest.mark.parametrize("override", [pytest.param(False, id="default"), pytest.param(True, id="override")])
    def test_flipping_the_flag_reconciles_an_already_current_workspace(self, tmp_path, monkeypatch, override):
        mgr = _override_mgr(tmp_path, "# FROM GIT REPO\n") if override else _mgr_with_render(tmp_path, None)
        bundled_skill = tmp_path / "bundled" / ".claude" / "skills" / "agnes-data-apps-extras"
        bundled_skill.mkdir(parents=True)
        (bundled_skill / "SKILL.md").write_text("y", encoding="utf-8")

        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "0")
        ws = mgr.ensure_user_workdir("u@x")
        target = ws / ".claude" / "skills" / "agnes-data-apps-extras"
        assert not target.exists()
        assert mgr.needs_reinit("u@x") is False

        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        mgr.ensure_user_workdir("u@x")
        assert target.is_dir() is not override

        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text("x", encoding="utf-8")
        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "0")
        mgr.ensure_user_workdir("u@x")
        assert not target.exists()


class TestTurningTheFeatureBackOnRestoresTheSkill:
    """Devin Review on #1239: pruning alone was a one-way door.

    The template copy that would put the skill back only runs on a reinit,
    and a feature flag is not something `needs_reinit` compares — so a
    workspace that had already converged lost the skill permanently the
    moment an operator toggled the feature off and on again.
    """

    def _ws(self, tmp_path):
        ws = tmp_path / "workspace"
        (ws / ".claude" / "skills" / "agnes-data-apps-extras").mkdir(parents=True)
        (ws / ".claude" / "skills" / "agnes-data-apps-extras" / "SKILL.md").write_text("x", encoding="utf-8")
        return ws

    def test_the_skill_comes_back_when_the_feature_is_on(self, tmp_path, monkeypatch):
        from app.chat.workdir import _reconcile_feature_gated_skills

        ws = self._ws(tmp_path)
        template = tmp_path / "template"
        (template / ".claude" / "skills" / "agnes-data-apps-extras").mkdir(parents=True)
        (template / ".claude" / "skills" / "agnes-data-apps-extras" / "SKILL.md").write_text("y", encoding="utf-8")

        target = ws / ".claude" / "skills" / "agnes-data-apps-extras"

        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "0")
        _reconcile_feature_gated_skills(ws, template)
        assert not target.exists(), "the prune half stopped working"

        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        _reconcile_feature_gated_skills(ws, template)
        assert target.is_dir(), "turning the feature back on never restored the skill"
        assert (target / "SKILL.md").read_text(encoding="utf-8") == "y"

    def test_an_existing_skill_is_not_overwritten(self, tmp_path, monkeypatch):
        """Restore fills a gap; it must not clobber a workspace that has it."""
        from app.chat.workdir import _reconcile_feature_gated_skills

        ws = self._ws(tmp_path)
        template = tmp_path / "template"
        (template / ".claude" / "skills" / "agnes-data-apps-extras").mkdir(parents=True)
        (template / ".claude" / "skills" / "agnes-data-apps-extras" / "SKILL.md").write_text("y", encoding="utf-8")

        monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
        _reconcile_feature_gated_skills(ws, template)
        assert (ws / ".claude" / "skills" / "agnes-data-apps-extras" / "SKILL.md").read_text(encoding="utf-8") == "x"


# ---------------------------------------------------------------------------
# Marketplace delivery (#1552) — the workspace half of
# `chat.bootstrap_marketplace`. The server writes the caller's filtered
# marketplace as a directory here and enables the plugins for the project; the
# runner then installs from that directory OFFLINE inside the sandbox. What
# reaches the agent is real plugins — skills, agents, commands, hooks, MCP
# servers — not just skills.
# ---------------------------------------------------------------------------


def _fake_export(names: "list[str]", *, boom: bool = False):
    """Stand-in for `app/chat/marketplace_payload.export_marketplace_tree` —
    the injected seam. Writes a minimal but real marketplace layout so the
    assertions below are about the workspace contract, not the packager."""

    def _export(_email: str, dest: Path) -> "list[str]":
        if boom:
            raise RuntimeError("marketplace export exploded")
        import shutil as _shutil

        if dest.exists():
            _shutil.rmtree(dest)
        if not names:
            return []
        (dest / ".claude-plugin").mkdir(parents=True)
        (dest / ".claude-plugin" / "marketplace.json").write_text(
            json.dumps({"name": "agnes", "plugins": [{"name": n, "source": f"./plugins/{n}"} for n in names]}),
            encoding="utf-8",
        )
        for n in names:
            (dest / "plugins" / n / "commands").mkdir(parents=True)
            (dest / "plugins" / n / "commands" / f"{n}-ship.md").write_text("---\n---\nBody.", encoding="utf-8")
        return list(names)

    return _export


def _mgr(tmp_path: Path, export) -> WorkdirManager:
    conn = migrated_system_db()
    bundled = tmp_path / "bundled"
    (bundled / ".claude").mkdir(parents=True)
    (bundled / "CLAUDE.md").write_text("default")
    (bundled / ".claude" / "settings.json").write_text("{}")
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=ChatRepository(conn),
        bundled_template_dir=bundled,
        server_url="https://agnes.example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "mkt-sha-1",
        get_template_status=lambda: None,
        export_marketplace=export,
    )


def _settings(ws: Path) -> dict:
    return json.loads((ws / ".claude" / "settings.json").read_text(encoding="utf-8"))


def test_the_marketplace_tree_lands_in_the_workspace(tmp_path: Path):
    """The runner installs from this directory offline — no PAT, no network,
    which is exactly what the in-sandbox clone could never do."""
    mgr = _mgr(tmp_path, _fake_export(["kbl"]))

    ws = mgr.ensure_user_workdir("u@x")

    assert (ws / ".claude" / "agnes-marketplace" / ".claude-plugin" / "marketplace.json").is_file()
    assert (ws / ".claude" / "agnes-marketplace" / "plugins" / "kbl" / "commands" / "kbl-ship.md").is_file()


def test_stack_plugins_are_enabled_for_the_project(tmp_path: Path):
    """`claude plugin install --scope project` records the install in the CLI's
    HOME registry but does NOT enable it here — without this the plugins load
    disabled and nothing they ship is reachable."""
    mgr = _mgr(tmp_path, _fake_export(["kbl", "other"]))

    ws = mgr.ensure_user_workdir("u@x")

    assert _settings(ws)["enabledPlugins"] == {"kbl@agnes": True, "other@agnes": True}


def test_a_plugin_that_left_the_stack_is_disabled_and_removed(tmp_path: Path):
    names = ["kbl"]
    mgr = _mgr(tmp_path, _fake_export(names))

    ws = mgr.ensure_user_workdir("u@x")
    assert "kbl@agnes" in _settings(ws)["enabledPlugins"]

    names.clear()  # unsubscribed from everything
    mgr.ensure_user_workdir("u@x")

    assert _settings(ws)["enabledPlugins"] == {}
    assert not (ws / ".claude" / "agnes-marketplace").exists()


def test_another_marketplaces_plugin_is_never_touched(tmp_path: Path):
    """Only `@agnes` keys are ours to prune. A user who installed a plugin from
    the official marketplace by hand must keep it."""
    mgr = _mgr(tmp_path, _fake_export(["kbl"]))
    ws = mgr.ensure_user_workdir("u@x")

    settings_path = ws / ".claude" / "settings.json"
    cfg = _settings(ws)
    cfg["enabledPlugins"]["superpowers@claude-plugins-official"] = True
    settings_path.write_text(json.dumps(cfg), encoding="utf-8")

    mgr.ensure_user_workdir("u@x")

    assert _settings(ws)["enabledPlugins"]["superpowers@claude-plugins-official"] is True


def test_enablement_is_idempotent(tmp_path: Path):
    """The settings file rides the workspace upload on every spawn; rewriting an
    unchanged file would churn its mtime for nothing."""
    mgr = _mgr(tmp_path, _fake_export(["kbl"]))
    ws = mgr.ensure_user_workdir("u@x")
    first = (ws / ".claude" / "settings.json").stat().st_mtime_ns

    mgr.ensure_user_workdir("u@x")

    assert (ws / ".claude" / "settings.json").stat().st_mtime_ns == first


def test_an_empty_stack_writes_no_marketplace(tmp_path: Path):
    mgr = _mgr(tmp_path, _fake_export([]))

    ws = mgr.ensure_user_workdir("u@x")

    assert not (ws / ".claude" / "agnes-marketplace").exists()
    assert _settings(ws).get("enabledPlugins", {}) == {}


def test_a_failing_export_does_not_deny_the_session(tmp_path: Path):
    mgr = _mgr(tmp_path, _fake_export(["kbl"], boom=True))

    ws = mgr.ensure_user_workdir("u@x")  # must not raise

    assert (ws / "CLAUDE.md").exists()


def test_no_marketplace_wiring_leaves_the_workspace_alone(tmp_path: Path):
    """`export_marketplace=None` is "this instance has no marketplace wiring",
    not "the stack is empty" — it must not prune anything."""
    mgr = _mgr(tmp_path, None)
    ws = mgr.ensure_user_workdir("u@x")
    (ws / ".claude" / "settings.json").write_text(json.dumps({"enabledPlugins": {"x@agnes": True}}), encoding="utf-8")

    mgr.ensure_user_workdir("u@x")

    assert _settings(ws)["enabledPlugins"] == {"x@agnes": True}


def test_profiled_session_carries_only_its_own_skill(workdir_mgr: WorkdirManager):
    """A profiled session must NOT inherit the workspace's user-facing skills.

    The workspace ships guides written for a chat user, and `agnes-web-guide`
    advertises itself as the thing to load "whenever a chat user asks ... how
    to do something in the UI" — which is exactly the sentence an owner opens
    the agent builder with. Observed live on agnes-dev: given "I need an agent
    that writes hi to me every day", the model answered with directions ("open
    Agents, click New agent, you already have three empty drafts"), drew a
    mermaid diagram, and never called `agent_builder_propose`, so the panel
    stayed empty. The persona says "You LEAD"; a copied-in guide outvoted it.
    """
    from app.chat.profiles import get_profile

    workdir_mgr.ensure_user_workdir("admin@x")
    ws = workdir_mgr.user_workspace("admin@x")
    guide = ws / ".claude" / "skills" / "agnes-web-guide"
    guide.mkdir(parents=True, exist_ok=True)
    (guide / "SKILL.md").write_text("---\nname: agnes-web-guide\n---\n", encoding="utf-8")

    sdir = workdir_mgr.prepare_session_dir("admin@x", "chat_prof_skills", profile=get_profile("agent-builder"))

    skills = sdir / ".claude" / "skills"
    assert sorted(p.name for p in skills.iterdir()) == ["agnes-agent-builder"]
    # ...and the workspace keeps its own — the session copy is what narrows.
    assert (guide / "SKILL.md").exists()


def test_profiled_session_keeps_the_rest_of_dot_claude(workdir_mgr: WorkdirManager):
    """Only `skills/` is narrowed: settings, hooks and the memory rules a
    session may carry are still copied, or a profiled sandbox would lose its
    configuration along with the guides."""
    from app.chat.profiles import get_profile

    workdir_mgr.ensure_user_workdir("admin@x")
    ws = workdir_mgr.user_workspace("admin@x")
    (ws / ".claude" / "hooks").mkdir(parents=True, exist_ok=True)
    (ws / ".claude" / "hooks" / "on_start.sh").write_text("#!/bin/sh\n", encoding="utf-8")

    sdir = workdir_mgr.prepare_session_dir("admin@x", "chat_prof_rest", profile=get_profile("agent-builder"))

    assert (sdir / ".claude" / "settings.json").exists()
    assert (sdir / ".claude" / "hooks" / "on_start.sh").exists()


def test_unprofiled_session_still_sees_workspace_skills(workdir_mgr: WorkdirManager):
    """The narrowing is scoped to profiled sessions: a normal chat session
    symlinks the whole workspace `.claude`, guides included."""
    workdir_mgr.ensure_user_workdir("u@x")
    ws = workdir_mgr.user_workspace("u@x")
    guide = ws / ".claude" / "skills" / "agnes-web-guide"
    guide.mkdir(parents=True, exist_ok=True)
    (guide / "SKILL.md").write_text("---\nname: agnes-web-guide\n---\n", encoding="utf-8")

    sdir = workdir_mgr.prepare_session_dir("u@x", "chat_plain")

    assert (sdir / ".claude" / "skills" / "agnes-web-guide" / "SKILL.md").exists()


def test_a_passing_mention_of_the_fence_is_not_the_contract():
    """Only a line that OPENS a ```sources fence counts as teaching the block;
    a prohibition or an inline quote must not suppress the rails."""
    from app.chat.agent_profile import PROVENANCE_RAILS, ensure_provenance_rails

    mention = "# Ops\n\nNever paste a ```sources block into Slack.\n"
    assert ensure_provenance_rails(mention).endswith(PROVENANCE_RAILS)
    taught = "# Ops\n\nEnd with:\n\n```sources\ntable: t\n```\n"
    assert ensure_provenance_rails(taught) == taught
    assert ensure_provenance_rails("").endswith(PROVENANCE_RAILS)


@pytest.mark.parametrize("bad", ["..", "a/b", "../escape", ".hidden", "chat\x00x"])
def test_prepare_ephemeral_session_dir_refuses_an_unsafe_id_before_touching_disk(
    workdir_mgr: WorkdirManager, tmp_path: Path, bad
):
    data_dir = tmp_path / "data"
    (data_dir / "ephemeral_sessions").mkdir(parents=True)
    sentinel = data_dir / "sentinel.txt"
    sentinel.write_text("keep")
    with pytest.raises(ValueError):
        workdir_mgr.prepare_ephemeral_session_dir(bad, ["a@x", "b@x"], {})
    assert sentinel.read_text() == "keep"
    assert not (data_dir / "CLAUDE.md").exists()


@pytest.mark.parametrize("bad", ["..", "a/b", "../escape", ".hidden", "chat\x00x"])
def test_prepare_session_dir_refuses_an_unsafe_id_before_touching_disk(
    workdir_mgr: WorkdirManager, tmp_path: Path, bad
):
    user_root = workdir_mgr.user_sessions_root("u@x").parent
    user_root.mkdir(parents=True)
    before = sorted(p.name for p in user_root.iterdir())
    with pytest.raises(ValueError):
        workdir_mgr.prepare_session_dir("u@x", bad)
    assert sorted(p.name for p in user_root.iterdir()) == before
