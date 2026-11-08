"""#2293 — corporate memory reaches a chat sandbox, not only `agnes pull`.

An admin curates the library, approves an item, marks it *required* and grants
its domain to a group. On a laptop `agnes pull` writes it into
`<workspace>/.claude/rules/km_*.md`, which Claude Code loads at session start.
In the web chat nothing wrote those files and the sandbox is told never to run
`agnes pull` — so "required" was required for analysts on a laptop and inert
for everyone on the surface most users are on, while `GET /api/stack` reported
the domain `materialized: true`.

Three layers are pinned here, because the gap was in the seams between them:

1. the shared renderer (`src/memory_rules.py`) both surfaces write through;
2. the server-side selection (`app/chat/memory_rules.py`), which must be the
   same RBAC answer `GET /api/memory/bundle` gives the same caller;
3. the native delivery seam (`WorkdirManager`), where the files have to land
   early enough — and on EVERY convergence, not only at workspace init.

The embedded engine's half of layer 3 (the workspace tarball) lives beside its
own harness in `tests/test_kai_host.py`.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

import pytest
from filelock import FileLock

from app.chat.memory_rules import materialize_memory_rules, render_memory_rule_files
from app.chat.persistence import ChatRepository
from app.chat.workdir import WorkdirManager
from src.memory_rules import (
    WRITER_PULL,
    WRITER_SANDBOX,
    render_rule_files,
    write_rule_files,
)
from tests._system_db import migrated_system_db

REQUIRED = {"id": "ki_req1", "title": "Revenue rule", "content": "Exclude test accounts."}
APPROVED = {"id": "ki_ok1", "title": "Naming", "content": "Prefix staging tables with stg_."}


# ---------------------------------------------------------------------------
# 1. the shared renderer — one module, both surfaces
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tier", ["required", "approved"])
def test_a_note_with_no_body_does_not_take_the_whole_bundle_down(tier):
    """`knowledge_items.content` is nullable — only `title` is NOT NULL — and
    `item.get("content", "")` does not defend against that: the default applies
    to a MISSING key, not to a key holding None. One such row made the renderer
    raise, and every caller answers a raise by dropping the bundle, so a single
    contentless note silently cost a chat session every rule it had and failed
    `agnes pull`'s memory-bundle stage. (Devin Review on this PR.)"""
    item = {"id": "ki_empty", "title": "Has no body", "content": None}
    args = ([item], []) if tier == "required" else ([], [item])

    files = render_rule_files(*args, writer=WRITER_SANDBOX)

    assert files, "a contentless note must not take the other notes with it"
    text = next(iter(files.values()))
    assert "Has no body" in text, "the heading still names the note"


def test_a_contentless_note_does_not_hide_the_notes_beside_it():
    files = render_rule_files(
        [{"id": "ki_empty", "title": "No body", "content": None}, REQUIRED],
        [{"id": "ki_e2", "title": "Also none", "content": None}, APPROVED],
        writer=WRITER_SANDBOX,
    )
    assert set(files) == {"km_ki_empty.md", "km_ki_req1.md", "km_approved.md"}
    assert "Exclude test accounts." in files["km_ki_req1.md"]
    assert "Prefix staging tables with stg_." in files["km_approved.md"]


def test_an_unsafe_item_id_is_skipped_rather_than_sanitized():
    """The id is a filename on one surface and a tar arcname on the other;
    an escaping scheme is a thing to get subtly wrong, so a bad id contributes
    no file at all."""
    files = render_rule_files(
        [{"id": "../../etc/passwd", "title": "T", "content": "C"}, REQUIRED],
        [],
        writer=WRITER_SANDBOX,
    )
    assert set(files) == {"km_ki_req1.md"}


