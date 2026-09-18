"""Session files must list what the CONVERSATION made, not the workspace.

The drawer says "Files this conversation produced — deliverables first", and
both walkers (the host one in ``app/api/chat_session_files.py`` and the engine
one in ``app/chat/kai_engine_files.py``) skip the workspace template at the top
level so it does not bury the deliverable.

What they skipped was a HARDCODED tuple — ``WORKSPACE_LINK_ENTRIES``, the
inventory of the template this repo ships. An operator's own
``initial_workspace`` may add top-level trees this repo has never heard of, and
those fell straight through: observed on a live instance whose template ships
a ``data/`` tree (two markdown files per data package) and a ``docs/`` tree,
which filled the drawer with ~140 files the turn never wrote.

The skip set is now derived from the workspace itself, so a template can add
anything and stay out of the listing — with one refinement that matters as much
as the rule: a directory the template only RESERVED (``deliverables/`` holding
a lone ``.gitkeep``) is not template. It exists so the turn can write there,
and skipping it would hide the deliverable this listing is for.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A user workspace with both this repo's template and an operator's own."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.chat.workdir import _safe_email_dir

    ws = tmp_path / "users" / _safe_email_dir("someone@example.com") / "workspace"
    ws.mkdir(parents=True)
    # Ours.
    (ws / ".claude").mkdir()
    (ws / "CLAUDE.md").write_text("x")
    # An operator's, which this repo knows nothing about.
    (ws / "data").mkdir()
    (ws / "data" / "_brief.md").write_text("x")
    (ws / "docs").mkdir()
    (ws / "docs" / "conventions.md").write_text("x")
    return ws


def _entries():
    from app.chat.workdir import workspace_template_entries

    return workspace_template_entries("someone@example.com")


def test_our_own_template_entries_are_always_skipped():
    """Even with no workspace on disk, the shipped inventory still applies."""
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES, workspace_template_entries

    assert set(WORKSPACE_LINK_ENTRIES) <= workspace_template_entries("nobody@example.com")


def test_an_operators_own_top_level_trees_are_skipped_too(workspace):
    """The case this exists for: a template that ships more than ours does."""
    got = _entries()
    assert "data" in got, "an operator's data/ tree still lands in the drawer"
    assert "docs" in got


def test_outputs_is_never_skipped(tmp_path, monkeypatch):
    """The one name that must survive, even if a template ships it.

    ``outputs/`` is where deliverables live by convention — the workspace
    prompt says so and the agent-API harvest scans it. Excluding it because a
    template happened to create the directory would hide exactly the files the
    drawer exists to show.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.chat.workdir import _safe_email_dir, workspace_template_entries

    ws = tmp_path / "users" / _safe_email_dir("o@example.com") / "workspace"
    (ws / "outputs").mkdir(parents=True)
    assert "outputs" not in workspace_template_entries("o@example.com")


def test_a_missing_workspace_falls_back_to_the_shipped_set(tmp_path, monkeypatch):
    """Fail toward showing MORE, never toward hiding a deliverable."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES, workspace_template_entries

    assert workspace_template_entries("ghost@example.com") == frozenset(WORKSPACE_LINK_ENTRIES)


def test_an_unreadable_workspace_does_not_raise(tmp_path, monkeypatch):
    """A listing must degrade, not 500."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.chat.workdir import _safe_email_dir, workspace_template_entries

    # A FILE where the workspace directory should be: iterdir() raises.
    p = tmp_path / "users" / _safe_email_dir("odd@example.com")
    p.mkdir(parents=True)
    (p / "workspace").write_text("not a directory")
    assert workspace_template_entries("odd@example.com")  # no exception, non-empty


# ── The walkers actually use it ──────────────────────────────────────────


