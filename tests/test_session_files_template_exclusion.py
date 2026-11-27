"""Session files must list what the CONVERSATION made, not the workspace.

The drawer says "Files this conversation produced — deliverables first", and
both walkers (the host one in ``app/api/chat_session_files.py`` and the engine
one in ``app/chat/kai_engine_files.py``) skip the workspace template at the top
level so it does not bury the deliverable.

What they skipped was a HARDCODED tuple — ``WORKSPACE_LINK_ENTRIES``, the
inventory of the template this repo ships. An operator's own
``initial_workspace`` may add top-level trees this repo has never heard of, and
in the ENGINE sandbox — which receives the whole template tarball — those fell
straight through: observed on a live instance whose template ships a ``data/``
tree (two markdown files per data package) and a ``docs/`` tree, which filled
the drawer with ~140 files the turn never wrote.

The engine listing's skip set is now derived from the template the engine
packs (``app.api.kai._workspace_template_root`` — the admin's synced template,
else the bundled default), so a template can add anything and stay out of the
listing — with one refinement that matters as much as the rule: a directory
the template only RESERVED (``deliverables/`` holding a lone ``.gitkeep``) is
not template. It exists so the turn can write there, and skipping it would
hide the deliverable this listing is for.

Two things the set is deliberately NOT derived from:

- The owner's per-user WORKSPACE. It is a copy that can lag the template
  (``needs_reinit`` keys on the Agnes version, not the template SHA) and it
  carries per-user files — reading it would hide a ``docs/answer.md`` after
  an operator drops ``docs/`` from the template.
- The HOST session dir. ``prepare_session_dir`` links exactly
  ``WORKSPACE_LINK_ENTRIES`` into it, so an operator's ``docs/`` never appears
  there — and when a ``docs/`` does, the turn made it. The host walk keeps the
  shipped set.
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def template(tmp_path) -> Path:
    """A workspace template with both this repo's entries and an operator's own."""
    root = tmp_path / "template"
    root.mkdir()
    # Ours.
    (root / ".claude").mkdir()
    (root / "CLAUDE.md").write_text("x")
    # An operator's, which this repo knows nothing about.
    (root / "data").mkdir()
    (root / "data" / "_brief.md").write_text("x")
    (root / "docs").mkdir()
    (root / "docs" / "conventions.md").write_text("x")
    return root


# ── A reserved directory is not template ─────────────────────────────────


@pytest.fixture
def scaffolded(tmp_path) -> Path:
    """A template that RESERVES directories as well as filling them."""
    root = tmp_path / "template"
    # Filled by the template — content the turn did not write.
    (root / "data" / "pkg").mkdir(parents=True)
    (root / "data" / "pkg" / "_brief.md").write_text("reference")
    # Reserved by the template — a place for the turn to put things.
    (root / "deliverables").mkdir(parents=True)
    (root / "deliverables" / ".gitkeep").write_text("")
    return root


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
    (ws / "scaffolds").mkdir(parents=True)
    (ws / "scaffolds" / "index.html").write_text("scaffold")
    sdir = root / "sessions" / chat
    # What the session actually holds: a shipped entry linked in, and a docs/
    # the turn wrote (nothing linked it — an operator's docs/ is never here).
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


def test_the_host_walk_lists_a_file_written_into_a_reserved_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.api.chat_session_files import _walk_session_files
    from app.chat.workdir import _safe_email_dir

    email, chat = "s2@example.com", "c1"
    root = tmp_path / "users" / _safe_email_dir(email)
    (root / "workspace" / "snapshots").mkdir(parents=True)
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
