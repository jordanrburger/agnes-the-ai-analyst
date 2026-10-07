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


def test_our_own_template_entries_are_always_skipped(tmp_path):
    """Even with an empty template on disk, the shipped inventory still applies."""
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES, template_workspace_entries

    assert set(WORKSPACE_LINK_ENTRIES) <= template_workspace_entries(tmp_path)


def test_an_operators_own_top_level_trees_are_skipped_too(template):
    """The case this exists for: a template that ships more than ours does."""
    from app.chat.workdir import template_workspace_entries

    got = template_workspace_entries(template)
    assert "data" in got, "an operator's data/ tree still lands in the drawer"
    assert "docs" in got
    assert "CLAUDE.md" in got


def test_outputs_is_never_skipped(tmp_path):
    """The one name that must survive, even if a template ships it.

    ``outputs/`` is where deliverables live by convention — the workspace
    prompt says so and the agent-API harvest scans it. Excluding it because a
    template happened to create the directory would hide exactly the files the
    drawer exists to show.
    """
    from app.chat.workdir import template_workspace_entries

    (tmp_path / "outputs").mkdir()
    (tmp_path / "outputs" / "example.md").write_text("shipped example")
    assert "outputs" not in template_workspace_entries(tmp_path)


def test_a_missing_template_falls_back_to_the_shipped_set(tmp_path):
    """Fail toward showing MORE, never toward hiding a deliverable."""
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES, template_workspace_entries

    assert template_workspace_entries(tmp_path / "ghost") == frozenset(WORKSPACE_LINK_ENTRIES)


def test_an_unreadable_template_root_does_not_raise(tmp_path):
    """A listing must degrade, not 500."""
    from app.chat.workdir import template_workspace_entries

    # A FILE where the template directory should be: iterdir() raises.
    p = tmp_path / "template"
    p.write_text("not a directory")
    assert template_workspace_entries(p)  # no exception, non-empty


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


def test_a_filled_template_tree_is_skipped(scaffolded):
    from app.chat.workdir import template_workspace_entries

    assert "data" in template_workspace_entries(scaffolded)


def test_a_reserved_directory_is_not_skipped(scaffolded):
    """`deliverables/` holding one .gitkeep exists so the turn can write there.

    Skipping it would hide exactly what the drawer is for — the same bug one
    level in, which is why the rule is "did the template put CONTENT here",
    not "does the template know this name".
    """
    from app.chat.workdir import template_workspace_entries

    assert "deliverables" not in template_workspace_entries(scaffolded)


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


# ── The walkers actually use it ──────────────────────────────────────────


def test_the_engine_walk_derives_its_set_from_the_packed_template(scaffolded, monkeypatch):
    """The engine sandbox holds the WHOLE template, so its skip set is the
    derived one — read from the tree the archive packs, not from anyone's
    workspace — minus the names the archive itself never ships."""
    import app.chat.kai_engine_files as kef
    from app.api import kai
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES

    (scaffolded / "docker-sandbox").mkdir()
    (scaffolded / "docker-sandbox" / "Dockerfile").write_text("FROM scratch")
    monkeypatch.setattr(kai, "_workspace_template_root", lambda: scaffolded)
    got = kef._template_entries_for()
    assert "data" in got
    assert "deliverables" not in got
    assert set(WORKSPACE_LINK_ENTRIES) <= got
    # Dropped by the archive, so it never reaches the sandbox: a directory of
    # that name there can only be the turn's.
    assert "docker-sandbox" not in got


def test_the_engine_walk_ignores_the_owners_workspace(tmp_path, monkeypatch):
    """A stale per-user workspace must not decide what the engine hides: the
    operator dropped ``docs/`` from the template, this owner's workspace still
    carries the old copy, and the turn wrote ``docs/answer.md`` in the fresh
    sandbox — ``docs`` must NOT be in the skip set."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import app.chat.kai_engine_files as kef
    from app.api import kai
    from app.chat.workdir import _safe_email_dir

    ws = tmp_path / "users" / _safe_email_dir("e@example.com") / "workspace"
    (ws / "docs").mkdir(parents=True)
    (ws / "docs" / "conventions.md").write_text("stale copy of a tree the template no longer ships")
    template = tmp_path / "template"
    (template / "data").mkdir(parents=True)
    (template / "data" / "ref.md").write_text("reference")
    monkeypatch.setattr(kai, "_workspace_template_root", lambda: template)
    got = kef._template_entries_for()
    assert "docs" not in got
    assert "data" in got


def test_the_engine_walk_falls_back_when_the_template_cannot_be_resolved(monkeypatch):
    import app.chat.kai_engine_files as kef
    from app.api import kai
    from app.chat.workdir import WORKSPACE_LINK_ENTRIES

    def _boom():
        raise RuntimeError("no template")

    monkeypatch.setattr(kai, "_workspace_template_root", _boom)
    assert kef._template_entries_for() == frozenset(WORKSPACE_LINK_ENTRIES) | {"semantic"}


def test_the_rendered_semantic_cache_is_not_listed_as_session_output(scaffolded, monkeypatch):
    import app.chat.kai_engine_files as kef
    from app.api import kai

    monkeypatch.setattr(kai, "_workspace_template_root", lambda: scaffolded)
    assert "semantic" in kef._template_entries_for()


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