def test_the_two_surfaces_differ_only_in_the_sentence_that_names_the_writer(tmp_path):
    """The whole point of the shared module: a note must read identically
    wherever an agent meets it. The one honest difference is who wrote the file
    and when it is regenerated — on a laptop the reader can re-run the writer,
    in a sandbox they cannot."""
    laptop = render_rule_files([REQUIRED], [APPROVED], writer=WRITER_PULL)
    sandbox = render_rule_files([REQUIRED], [APPROVED], writer=WRITER_SANDBOX)

    assert set(laptop) == set(sandbox)
    for name, text in laptop.items():
        assert text.replace(WRITER_PULL, "") == sandbox[name].replace(WRITER_SANDBOX, "")


def test_an_empty_bundle_still_prunes_a_directory_that_exists(tmp_path):
    """Revoking the last required item is exactly when the stale file has to
    go. An earlier version returned before the prune on an empty bundle, so a
    workspace that had once received rules kept them forever."""
    rules = tmp_path / ".claude" / "rules"
    write_rule_files(rules, render_rule_files([REQUIRED], [], writer=WRITER_SANDBOX))
    assert write_rule_files(rules, {}) == 0
    assert not (rules / "km_ki_req1.md").exists()
    assert rules.is_dir(), "an existing directory is pruned, not removed"


def test_a_convergence_rewrites_only_the_files_that_changed(tmp_path):
    rules = tmp_path / ".claude" / "rules"
    first = render_rule_files([dict(REQUIRED, id="ki_a"), dict(REQUIRED, id="ki_b")], [], writer=WRITER_SANDBOX)
    write_rule_files(rules, first)
    for path in rules.glob("km_*.md"):
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))

    assert write_rule_files(rules, first) == 2
    assert {p.stat().st_mtime_ns for p in rules.glob("km_*.md")} == {1_000_000_000}

    second = render_rule_files(
        [dict(REQUIRED, id="ki_a", content="NEW"), dict(REQUIRED, id="ki_b")], [], writer=WRITER_SANDBOX
    )
    write_rule_files(rules, second)
    assert (rules / "km_ki_a.md").read_text(encoding="utf-8") == second["km_ki_a.md"]
    assert (rules / "km_ki_a.md").stat().st_mtime_ns != 1_000_000_000
    assert (rules / "km_ki_b.md").stat().st_mtime_ns == 1_000_000_000


