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


def test_a_required_item_becomes_its_own_rule_file():
    files = render_rule_files([REQUIRED], [], writer=WRITER_SANDBOX)
    assert set(files) == {"km_ki_req1.md"}
    assert "Exclude test accounts." in files["km_ki_req1.md"]


def test_approved_items_roll_up_into_one_file():
    files = render_rule_files([], [APPROVED], writer=WRITER_SANDBOX)
    assert set(files) == {"km_approved.md"}
    assert "Prefix staging tables with stg_." in files["km_approved.md"]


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


def test_the_sandbox_file_never_tells_the_agent_to_run_agnes_pull():
    """The sandbox CLAUDE.md says "Do NOT run `agnes pull`" — a provenance
    line pointing at it would send the agent at a command it must not run."""
    for text in render_rule_files([REQUIRED], [APPROVED], writer=WRITER_SANDBOX).values():
        assert "agnes pull" not in text


def test_a_required_sandbox_note_states_the_record_as_required_not_approved():
    """Same claim the laptop file makes, and the same reason it has to hold:
    the required tier is selected on `is_required` alone, so a required item
    ships whatever its status."""
    text = render_rule_files([REQUIRED], [], writer=WRITER_SANDBOX)["km_ki_req1.md"]
    assert "marked *required*" in text
    assert "approved" not in text


def test_an_empty_bundle_creates_nothing(tmp_path):
    """Lazy mkdir: no `.claude/rules/` shell for a caller with no memory."""
    assert write_rule_files(tmp_path / ".claude" / "rules", {}) == 0
    assert not (tmp_path / ".claude").exists()


def test_an_empty_bundle_still_prunes_a_directory_that_exists(tmp_path):
    """Revoking the last required item is exactly when the stale file has to
    go. An earlier version returned before the prune on an empty bundle, so a
    workspace that had once received rules kept them forever."""
    rules = tmp_path / ".claude" / "rules"
    write_rule_files(rules, render_rule_files([REQUIRED], [], writer=WRITER_SANDBOX))
    assert write_rule_files(rules, {}) == 0
    assert not (rules / "km_ki_req1.md").exists()
    assert rules.is_dir(), "an existing directory is pruned, not removed"


def test_a_revoked_item_leaves_the_directory_on_the_next_write(tmp_path):
    """The `km_*.md` namespace is server-managed — a run prunes whatever it
    did not just write, which is what makes a revoked item disappear from a
    sandbox rather than linger for the life of the workspace."""
    rules = tmp_path / ".claude" / "rules"
    write_rule_files(rules, render_rule_files([REQUIRED], [APPROVED], writer=WRITER_SANDBOX))
    assert (rules / "km_ki_req1.md").exists()
    assert (rules / "km_approved.md").exists()

    write_rule_files(rules, render_rule_files([REQUIRED], [], writer=WRITER_SANDBOX))
    assert (rules / "km_ki_req1.md").exists()
    assert not (rules / "km_approved.md").exists()


def test_a_write_leaves_no_temp_file_behind(tmp_path):
    """Writes are atomic because the sandbox path rewrites this directory
    while the user's other sessions may be reading it."""
    rules = tmp_path / ".claude" / "rules"
    write_rule_files(rules, render_rule_files([REQUIRED], [APPROVED], writer=WRITER_SANDBOX))
    assert sorted(p.name for p in rules.iterdir()) == ["km_approved.md", "km_ki_req1.md"]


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


def _seed_required(conn, item_id: str, *, audience: str | None = None) -> None:
    from src.repositories.knowledge import KnowledgeRepository

    KnowledgeRepository(conn).create(
        id=item_id,
        title=f"Rule {item_id}",
        content=f"Body of {item_id}",
        category="engineering",
        status="approved",
        is_required=True,
    )
    if audience is not None:
        conn.execute("UPDATE knowledge_items SET audience = ? WHERE id = ?", [audience, item_id])


def test_a_required_item_reaches_the_callers_rule_files(seeded_app):
    from src.db import get_system_db

    conn = get_system_db()
    _seed_required(conn, "ki_chat1")
    conn.close()

    files = render_memory_rule_files("analyst@test.com")
    assert "km_ki_chat1.md" in files
    assert "Body of ki_chat1" in files["km_ki_chat1.md"]