def test_the_host_walk_skips_an_operator_tree_but_keeps_the_deliverable(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.api.chat_session_files import _walk_session_files
    from app.chat.workdir import _safe_email_dir

    email, chat = "someone@example.com", "chat-1"
    root = tmp_path / "users" / _safe_email_dir(email)
    ws = root / "workspace"
    # The template FILLED this one, which is what makes it template (an empty
    # directory would be a reserved one — see the scaffolding tests below).
    (ws / "data").mkdir(parents=True)
    (ws / "data" / "_brief.md").write_text("reference")
    sdir = root / "sessions" / chat
    # The session carries the operator's tree and one real deliverable.
    (sdir / "data").mkdir(parents=True)
    (sdir / "data" / "_brief.md").write_text("template noise")
    (sdir / "outputs").mkdir(parents=True)
    (sdir / "outputs" / "report.md").write_text("the thing the user asked for")

    files, _ = _walk_session_files(email, chat)
    paths = [f["path"] for f in files]
    assert "outputs/report.md" in paths, "the deliverable is gone"
    assert not any(p.startswith("data/") for p in paths), f"template tree still listed: {paths}"


def test_the_engine_walk_uses_the_same_set(tmp_path, monkeypatch):
    """The two walkers must not drift — a kai session and a host session show
    the same thing, which is the reason this is one shared helper."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import app.chat.kai_engine_files as kef
    from app.chat.workdir import _safe_email_dir

    ws = tmp_path / "users" / _safe_email_dir("e@example.com") / "workspace"
    (ws / "data").mkdir(parents=True)
    (ws / "data" / "ref.md").write_text("reference")
    assert "data" in kef._template_entries_for("e@example.com")


# ── A reserved directory is not template ─────────────────────────────────


@pytest.fixture
def scaffolded(tmp_path, monkeypatch):
    """A template that RESERVES directories as well as filling them."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.chat.workdir import _safe_email_dir

    ws = tmp_path / "users" / _safe_email_dir("s@example.com") / "workspace"
    # Filled by the template — content the turn did not write.
    (ws / "data" / "pkg").mkdir(parents=True)
    (ws / "data" / "pkg" / "_brief.md").write_text("reference")
    # Reserved by the template — a place for the turn to put things.
    (ws / "deliverables").mkdir(parents=True)
    (ws / "deliverables" / ".gitkeep").write_text("")
    return ws


def test_a_filled_template_tree_is_skipped(scaffolded):
    from app.chat.workdir import workspace_template_entries

    assert "data" in workspace_template_entries("s@example.com")


def test_a_reserved_directory_is_not_skipped(scaffolded):
    """`deliverables/` holding one .gitkeep exists so the turn can write there.

    Skipping it would hide exactly what the drawer is for — the same bug one
    level in, which is why the rule is "did the template put CONTENT here",
    not "does the template know this name".
    """
    from app.chat.workdir import workspace_template_entries

    assert "deliverables" not in workspace_template_entries("s@example.com")


def test_the_walk_lists_a_file_written_into_a_reserved_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.api.chat_session_files import _walk_session_files
    from app.chat.workdir import _safe_email_dir

    email, chat = "s2@example.com", "c1"
    root = tmp_path / "users" / _safe_email_dir(email)
    (root / "workspace" / "deliverables").mkdir(parents=True)
    (root / "workspace" / "deliverables" / ".gitkeep").write_text("")
    (root / "workspace" / "data").mkdir(parents=True)
    (root / "workspace" / "data" / "ref.md").write_text("reference")

    sdir = root / "sessions" / chat
    (sdir / "deliverables").mkdir(parents=True)
    (sdir / "deliverables" / "answer.md").write_text("what the user asked for")
    (sdir / "data").mkdir(parents=True)
    (sdir / "data" / "ref.md").write_text("reference")

    files, _ = _walk_session_files(email, chat)
    paths = [f["path"] for f in files]
    assert "deliverables/answer.md" in paths, "a deliverable in a reserved dir was hidden"
    assert not any(p.startswith("data/") for p in paths)