class TestConcurrentConvergences:
    """One chat workspace is shared by every session of that user, and every
    spawn converges it — so two convergences genuinely overlap. Per-file
    atomicity is not enough, because this updates a SET: unserialized, each
    prune ran against its own snapshot and the directory could end up holding
    neither writer's files. (Devin Review on this PR.)"""

    def _writer(self, rules: Path, files: dict[str, str], barrier, errors: list):
        def run():
            try:
                barrier.wait(timeout=10)
                write_rule_files(rules, files)
            except Exception as exc:  # noqa: BLE001 — reported to the main thread, not re-raised
                errors.append(exc)

        return run

    def test_two_convergences_leave_one_whole_set_never_a_mix(self, tmp_path):
        import threading

        rules = tmp_path / ".claude" / "rules"
        a = render_rule_files([dict(REQUIRED, id="ki_a")], [], writer=WRITER_SANDBOX)
        b = render_rule_files([dict(REQUIRED, id="ki_b")], [], writer=WRITER_SANDBOX)

        errors: list = []
        barrier = threading.Barrier(2)
        threads = [
            threading.Thread(target=self._writer(rules, a, barrier, errors)),
            threading.Thread(target=self._writer(rules, b, barrier, errors)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert errors == []
        landed = sorted(p.name for p in rules.glob("km_*.md"))
        assert landed in (["km_ki_a.md"], ["km_ki_b.md"]), (
            f"the directory must hold exactly one writer's whole set, got {landed}"
        )

    def test_the_loser_skips_rather_than_racing(self, tmp_path, monkeypatch):
        """Contention is answered by keeping what is on disk: a half-applied
        set is worth less than another convergence's view of the same bundle
        seconds earlier, and the next spawn converges again."""
        import src.memory_rules as memrules

        rules = tmp_path / ".claude" / "rules"
        write_rule_files(rules, render_rule_files([REQUIRED], [], writer=WRITER_SANDBOX))

        held = FileLock(str(rules.parent / memrules._LOCK_FILENAME))
        monkeypatch.setattr(memrules, "_LOCK_TIMEOUT_SECONDS", 0.2)
        with held:
            assert write_rule_files(rules, {"km_other.md": "other\n"}) == 0

        assert (rules / "km_ki_req1.md").exists(), "the previous set must survive a skipped write"
        assert not (rules / "km_other.md").exists()

    def test_a_concurrent_temp_file_cannot_be_blended_into_a_rule(self, tmp_path):
        """Temp names carry pid + a random suffix. A fixed `.<name>.tmp` is a
        second shared resource, and where the advisory lock is weak (a network
        mount) two writers would interleave INTO it and publish a blend."""
        seen: list[str] = []
        real_replace = os.replace

        def spy(src, dst):
            seen.append(Path(src).name)
            return real_replace(src, dst)

        with mock.patch.object(os, "replace", spy):
            write_rule_files(
                tmp_path / ".claude" / "rules",
                render_rule_files([REQUIRED], [APPROVED], writer=WRITER_SANDBOX),
            )

        assert len(seen) == 2
        assert all(str(os.getpid()) in name for name in seen), seen
        assert len(set(seen)) == 2


def test_a_write_that_runs_out_of_room_leaves_the_previous_set_whole(tmp_path):
    """The set is staged before anything visible changes, so the likely
    failure — no room for the new content partway through — cannot leave new
    `km_a.md` beside stale `km_b.md`, a mix that never existed in the library
    and would be delivered as standing rules. (Devin Review on this PR.)"""
    rules = tmp_path / ".claude" / "rules"
    first = render_rule_files([dict(REQUIRED, id="ki_a"), dict(REQUIRED, id="ki_b")], [], writer=WRITER_SANDBOX)
    write_rule_files(rules, first)
    before = {p.name: p.read_text() for p in rules.glob("km_*.md")}
    assert set(before) == {"km_ki_a.md", "km_ki_b.md"}

    real_write_text = Path.write_text
    calls = {"n": 0}

    def flaky(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(28, "No space left on device")
        return real_write_text(self, *args, **kwargs)

    second = render_rule_files(
        [dict(REQUIRED, id="ki_a", content="NEW"), dict(REQUIRED, id="ki_c")], [], writer=WRITER_SANDBOX
    )
    with mock.patch.object(Path, "write_text", flaky):
        assert write_rule_files(rules, second) == 0

    after = {p.name: p.read_text() for p in rules.glob("km_*.md")}
    assert after == before, "a failed convergence must leave the previous set exactly as it was"
    assert not list(rules.glob(".*.tmp")), "a failed write must not leave a temp file behind"


def test_a_write_that_fails_midway_leaves_no_temp_file(tmp_path):
    """`write_text` can create the file and THEN raise (no space left), so the
    temp path has to be recorded before the write — one the cleanup never
    learned about survives every future convergence. (Devin Review on this
    PR.)"""
    rules = tmp_path / ".claude" / "rules"
    real_write_text = Path.write_text

    def partial_then_fail(self, *args, **kwargs):
        real_write_text(self, "half a file", encoding="utf-8")
        raise OSError(28, "No space left on device")

    with mock.patch.object(Path, "write_text", partial_then_fail):
        assert write_rule_files(rules, render_rule_files([REQUIRED], [], writer=WRITER_SANDBOX)) == 0

    assert not list(rules.glob(".*.tmp")), "the partially-written temp file must be cleaned up"
    assert not list(rules.glob("km_*.md"))


def test_a_foreign_file_in_the_directory_survives(tmp_path):
    """`ka_*.md` (maintained digests) and `access_policies.md` share this
    directory and have their own writers — pruning is scoped to `km_*.md`."""
    rules = tmp_path / ".claude" / "rules"
    rules.mkdir(parents=True)
    (rules / "ka_sales.md").write_text("digest", encoding="utf-8")
    write_rule_files(rules, render_rule_files([REQUIRED], [], writer=WRITER_SANDBOX))
    assert (rules / "ka_sales.md").read_text() == "digest"


# ---------------------------------------------------------------------------
# 2. the server-side selection — same RBAC answer as GET /api/memory/bundle
# ---------------------------------------------------------------------------


def test_an_unknown_user_is_unknown_not_empty(seeded_app):
    """``None`` (unknown), never ``{}`` (genuinely no memory) — the empty dict
    is what prunes the files on disk."""
    assert render_memory_rule_files("nobody@test.com") is None


def test_a_broken_selection_costs_the_memory_not_the_session(seeded_app, monkeypatch):
    """Never raises into spawn — the same posture as the agent-memory seam
    next door."""
    import app.api.memory as memory_api

    def _boom(*a, **kw):
        raise RuntimeError("repo down")

    monkeypatch.setattr(memory_api, "build_agent_bundle", _boom)
    assert render_memory_rule_files("analyst@test.com") is None


def test_a_failed_render_does_not_strip_the_rules_already_on_disk(seeded_app, monkeypatch, tmp_path):
    """A query that times out must not be read as "this user has no corporate
    memory" — that would prune a working set off disk. The rules stay until a
    render actually succeeds."""
    import app.api.memory as memory_api

    rules = tmp_path / ".claude" / "rules"
    write_rule_files(rules, render_rule_files([], [APPROVED], writer=WRITER_SANDBOX))
    monkeypatch.setattr(memory_api, "build_agent_bundle", lambda *a, **kw: 1 / 0)
    assert materialize_memory_rules("analyst@test.com", tmp_path) == 0
    assert (rules / "km_approved.md").exists()


def test_an_empty_bundle_empties_an_existing_rules_directory(seeded_app, tmp_path):
    """The other half of the same distinction: an EMPTY bundle is an answer,
    and it has to take the stale file with it."""
    rules = tmp_path / ".claude" / "rules"
    write_rule_files(rules, render_rule_files([], [APPROVED], writer=WRITER_SANDBOX))
    assert materialize_memory_rules("analyst@test.com", tmp_path) == 0
    assert not (rules / "km_approved.md").exists()


# ---------------------------------------------------------------------------
# 3. the native seam — WorkdirManager converges the workspace
# ---------------------------------------------------------------------------


@pytest.fixture
def workdir(tmp_path):
    """A WorkdirManager plus a recording corporate-memory hook."""
    conn = migrated_system_db()
    bundled = tmp_path / "bundled"
    (bundled / ".claude").mkdir(parents=True)
    (bundled / "CLAUDE.md").write_text("bundled", encoding="utf-8")

    calls: list[tuple[str, Path]] = []
    state: dict[str, dict[str, str]] = {"files": {"km_ki_a.md": "rule A\n"}}

    def hook(user_email: str, workspace: Path) -> int:
        calls.append((user_email, workspace))
        return write_rule_files(workspace / ".claude" / "rules", state["files"])

    def build(**overrides):
        kwargs = {
            "data_dir": tmp_path / "data",
            "repo": ChatRepository(conn),
            "bundled_template_dir": bundled,
            "server_url": "https://example",
            "agnes_version": "0.1.0",
            "get_marketplace_sha": lambda: "sha-1",
            "get_template_status": lambda: None,
            "materialize_memory_rules": hook,
        }
        kwargs.update(overrides)
        return WorkdirManager(**kwargs)

    yield {"build": build, "calls": calls, "state": state}
    conn.close()


def _rules(mgr: WorkdirManager, email: str) -> Path:
    return mgr.user_workspace(email) / ".claude" / "rules"


def test_a_fresh_workspace_gets_the_rules(workdir):
    mgr = workdir["build"]()
    mgr.ensure_user_workdir("u@x")
    assert (_rules(mgr, "u@x") / "km_ki_a.md").read_text() == "rule A\n"


def test_an_already_current_workspace_gets_them_too(workdir):
    """The bug class the marketplace reconcile already had: an admin marking
    an item required changes nothing `needs_reinit` compares, so a convergence
    that skips run_init must still converge the memory — otherwise the item
    waits for the next Agnes upgrade."""
    mgr = workdir["build"]()
    mgr.ensure_user_workdir("u@x")
    assert not mgr.needs_reinit("u@x")

    workdir["state"]["files"] = {"km_ki_b.md": "rule B\n"}
    mgr.ensure_user_workdir("u@x")

    assert len(workdir["calls"]) == 2
    assert (_rules(mgr, "u@x") / "km_ki_b.md").exists()
    assert not (_rules(mgr, "u@x") / "km_ki_a.md").exists(), "a revoked item must leave"


def test_no_hook_configured_leaves_the_tree_alone(workdir):
    """A half-configured manager must not prune rules it cannot re-render."""
    mgr = workdir["build"](materialize_memory_rules=None)
    mgr.ensure_user_workdir("u@x")
    stray = _rules(mgr, "u@x")
    stray.mkdir(parents=True, exist_ok=True)
    (stray / "km_old.md").write_text("kept", encoding="utf-8")
    mgr.ensure_user_workdir("u@x")
    assert (stray / "km_old.md").read_text() == "kept"
    assert workdir["calls"] == []


def test_a_failing_hook_does_not_deny_the_session(workdir):
    def boom(user_email, workspace):
        raise RuntimeError("bundle unavailable")

    mgr = workdir["build"](materialize_memory_rules=boom)
    assert mgr.ensure_user_workdir("u@x").is_dir()


def test_the_rules_reach_a_plain_session_directory(workdir):
    """A plain session symlinks `.claude` from the workspace, so one write
    reaches every session of that user."""
    mgr = workdir["build"]()
    mgr.ensure_user_workdir("u@x")
    sdir = mgr.prepare_session_dir("u@x", "chat-1")
    assert (sdir / ".claude" / "rules" / "km_ki_a.md").read_text() == "rule A\n"


def test_the_rules_reach_a_profiled_session_directory(workdir):
    """A profiled (agent persona) session COPIES `.claude` instead — the copy
    happens after the convergence, so the rules are in it."""
    from app.chat.profiles import ChatProfile

    mgr = workdir["build"]()
    mgr.ensure_user_workdir("u@x")
    profile = ChatProfile(
        slug="p",
        claude_md="persona",
        skill_name="agnes-agent-context",
        skill_body="skill",
    )
    sdir = mgr.prepare_session_dir("u@x", "chat-2", profile=profile)
    assert not (sdir / ".claude").is_symlink()
    assert (sdir / ".claude" / "rules" / "km_ki_a.md").read_text() == "rule A\n"


# ---------------------------------------------------------------------------
# 4. the native seam, narrowed — a scoped agent session must not READ the
#    caller-wide set the shared workspace holds
# ---------------------------------------------------------------------------


def test_a_narrowed_session_gets_its_own_copy_of_the_rules(workdir):
    """`override_session_memory_rules` forces `.claude` to a COPY first. In a
    plain session it is a symlink into the shared workspace, so writing the
    agent's narrower set through it would replace every OTHER session's rules
    with this agent's."""
    mgr = workdir["build"]()
    mgr.ensure_user_workdir("u@x")
    sdir = mgr.prepare_session_dir("u@x", "chat-scoped")
    assert (sdir / ".claude").is_symlink(), "the plain session starts out linked"

    written = mgr.override_session_memory_rules(sdir, "u@x", {"km_narrow.md": "narrow\n"})

    assert written == 1
    assert not (sdir / ".claude").is_symlink(), "the session must own its .claude before writing"
    assert (sdir / ".claude" / "rules" / "km_narrow.md").read_text() == "narrow\n"
    assert not (sdir / ".claude" / "rules" / "km_ki_a.md").exists(), "the caller-wide rule must be pruned"
    # The user's own workspace is untouched — their plain sessions still read it.
    assert (_rules(mgr, "u@x") / "km_ki_a.md").read_text() == "rule A\n"


def test_an_empty_narrowed_set_removes_the_callers_rules_from_the_session(workdir):
    """An agent whose scope reaches no corporate memory is a real answer, and
    it has to take the copied-in rules with it — otherwise the narrowing is
    exactly backwards for the agent that was scoped hardest."""
    mgr = workdir["build"]()
    mgr.ensure_user_workdir("u@x")
    sdir = mgr.prepare_session_dir("u@x", "chat-empty")

    assert mgr.override_session_memory_rules(sdir, "u@x", {}) == 0
    assert not list((sdir / ".claude" / "rules").glob("km_*.md"))
    assert (_rules(mgr, "u@x") / "km_ki_a.md").exists(), "the workspace copy survives"


def test_a_profiled_session_is_already_a_copy_and_stays_one(workdir):
    from app.chat.profiles import ChatProfile

    mgr = workdir["build"]()
    mgr.ensure_user_workdir("u@x")
    profile = ChatProfile(slug="p", claude_md="persona", skill_name="agnes-agent-context", skill_body="skill")
    sdir = mgr.prepare_session_dir("u@x", "chat-prof", profile=profile)
    assert not (sdir / ".claude").is_symlink()

    mgr.override_session_memory_rules(sdir, "u@x", {"km_narrow.md": "narrow\n"})

    assert (sdir / ".claude" / "rules" / "km_narrow.md").exists()
    assert not (sdir / ".claude" / "rules" / "km_ki_a.md").exists()
    assert (_rules(mgr, "u@x") / "km_ki_a.md").exists()


def test_the_spawn_seam_narrows_a_scoped_agents_session(workdir, seeded_app, monkeypatch):
    """`ChatManager._narrow_session_memory_rules` is what connects the two
    halves: the workspace holds the USER's rules, and a session whose identity
    narrows gets its own, narrower copy before the sandbox ever reads them.

    Driven unbound against a stub `self` — the method reaches only
    `self._workdir_mgr`, and building a whole ChatManager would test the
    fixture rather than the seam."""
    from types import SimpleNamespace

    import src.repositories as repos
    from app.chat.manager import ChatManager

    mgr = workdir["build"]()
    mgr.ensure_user_workdir("admin@test.com")
    sdir = mgr.prepare_session_dir("admin@test.com", "chat-agent")
    assert (sdir / ".claude" / "rules" / "km_ki_a.md").exists(), "the caller-wide set is what it starts from"

    conn_admin = {"id": "admin1", "email": "admin@test.com"}
    scoped_agent = {
        "id": "ag_s",
        "deleted_at": None,
        "owner_user_id": "admin1",
        "tables_mode": "all",
        "plugins_mode": "all",
        "connections_mode": "all",
        "memory_mode": "selected",
    }
    monkeypatch.setattr(repos, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _i, include_managed=False: scoped_agent))
    monkeypatch.setattr(
        repos,
        "users_repo",
        lambda: SimpleNamespace(get_by_email=lambda _e: conn_admin, get_by_id=lambda _i: conn_admin),
    )
    monkeypatch.setattr(
        "src.agent_scope_intersection.resolve_agent_authority",
        lambda _a, *_args, **_kw: {"memory_domain": frozenset()},
    )

    session = SimpleNamespace(
        id="chat-agent", user_email="admin@test.com", agent_id="ag_s", is_co_session=False, started_at=None
    )
    ChatManager._narrow_session_memory_rules(SimpleNamespace(_workdir_mgr=mgr), session, scoped_agent, sdir)

    assert not (sdir / ".claude").is_symlink(), "the narrowed session owns its .claude"
    assert not list((sdir / ".claude" / "rules").glob("km_*.md")), "the caller-wide rules must be gone"
    assert (_rules(mgr, "admin@test.com") / "km_ki_a.md").exists(), "the user's own workspace is untouched"


def test_a_passthrough_agent_is_left_on_the_shared_workspace_set(workdir, seeded_app, monkeypatch):
    """Its authority IS the caller's, so the workspace set is already right and
    copying `.claude` per session would buy nothing."""
    from types import SimpleNamespace

    import src.repositories as repos
    from app.chat.manager import ChatManager

    mgr = workdir["build"]()
    mgr.ensure_user_workdir("admin@test.com")
    sdir = mgr.prepare_session_dir("admin@test.com", "chat-pass")

    owner = {"id": "admin1", "email": "admin@test.com"}
    passthrough = {
        "id": "ag_p",
        "deleted_at": None,
        "owner_user_id": "admin1",
        "tables_mode": "all",
        "plugins_mode": "all",
        "connections_mode": "all",
        "memory_mode": "all",
    }
    monkeypatch.setattr(repos, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _i, include_managed=False: passthrough))
    monkeypatch.setattr(
        repos, "users_repo", lambda: SimpleNamespace(get_by_email=lambda _e: owner, get_by_id=lambda _i: owner)
    )

    session = SimpleNamespace(
        id="chat-pass", user_email="admin@test.com", agent_id="ag_p", is_co_session=False, started_at=None
    )
    ChatManager._narrow_session_memory_rules(SimpleNamespace(_workdir_mgr=mgr), session, passthrough, sdir)

    assert (sdir / ".claude").is_symlink(), "an unnarrowed session keeps the shared workspace link"
    assert (sdir / ".claude" / "rules" / "km_ki_a.md").exists()
    from app.chat.memory_rules import links_user_rules

    assert links_user_rules(session), "a passthrough session of the agent's owner links the user's workspace rules"


def test_a_failed_narrowing_withholds_the_callers_rules(workdir, seeded_app, monkeypatch):
    from types import SimpleNamespace

    import src.repositories as repos
    from app.chat.manager import ChatManager

    mgr = workdir["build"]()
    mgr.ensure_user_workdir("admin@test.com")
    sdir = mgr.prepare_session_dir("admin@test.com", "chat-broken")
    assert (sdir / ".claude" / "rules" / "km_ki_a.md").exists()

    def _boom():
        raise RuntimeError("users table unreachable")

    monkeypatch.setattr(repos, "users_repo", _boom)

    session = SimpleNamespace(
        id="chat-broken", user_email="admin@test.com", agent_id="ag_s", is_co_session=False, started_at=None
    )
    ChatManager._narrow_session_memory_rules(SimpleNamespace(_workdir_mgr=mgr), session, {"id": "ag_s"}, sdir)

    assert not (sdir / ".claude").is_symlink()
    assert not list((sdir / ".claude" / "rules").glob("km_*.md"))
    assert (_rules(mgr, "admin@test.com") / "km_ki_a.md").exists(), "the user's own workspace is untouched"


def test_the_spawn_path_withholds_caller_wide_memory_before_the_provider_reads_it(workdir, seeded_app):
    import asyncio
    from types import SimpleNamespace

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.types import Surface
    from src.repositories import agents_repo

    agent_id = "spawn-memory-scoped"
    agents_repo().create(
        id=agent_id,
        owner_user_id="analyst1",
        name="Scoped memory",
        slug="spawn-memory-scoped",
        memory_mode="selected",
    )
    workspace = workdir["build"](native_session_context=False)
    session = workspace._repo.create_session(user_email="analyst@test.com", surface=Surface.WEB, agent_id=agent_id)
    workspace.ensure_user_workdir(session.user_email)
    directory = workspace.prepare_session_dir(session.user_email, session.id)
    assert (directory / ".claude" / "rules" / "km_ki_a.md").read_text() == "rule A\n"
    observed = []

    class SpawnBoundaryReached(Exception):
        pass

    async def spawn(*, workdir, env, argv, **kwargs):
        assert env["AGNES_SESSION_ID"] == session.id
        assert not (workdir / ".claude").is_symlink()
        observed.append({path.name: path.read_text() for path in (workdir / ".claude" / "rules").glob("km_*.md")})
        raise SpawnBoundaryReached

    manager = ChatManager(
        provider=SimpleNamespace(spawn=spawn, provides_own_credentials=False),
        workdir_mgr=workspace,
        repo=workspace._repo,
        config=ChatConfig(enabled=True, provider="docker"),
    )
    with pytest.raises(SpawnBoundaryReached):
        asyncio.run(manager._spawn_live(session))
    assert observed == [{}]
    assert (_rules(workspace, session.user_email) / "km_ki_a.md").read_text() == "rule A\n"