def test_the_sandbox_gets_exactly_what_the_bundle_endpoint_gives_the_same_caller(seeded_app):
    """Not a re-implementation of the selection: the files are rendered from
    `build_agent_bundle`, the one `GET /api/memory/bundle` answers with. A
    second implementation is how the two would start disagreeing about what a
    caller is entitled to."""
    from src.db import get_system_db

    conn = get_system_db()
    _seed_required(conn, "ki_chat2")
    conn.close()

    resp = seeded_app["client"].get(
        "/api/memory/bundle",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert resp.status_code == 200
    endpoint_ids = {i["id"] for i in resp.json()["mandatory"]}

    files = render_memory_rule_files("analyst@test.com")
    rendered_ids = {n[len("km_") : -len(".md")] for n in files if n != "km_approved.md"}
    assert rendered_ids == endpoint_ids


def test_an_item_addressed_to_another_group_does_not_reach_the_caller(seeded_app):
    """RBAC is not re-derived here — it is the bundle's audience filter. The
    analyst is Everyone-only, so a `group:Finance` item must stay out of their
    sandbox."""
    from src.db import get_system_db

    conn = get_system_db()
    _seed_required(conn, "ki_mine")
    _seed_required(conn, "ki_theirs", audience="group:Finance")
    conn.close()

    files = render_memory_rule_files("analyst@test.com")
    assert "km_ki_mine.md" in files
    assert "km_ki_theirs.md" not in files


def test_a_revoked_required_item_stops_being_delivered(seeded_app):
    """`POST /admin/revoke` moves only the lifecycle STATUS, while the required
    tier rides on an independent `is_required` flag — so every `is_required`
    selection kept returning a revoked item, and the governance docs' promise
    ("Revoked items → automatically removed on next sync") was not kept. Once
    the sandbox materializes the same bundle it would be re-delivered on every
    spawn. (Devin Review on this PR.)"""
    from src.db import get_system_db
    from src.repositories.knowledge import KnowledgeRepository

    conn = get_system_db()
    _seed_required(conn, "ki_live")
    _seed_required(conn, "ki_dead")
    KnowledgeRepository(conn).update_status("ki_dead", "revoked")
    conn.close()

    files = render_memory_rule_files("analyst@test.com")
    assert "km_ki_live.md" in files
    assert "km_ki_dead.md" not in files


@pytest.mark.parametrize("status", ["revoked", "rejected"])
def test_an_admin_retiring_an_item_stops_delivery(seeded_app, status):
    """Both statuses that mean an admin decided to retire the item."""
    from src.db import get_system_db
    from src.repositories.knowledge import KnowledgeRepository

    conn = get_system_db()
    _seed_required(conn, "ki_w")
    KnowledgeRepository(conn).update_status("ki_w", status)
    conn.close()

    assert render_memory_rule_files("analyst@test.com") == {}


@pytest.mark.parametrize("status", ["pending", "expired"])
def test_a_status_that_is_not_a_retirement_keeps_delivering(seeded_app, status):
    """Neither status is an admin's decision to retire the item, and the
    difference matters in opposite directions:

    `pending` — "a required item ships whatever its status" is a reviewed
    decision (#1268) the provenance header is worded around.

    `expired` — passing a `review_by` date queues the item for re-review. The
    governance docs are explicit that a mandatory item then "stay[s]
    distributed until admin acts (no surprise removals)"; a rule vanishing
    from every analyst's workspace because a date passed is exactly the
    surprise removal that rule exists to prevent. (Devin Review on this PR,
    against a first version of the fix that swept `expired` in with the
    retirements.)"""
    from src.db import get_system_db
    from src.repositories.knowledge import KnowledgeRepository

    conn = get_system_db()
    _seed_required(conn, "ki_live")
    KnowledgeRepository(conn).update_status("ki_live", status)
    conn.close()

    assert "km_ki_live.md" in render_memory_rule_files("analyst@test.com")


def test_a_null_body_does_not_fail_the_bundle_before_the_renderer_sees_it(seeded_app):
    """The renderer coerces a NULL body, but the token estimator concatenates
    the RAW content first and raised there — so the coercion never ran and the
    whole bundle was dropped anyway. Both halves of the path have to hold, and
    the HTTP route is the same code. (Devin Review on this PR.)"""
    from src.db import get_system_db
    from src.repositories.knowledge import KnowledgeRepository

    conn = get_system_db()
    _seed_required(conn, "ki_has_body")
    KnowledgeRepository(conn).create(
        id="ki_no_body",
        title="Policy",
        content="placeholder",
        category="engineering",
        status="approved",
        is_required=True,
    )
    conn.execute("UPDATE knowledge_items SET content = NULL WHERE id = 'ki_no_body'")
    conn.close()

    files = render_memory_rule_files("admin@test.com")
    assert set(files) == {"km_ki_has_body.md", "km_ki_no_body.md"}
    assert "Body of ki_has_body" in files["km_ki_has_body.md"]


def test_the_bundle_route_survives_a_null_body_too(seeded_app):
    """Same code, reached over HTTP — the row broke `GET /api/memory/bundle`
    for every caller, not only the sandbox."""
    from src.db import get_system_db
    from src.repositories.knowledge import KnowledgeRepository

    conn = get_system_db()
    KnowledgeRepository(conn).create(
        id="ki_http_null",
        title="Policy",
        content="placeholder",
        category="engineering",
        status="approved",
        is_required=True,
    )
    conn.execute("UPDATE knowledge_items SET content = NULL WHERE id = 'ki_http_null'")
    conn.close()

    resp = seeded_app["client"].get(
        "/api/memory/bundle", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    assert resp.status_code == 200
    assert "ki_http_null" in {i["id"] for i in resp.json()["mandatory"]}


def test_newer_withdrawn_rows_cannot_push_a_live_rule_out_of_the_window(seeded_app):
    """The Python `item_is_withdrawn` pass runs AFTER `ORDER BY updated_at DESC
    LIMIT 1000`, so withdrawn rows that happen to be newer used to consume the
    window and a live required note fell out of every bundle entirely. The
    repo-level `exclude_statuses` removes them before the limit.
    (Devin Review on this PR.)

    Driven at the repository seam with a small limit — the defect is the
    ordering of filter-vs-limit, not the size of the window."""
    from src.db import get_system_db
    from src.repositories.knowledge import KnowledgeRepository

    conn = get_system_db()
    repo = KnowledgeRepository(conn)
    repo.create(
        id="ki_survivor",
        title="Older live rule",
        content="Body",
        category="engineering",
        status="approved",
        is_required=True,
    )
    for n in range(3):
        repo.create(
            id=f"ki_dead_{n}",
            title=f"Newer revoked {n}",
            content="Body",
            category="engineering",
            status="approved",
            is_required=True,
        )
        repo.update_status(f"ki_dead_{n}", "revoked")

    without = repo.list_items(is_required=True, limit=3)
    assert "ki_survivor" not in {r["id"] for r in without}, "the premise: newer revoked rows fill the window"

    with_exclusion = repo.list_items(is_required=True, exclude_statuses=["revoked", "rejected"], limit=3)
    conn.close()
    assert "ki_survivor" in {r["id"] for r in with_exclusion}


def test_the_status_exclusion_keeps_a_null_status_row(seeded_app):
    """Exact parity with `item_is_withdrawn`, which treats a missing status as
    a row predating the lifecycle column rather than as a deletion — a bare
    `status NOT IN (...)` would have dropped it, since NULL comparisons are
    never true."""
    from src.db import get_system_db
    from src.repositories.knowledge import KnowledgeRepository

    conn = get_system_db()
    repo = KnowledgeRepository(conn)
    repo.create(
        id="ki_nullstatus",
        title="Ancient",
        content="Body",
        category="engineering",
        status="approved",
        is_required=True,
    )
    conn.execute("UPDATE knowledge_items SET status = NULL WHERE id = 'ki_nullstatus'")
    rows = repo.list_items(is_required=True, exclude_statuses=["revoked", "rejected"], limit=50)
    conn.close()
    assert "ki_nullstatus" in {r["id"] for r in rows}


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
    from src.db import get_system_db

    conn = get_system_db()
    _seed_required(conn, "ki_keep")
    conn.close()
    assert materialize_memory_rules("analyst@test.com", tmp_path) == 1

    monkeypatch.setattr(memory_api, "build_agent_bundle", lambda *a, **kw: 1 / 0)
    assert materialize_memory_rules("analyst@test.com", tmp_path) == 0
    assert (tmp_path / ".claude" / "rules" / "km_ki_keep.md").exists()


def test_revoking_the_last_item_empties_an_existing_rules_directory(seeded_app, tmp_path):
    """The other half of the same distinction: an EMPTY bundle is an answer,
    and it has to take the stale file with it."""
    from src.db import get_system_db

    conn = get_system_db()
    _seed_required(conn, "ki_gone")
    conn.close()
    assert materialize_memory_rules("analyst@test.com", tmp_path) == 1

    conn = get_system_db()
    conn.execute("DELETE FROM knowledge_items WHERE id = 'ki_gone'")
    conn.close()

    assert materialize_memory_rules("analyst@test.com", tmp_path) == 0
    assert not (tmp_path / ".claude" / "rules" / "km_ki_gone.md").exists()


def test_materialize_writes_the_files_into_a_workspace(seeded_app, tmp_path):
    from src.db import get_system_db

    conn = get_system_db()
    _seed_required(conn, "ki_ws1")
    conn.close()

    written = materialize_memory_rules("analyst@test.com", tmp_path)
    assert written == 1
    assert "Body of ki_ws1" in (tmp_path / ".claude" / "rules" / "km_ki_ws1.md").read_text()


# ---------------------------------------------------------------------------
# 2b. agent scope — the rules a session STARTS with are content, and a scoped
#     agent's declared scope has to narrow them, not just its tool calls
# ---------------------------------------------------------------------------


def _seed_two_domains(conn) -> tuple[str, str]:
    """A required item in each of two memory domains, audience-gated so the
    DOMAIN grant is what decides who sees which."""
    from src.repositories.knowledge import KnowledgeRepository
    from src.repositories.memory_domains import MemoryDomainsRepository

    knowledge, domains = KnowledgeRepository(conn), MemoryDomainsRepository(conn)
    ids = []
    for slug, item_id in (("scope-fin", "ki_fin"), ("ki-scope-hr", "ki_hr")):
        domain_id = domains.create(name=slug, slug=slug, description=None, icon=None, color=None, created_by="admin1")
        knowledge.create(
            id=item_id,
            title=f"Rule {item_id}",
            content=f"Body of {item_id}",
            category="engineering",
            status="approved",
            is_required=True,
        )
        conn.execute("UPDATE knowledge_items SET audience = 'group:Everyone' WHERE id = ?", [item_id])
        domains.add_item(domain_id, item_id, added_by="admin1")
        ids.append(domain_id)
    return ids[0], ids[1]


def _agent_principal(reachable_domains: frozenset) -> object:
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="chat-scoped",
        agent_id="ag_scoped",
        owner_user_id="admin1",
        owner_email="admin@test.com",
        intersection={"memory_domain": reachable_domains},
        caller_user_id="admin1",
        caller_email="admin@test.com",
    )


def test_a_scoped_agent_only_gets_the_memory_its_scope_reaches(seeded_app):
    """The finding this section exists for: the rules file IS delivered
    content, so an agent scoped to one memory domain that starts its turn
    holding every rule its caller can reach has already been given what its
    scope was declared to withhold — whatever the tool seams enforce
    afterwards. `memory_mode` is a real agent-scope axis
    (`src/agent_scope_intersection.py`), so the narrowing is expressible and
    has to be applied. (Devin Review on this PR.)"""
    from src.db import get_system_db

    conn = get_system_db()
    finance, _hr = _seed_two_domains(conn)
    conn.close()

    # The caller themselves reaches both.
    assert set(render_memory_rule_files("admin@test.com")) == {"km_ki_fin.md", "km_ki_hr.md"}

    # Their agent, scoped to one domain, reaches exactly that one.
    scoped = render_memory_rule_files("admin@test.com", principal=_agent_principal(frozenset({finance})))
    assert set(scoped) == {"km_ki_fin.md"}
    assert "Body of ki_hr" not in "".join(scoped.values())


def test_an_item_in_no_domain_is_not_something_memory_scope_can_narrow(seeded_app):
    """Stated rather than hidden: `memory_mode` scopes an agent by memory
    DOMAIN, so an item that belongs to no domain and carries no audience has
    nothing for that scope to gate, and reaches a scoped agent the same way it
    reaches the agent's own PAT through `GET /api/memory/bundle` today. That is
    the existing authorization model, not something this delivery path decides
    — narrowing it here alone would make the sandbox and the agent's own API
    disagree about what the agent may read."""
    from src.db import get_system_db

    conn = get_system_db()
    _seed_required(conn, "ki_domainless")  # no domain, no audience
    conn.close()

    scoped = render_memory_rule_files("admin@test.com", principal=_agent_principal(frozenset()))
    assert "km_ki_domainless.md" in scoped


def test_an_agent_scoped_to_no_memory_gets_none_of_it(seeded_app):
    from src.db import get_system_db

    conn = get_system_db()
    _seed_two_domains(conn)
    conn.close()

    assert render_memory_rule_files("admin@test.com", principal=_agent_principal(frozenset())) == {}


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
    monkeypatch.setattr(repos, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _i: scoped_agent))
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
    monkeypatch.setattr(repos, "agents_repo", lambda: SimpleNamespace(get_by_id=lambda _i: passthrough))
    monkeypatch.setattr(
        repos, "users_repo", lambda: SimpleNamespace(get_by_email=lambda _e: owner, get_by_id=lambda _i: owner)
    )

    session = SimpleNamespace(
        id="chat-pass", user_email="admin@test.com", agent_id="ag_p", is_co_session=False, started_at=None
    )
    ChatManager._narrow_session_memory_rules(SimpleNamespace(_workdir_mgr=mgr), session, passthrough, sdir)

    assert (sdir / ".claude").is_symlink(), "an unnarrowed session keeps the shared workspace link"
    assert (sdir / ".claude" / "rules" / "km_ki_a.md").exists()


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


def test_the_spawn_path_still_calls_the_narrowing_seam():
    """A source guard, because the two behaviour tests above drive the method
    directly: dropping its one call site in `_spawn_live` would leave them
    green while every scoped agent silently read the caller-wide set again."""
    import inspect

    from app.chat.manager import ChatManager

    body = inspect.getsource(ChatManager._spawn_live)
    assert "_narrow_session_memory_rules(" in body, (
        "_spawn_live must still narrow a scoped agent's corporate memory before _spawn_runner uploads the workdir"
    )
