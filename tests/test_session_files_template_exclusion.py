"""Session files must list what the CONVERSATION made, not the workspace.

The drawer says "Files this conversation produced — deliverables first", and
both walkers (the host one in ``app/api/chat_session_files.py`` and the engine
one in ``app/chat/kai_engine_files.py``) skip the workspace template at the top
level so it does not bury the deliverable.

What they skipped was a HARDCODED tuple — ``WORKSPACE_LINK_ENTRIES``, the
inventory of the template this repo ships. An operator's own
``initial_workspace`` may add top-level trees this repo has never heard of, and
in the ENGINE sandbox — which receives the whole workspace tarball — those fell
straight through: observed on a live instance whose template ships a ``data/``
tree (two markdown files per data package) and a ``docs/`` tree, which filled
the drawer with ~140 files the turn never wrote.

The engine listing's skip set is now derived from the workspace itself, so a
template can add anything and stay out of the listing — with one refinement
that matters as much as the rule: a directory the template only RESERVED
(``deliverables/`` holding a lone ``.gitkeep``) is not template. It exists so
the turn can write there, and skipping it would hide the deliverable this
listing is for.

The HOST walk keeps the shipped set on purpose. ``prepare_session_dir`` links
exactly ``WORKSPACE_LINK_ENTRIES`` into a host session dir, so an operator's
``docs/`` never appears there — and when a ``docs/`` does, the turn made it.
Applying the derived set there would hide a real ``docs/report.md``.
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


def test_the_host_walk_lists_a_turn_made_tree_that_shares_a_template_name(tmp_path, monkeypatch):
    """A host session dir inherits only the shipped entries (linked by
    ``prepare_session_dir``), never an operator's own tree — so a top-level
    ``docs/`` in a host session can only be the turn's. The shipped entries
    are still skipped; the turn's ``docs/report.md`` must survive."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.api.chat_session_files import _walk_session_files
    from app.chat.workdir import _safe_email_dir

    email, chat = "someone@example.com", "chat-1"
    root = tmp_path / "users" / _safe_email_dir(email)
    ws = root / "workspace"
    # The operator's template ships a docs/ tree; the derived (engine) set
    # therefore contains "docs".
    (ws / "docs").mkdir(parents=True)
    (ws / "docs" / "conventions.md").write_text("reference")
    (ws / "scaffolds").mkdir()
    (ws / "scaffolds" / "index.html").write_text("scaffold")
    sdir = root / "sessions" / chat
    # What the session actually holds: a shipped entry linked in, and a docs/
    # the turn wrote (nothing linked it — the template's docs/ is not here).
    sdir.mkdir(parents=True)
    (sdir / "scaffolds").symlink_to(ws / "scaffolds")
    (sdir / "docs").mkdir()
    (sdir / "docs" / "report.md").write_text("the thing the user asked for")
    (sdir / "outputs").mkdir()
    (sdir / "outputs" / "chart.png").write_bytes(b"png")

    files, _ = _walk_session_files(email, chat)
    paths = [f["path"] for f in files]
    assert "docs/report.md" in paths, f"the turn's own docs/ was hidden as template: {paths}"
    assert "outputs/chart.png" in paths
    assert not any(p.startswith("scaffolds/") for p in paths), f"shipped template listed: {paths}"


def test_the_engine_walk_derives_its_set_from_the_workspace(tmp_path, monkeypatch):
    """The engine sandbox holds the WHOLE workspace, template trees included,
    so its skip set is the derived one — the operator's trees too."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import app.chat.kai_engine_files as kef
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES, _safe_email_dir

    ws = tmp_path / "users" / _safe_email_dir("e@example.com") / "workspace"
    (ws / "data").mkdir(parents=True)
    (ws / "data" / "ref.md").write_text("reference")
    got = kef._template_entries_for("e@example.com")
    assert "data" in got
    assert set(WORKSPACE_LINK_ENTRIES) <= got
    # A caller that does not know the owner gets the shipped floor, no more.
    assert kef._template_entries_for(None) == frozenset(WORKSPACE_LINK_ENTRIES)


def test_an_unreadable_template_tree_still_counts_as_template(tmp_path, monkeypatch):
    """``os.walk`` swallows a directory it cannot list unless told otherwise
    and yields nothing for it — which would read as "no content, so reserved"
    and put an operator's whole tree back into the drawer. The walk must
    surface the error so the unreadable tree is treated as template."""
    import os

    from app.chat import workdir

    real_walk = os.walk

    def _walk_that_cannot_list(top, *args, onerror=None, **kwargs):
        if onerror is not None:
            onerror(PermissionError(13, "Permission denied", str(top)))
        # Exactly what os.walk does after reporting: nothing.
        return iter(())

    monkeypatch.setattr(workdir.os, "walk", _walk_that_cannot_list)
    assert workdir._is_template_dir(tmp_path) is True
    monkeypatch.setattr(workdir.os, "walk", real_walk)
    # And the readable case still tells reserved from filled.
    (tmp_path / "reserved").mkdir()
    (tmp_path / "reserved" / ".gitkeep").write_text("")
    assert workdir._is_template_dir(tmp_path / "reserved") is False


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


def test_the_host_walk_lists_a_file_written_into_a_reserved_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.api.chat_session_files import _walk_session_files
    from app.chat.workdir import _safe_email_dir

    email, chat = "s2@example.com", "c1"
    root = tmp_path / "users" / _safe_email_dir(email)
    (root / "workspace" / "deliverables").mkdir(parents=True)
    (root / "workspace" / "deliverables" / ".gitkeep").write_text("")
    (root / "workspace" / "snapshots").mkdir()
    (root / "workspace" / "snapshots" / "old.parquet").write_bytes(b"x")

    sdir = root / "sessions" / chat
    sdir.mkdir(parents=True)
    (sdir / "snapshots").symlink_to(root / "workspace" / "snapshots")
    (sdir / "deliverables").mkdir()
    (sdir / "deliverables" / "answer.md").write_text("what the user asked for")

    files, _ = _walk_session_files(email, chat)
    paths = [f["path"] for f in files]
    assert "deliverables/answer.md" in paths, "a deliverable in a reserved dir was hidden"
    assert not any(p.startswith("snapshots/") for p in paths)
