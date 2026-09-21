"""Resolution of a git-bound agent system prompt.

``None`` from ``resolve_agent_prompt`` always means "fall back to
``agents.system_prompt``" — every failure mode funnels there, because an
agent spawned with an empty persona is worse than one spawned with a stale
prompt.
"""

from __future__ import annotations


class _FakeBindings:
    def __init__(self, meta):
        self._meta = meta

    def get(self, agent_id):
        return self._meta


def _patch_bindings(monkeypatch, meta_or_exc):
    import src.initial_workspace as iw

    def _factory():
        if isinstance(meta_or_exc, Exception):
            raise meta_or_exc
        return _FakeBindings(meta_or_exc)

    monkeypatch.setattr(iw, "_agent_bindings_repo", _factory, raising=False)


def _editor_meta():
    return {"source_mode": "editor", "git_path": None, "base_sha": None}


def test_unbound_agent_resolves_to_none(monkeypatch):
    from src.initial_workspace import resolve_agent_prompt

    _patch_bindings(monkeypatch, _editor_meta())
    assert resolve_agent_prompt({"id": "a1"}) is None


def test_git_bound_agent_reads_the_repo_file(monkeypatch, tmp_path):
    import src.initial_workspace as iw

    root = tmp_path / "iwt"
    (root / "agents").mkdir(parents=True)
    (root / "agents" / "a.md").write_text("PROMPT FROM REPO", encoding="utf-8")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    assert iw.resolve_agent_prompt({"id": "a1"}) == "PROMPT FROM REPO"


def test_missing_bound_file_falls_back(monkeypatch, tmp_path, caplog):
    import src.initial_workspace as iw

    root = tmp_path / "iwt"
    root.mkdir()
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/gone.md", "base_sha": "x"})

    with caplog.at_level("WARNING"):
        assert iw.resolve_agent_prompt({"id": "a1"}) is None
    assert "gone.md" in caplog.text


def test_path_escaping_the_clone_root_is_refused(monkeypatch, tmp_path):
    import src.initial_workspace as iw

    root = tmp_path / "iwt"
    root.mkdir()
    (tmp_path / "secret.md").write_text("SECRET", encoding="utf-8")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "../secret.md", "base_sha": "x"})

    assert iw.resolve_agent_prompt({"id": "a1"}) is None


def test_no_iwt_clone_falls_back(monkeypatch):
    import src.initial_workspace as iw

    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: None)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    assert iw.resolve_agent_prompt({"id": "a1"}) is None


def test_duckdb_backend_degrades_silently(monkeypatch):
    import src.initial_workspace as iw
    from src.repository_errors import RequiresPostgresBackend

    _patch_bindings(monkeypatch, RequiresPostgresBackend("agent_prompt_bindings"))
    assert iw.resolve_agent_prompt({"id": "a1"}) is None


def test_build_profile_prefers_the_bound_prompt(monkeypatch, tmp_path):
    """The render site, end to end: a bound agent's persona is built from the
    repo file, not from the stored ``system_prompt``."""
    import src.initial_workspace as iw
    from app.chat.agent_profile import build_profile

    root = tmp_path / "iwt"
    (root / "agents").mkdir(parents=True)
    (root / "agents" / "a.md").write_text("REPO PERSONA", encoding="utf-8")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    profile = build_profile({"id": "a1", "slug": "a", "system_prompt": "STORED PERSONA"})
    assert "REPO PERSONA" in profile.claude_md
    assert "STORED PERSONA" not in profile.claude_md


def test_build_profile_uses_stored_prompt_when_unbound(monkeypatch):
    from app.chat.agent_profile import build_profile

    _patch_bindings(monkeypatch, _editor_meta())
    profile = build_profile({"id": "a1", "slug": "a", "system_prompt": "STORED PERSONA"})
    assert "STORED PERSONA" in profile.claude_md


def test_build_profile_still_returns_none_for_an_empty_prompt(monkeypatch):
    """Pre-existing contract: no prompt at all means no profile."""
    from app.chat.agent_profile import build_profile

    _patch_bindings(monkeypatch, _editor_meta())
    assert build_profile({"id": "a1", "slug": "a", "system_prompt": "  "}) is None


def test_blank_bound_file_falls_back_to_the_stored_prompt(monkeypatch, tmp_path, caplog):
    """A whitespace-only bound file is truthy but strips to nothing. Returning
    it would suppress the fallback and leave the agent with no persona."""
    import src.initial_workspace as iw

    root = tmp_path / "iwt"
    (root / "agents").mkdir(parents=True)
    (root / "agents" / "a.md").write_text("\n   \n", encoding="utf-8")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    with caplog.at_level("WARNING"):
        assert iw.resolve_agent_prompt({"id": "a1"}) is None
    assert "empty" in caplog.text


def test_blank_bound_file_keeps_the_persona_at_the_render_site(monkeypatch, tmp_path):
    import src.initial_workspace as iw
    from app.chat.agent_profile import build_profile

    root = tmp_path / "iwt"
    (root / "agents").mkdir(parents=True)
    (root / "agents" / "a.md").write_text("   ", encoding="utf-8")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    profile = build_profile({"id": "a1", "slug": "a", "system_prompt": "STORED PERSONA"})
    assert profile is not None, "a blank bound file must not erase the agent's profile"
    assert "STORED PERSONA" in profile.claude_md


def test_undecodable_bound_file_falls_back(monkeypatch, tmp_path, caplog):
    """Bind-time validation proved the file readable THEN. A later sync can
    replace it with invalid UTF-8; the error must not escape to the caller."""
    import src.initial_workspace as iw

    root = tmp_path / "iwt"
    (root / "agents").mkdir(parents=True)
    (root / "agents" / "a.md").write_bytes(b"\xff\xfe\x00binary")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    with caplog.at_level("WARNING"):
        assert iw.resolve_agent_prompt({"id": "a1"}) is None
    assert "could not be read" in caplog.text
