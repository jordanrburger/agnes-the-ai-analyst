"""The ``support-sync`` worker: the retry half of the mirror.

The write paths are the delivery path; this is the safety net for whatever
they did not finish — a tracker that was down, a comment posted before its
report had filed, a process that died between a successful call and recording
its result. It calls the SAME ``deliver_*`` the write paths do, so the two
cannot drift.

Three rules here exist because getting them wrong is not a delay but a
corruption:

* **An issue stops at its first failed comment, and other issues continue.**
  A failed first comment and a delivered second puts the conversation
  backwards in the tracker permanently — nothing reorders a thread after the
  fact. But one stuck issue must not hold up everyone else's replies.
* **A tick has a deadline.** Sends are sequential with a 30 s timeout each,
  so against an unreachable tracker a full drain (50 reports + 100 comments)
  would run ~75 minutes against a 15-minute interval and ticks would pile up
  several deep. The batch is abandoned when the interval is nearly spent; the
  queue is durable and the next tick resumes.
* **Reports before comments.** A comment cannot land until its report has
  filed, so doing comments first wastes the whole window on sends that are
  refused locally anyway.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg._issue_helpers import add_comment as _comment
from tests.db_pg._issue_helpers import file_report as _file
from tests.db_pg._issue_helpers import make_due as _make_due
from tests.db_pg._issue_helpers import repo as _repo


@pytest.fixture
def configured(monkeypatch):
    """Configured, with the wire severed — see test_support_delivery_pg."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    import app.services.support_sender as sender

    def _no_wire(*_a, **_kw):
        raise AssertionError("a test reached the real HTTP layer")

    monkeypatch.setattr(sender, "_post", _no_wire)


def _run():
    from app.worker.kinds_support_sync import run_support_sync

    return run_support_sync({})


def _quiet_write_path(monkeypatch):
    """Stop the write paths from mirroring, so the worker has work to do.

    The immediate send still RUNS and still fails transiently, which is what
    these tests are staging — and a transient report failure now schedules the
    row into the future so it cannot occupy the head of the window for ever.
    So every test here that stages a failed send and then runs the worker in
    the same millisecond has to say time passed: `_make_due()`.
    """
    import app.services.support_sender as sender

    monkeypatch.setattr(sender, "post_file", lambda row: sender.SendResult())
    monkeypatch.setattr(sender, "post_comment", lambda c, **_kw: sender.SendResult())


# ---------------------------------------------------------------------------
# Off by default
# ---------------------------------------------------------------------------


@pytest.mark.pg_only
def test_the_worker_no_ops_when_no_tracker_is_configured(state_backend, seeded_app_both, monkeypatch):
    """An instance that configures nothing must not be doing work for a
    feature it does not have — the scheduler row is omitted too, and this is
    the belt to that braces (a stale manual enqueue)."""
    monkeypatch.delenv("AGNES_SUPPORT_INTAKE_URL", raising=False)
    monkeypatch.setattr("app.support_config.intake_url", lambda: "")

    assert _run() == {"skipped": "not_configured"}


# ---------------------------------------------------------------------------
# Draining
# ---------------------------------------------------------------------------


@pytest.mark.pg_only
def test_it_sends_what_the_write_path_could_not(state_backend, seeded_app_both, configured, monkeypatch):
    import app.services.support_sender as sender

    _quiet_write_path(monkeypatch)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    assert _repo().get(row["id"])["external_key"] is None, "the write path left it queued"

    monkeypatch.setattr(sender, "post_file", lambda r: sender.SendResult(external_id="SUP-7"))
    _make_due()
    result = _run()

    assert result["reports_sent"] == 1
    assert _repo().get(row["id"])["external_key"] == "SUP-7"


@pytest.mark.pg_only
def test_reports_are_sent_before_comments(state_backend, seeded_app_both, configured, monkeypatch):
    """A comment cannot land until its report has filed, so comments first
    would spend the whole window on sends refused locally anyway."""
    import app.services.support_sender as sender

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    _comment(c, row["id"], token, "a follow-up")

    order: list[str] = []
    monkeypatch.setattr(sender, "post_file", lambda r: order.append("file") or sender.SendResult(external_id="SUP-7"))
    monkeypatch.setattr(
        sender, "post_comment", lambda cm, **_kw: order.append("comment") or sender.SendResult(external_id="120388")
    )
    _make_due()
    _run()

    assert order == ["file", "comment"], "the comment had nothing to attach to until the report filed"


@pytest.mark.pg_only
def test_one_issue_stops_at_its_first_failed_comment(state_backend, seeded_app_both, configured, monkeypatch):
    """Ordering is permanent in the tracker: a failed first comment and a
    delivered second reads backwards for ever.

    Note WHERE this is enforced. The worker keeps a `stalled` set, but that
    is an optimization — `deliver_comment` independently refuses any comment
    that is not its issue's oldest unsent one, so this property survives the
    worker's set being removed. The assertion below on `attempted` is what
    tells the two apart: it pins the optimization, while `sent` pins the
    guarantee.
    """
    import app.services.support_sender as sender

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    first = _comment(c, row["id"], token, "first")
    second = _comment(c, row["id"], token, "second")

    sent: list[str] = []
    considered: list[str] = []

    def _fail_the_first(cm, **_kw):
        if cm["id"] == first["id"]:
            return sender.SendResult()  # transient
        sent.append(cm["id"])
        return sender.SendResult(external_id="120388")

    # Count at the DELIVERY layer, not the wire: without the worker's
    # `stalled` set the second comment still reaches `deliver_comment` and is
    # refused there, so counting `post_comment` cannot tell the two apart.
    real_deliver = sender.deliver_comment

    def _counting_deliver(cm, **kw):
        considered.append(cm["id"])
        return real_deliver(cm, **kw)

    monkeypatch.setattr(sender, "post_comment", _fail_the_first)
    monkeypatch.setattr(sender, "deliver_comment", _counting_deliver)
    _make_due()
    _run()

    assert sent == [], "the second must not overtake the first"
    assert considered == [first["id"]], "the stalled issue's later comments should not be re-examined"
    assert _repo().list_comments(row["id"])[1]["id"] == second["id"]


@pytest.mark.pg_only
def test_a_stuck_issue_does_not_hold_up_another(state_backend, seeded_app_both, configured, monkeypatch):
    """The other half of the same rule: stopping one thread must not stop
    every other reporter's replies behind it."""
    import app.services.support_sender as sender

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    stuck = _file(c, token, title="stuck")
    healthy = _file(c, token, title="healthy")
    _repo().mark_external_filed(stuck["id"], external_key="SUP-1")
    _repo().mark_external_filed(healthy["id"], external_key="SUP-2")
    _comment(c, stuck["id"], token, "cannot send")
    ok_comment = _comment(c, healthy["id"], token, "can send")

    sent: list[str] = []

    def _fail_only_the_stuck_issue(cm, **_kw):
        if cm["issue_id"] == stuck["id"]:
            return sender.SendResult()
        sent.append(cm["id"])
        return sender.SendResult(external_id="120388")

    monkeypatch.setattr(sender, "post_comment", _fail_only_the_stuck_issue)
    _make_due()
    _run()

    assert sent == [ok_comment["id"]]


# ---------------------------------------------------------------------------
# The deadline
# ---------------------------------------------------------------------------


@pytest.mark.pg_only
def test_a_tick_stops_at_its_deadline_instead_of_overrunning(state_backend, seeded_app_both, configured, monkeypatch):
    """Sends are sequential with a 30s timeout each, so an unreachable
    tracker would make one full drain run far past the retry interval and
    ticks would pile up several deep — the thing the timeout exists to
    prevent, arriving by another route.

    The queue is durable, so abandoning a batch costs nothing but time: the
    next tick resumes where this one stopped.
    """
    import app.services.support_sender as sender
    import app.worker.kinds_support_sync as worker

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    for n in range(4):
        _file(c, token, title=f"report {n}")

    attempts: list[str] = []

    def _slow(row):
        attempts.append(row["id"])
        return sender.SendResult(external_id="SUP-7")

    monkeypatch.setattr(sender, "post_file", _slow)
    # A deadline already spent: the loop must stop before the second send.
    monkeypatch.setattr(worker, "_tick_budget_seconds", lambda: 0.0)

    _make_due()
    result = _run()

    assert len(attempts) <= 1, f"kept sending past the deadline: {len(attempts)} attempts"
    assert result.get("deadline_reached") is True


@pytest.mark.pg_only
def test_what_a_deadline_leaves_behind_is_sent_by_the_next_tick(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """Abandoning a batch must lose nothing — the absence of a delivery
    marker IS the queue, so the rest is still queued."""
    import app.services.support_sender as sender
    import app.worker.kinds_support_sync as worker

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    rows = [_file(c, token, title=f"report {n}") for n in range(3)]

    monkeypatch.setattr(sender, "post_file", lambda r: sender.SendResult(external_id="SUP-7"))
    monkeypatch.setattr(worker, "_tick_budget_seconds", lambda: 0.0)
    _make_due()
    _run()

    monkeypatch.setattr(worker, "_tick_budget_seconds", lambda: 900.0)
    _make_due()
    _run()

    assert all(_repo().get(r["id"])["external_key"] == "SUP-7" for r in rows)


@pytest.mark.pg_only
def test_one_exploding_row_does_not_end_the_tick(state_backend, seeded_app_both, configured, monkeypatch):
    """The delivery layer carries its own boundary; this pins that the worker
    benefits from it rather than dying on the first bad row."""
    import app.services.support_sender as sender

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    bad = _file(c, token, title="explodes")
    good = _file(c, token, title="fine")

    def _explode_on_one(row):
        if row["id"] == bad["id"]:
            raise RuntimeError("bad row")
        return sender.SendResult(external_id="SUP-7")

    monkeypatch.setattr(sender, "post_file", _explode_on_one)
    _make_due()
    _run()

    assert _repo().get(good["id"])["external_key"] == "SUP-7"
    assert _repo().get(bad["id"])["external_key"] is None, "still queued, not stranded"


@pytest.mark.pg_only
def test_one_chatty_stuck_thread_cannot_fill_the_window(state_backend, seeded_app_both, configured, monkeypatch):
    """The starvation the report JOIN prevents, one level in.

    Groups come back ordered by their oldest pending comment, so a thread
    whose oldest comment keeps failing sorts FIRST for ever. With no per-issue
    cap, a chatty one fills the whole window and every tick becomes: one
    failed send, N skips, and no useful work for anybody else — indefinitely,
    with nothing in the log to say so.
    """
    import app.services.support_sender as sender
    import app.worker.kinds_support_sync as worker_mod

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    stuck = _file(c, token, title="chatty and stuck")
    _repo().mark_external_filed(stuck["id"], external_key="SUP-1")
    for n in range(25):
        _comment(c, stuck["id"], token, f"reply {n}")

    # A second reporter files later, so their thread sorts after the stuck one.
    other = _file(c, token, title="the other reporter")
    _repo().mark_external_filed(other["id"], external_key="SUP-2")
    theirs = _comment(c, other["id"], token, "please help")

    sent: list[str] = []

    def _only_the_other_issue_works(cm, **_kw):
        if cm["issue_id"] == stuck["id"]:
            return sender.SendResult()
        sent.append(cm["id"])
        return sender.SendResult(external_id="120388")

    monkeypatch.setattr(sender, "post_comment", _only_the_other_issue_works)
    # Shrink the window AND the per-issue cap together — they are a ratio,
    # and shrinking only the window leaves the cap inert. With a window of 5,
    # a cap of 2 and 25 pending replies on the stuck thread, an uncapped query
    # returns nothing but that thread and the other reporter is never
    # reached.
    monkeypatch.setattr(worker_mod, "_COMMENT_BATCH", 5)
    monkeypatch.setattr(worker_mod, "_COMMENT_PER_ISSUE", 2)
    _make_due()
    _run()

    assert sent == [theirs["id"]], "the stuck thread crowded out the other reporter"


@pytest.mark.pg_only
def test_comments_still_run_when_reports_use_their_whole_slice(state_backend, seeded_app_both, configured, monkeypatch):
    """A tracker can refuse new tickets while still accepting comments on
    existing ones. With one shared deadline the report loop burns the budget
    on refusals every tick and comments never run — starving replies on
    reports that were already filed and perfectly deliverable.
    """
    import app.services.support_sender as sender
    import app.worker.kinds_support_sync as worker

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    filed = _file(c, token, title="already filed")
    _repo().mark_external_filed(filed["id"], external_key="SUP-1")
    reply = _comment(c, filed["id"], token, "a reply that can go")
    for n in range(3):
        _file(c, token, title=f"cannot file {n}")

    sent: list[str] = []

    # **A controlled clock, not a real one.** The report phase must actually
    # SPEND its slice, or the mutation "comments inherit the report deadline"
    # passes for free — but spending it by sleeping against `time.monotonic()`
    # made the assertion a race. The tick needs ~66 ms of a 100 ms budget on a
    # quiet runner, so ~49 ms of stall anywhere before the comment phase
    # starves it, and a loaded merge-queue runner supplies that easily: this
    # ejected #2672 from the queue while passing on its own run (#2673).
    # Advancing a fake clock by exactly one report slice makes the boundary
    # the test is about exact, and kills the same mutation deterministically.
    # Only the worker's budget clock is faked; the repo and `_make_due` keep
    # real time.
    class _Clock:
        def __init__(self):
            self.now = 0.0

        def monotonic(self):
            return self.now

    clock = _Clock()
    monkeypatch.setattr(worker, "time", clock)

    refusals = 0

    def _slow_refusal(row):
        nonlocal refusals
        refusals += 1
        clock.now += 0.05  # one whole report slice, to the microsecond
        return sender.SendResult()

    monkeypatch.setattr(sender, "post_file", _slow_refusal)  # tracker refuses new tickets
    monkeypatch.setattr(
        sender, "post_comment", lambda cm, **_kw: sent.append(cm["id"]) or sender.SendResult(external_id="120388")
    )
    # A tiny budget the slow refusals exhaust within the report phase;
    # comments must still get their reserved share.
    monkeypatch.setattr(worker, "_tick_budget_seconds", lambda: 0.1)

    _make_due()
    result = _run()

    assert sent == [reply["id"]], "comments were starved by the report phase"
    # The report phase really did exhaust its slice: three reports were
    # pending and the first refusal spent the whole slice, so the second was
    # never attempted. Without this the assertion above passes on a tick that
    # never filled the window. `deadline_reached` cannot stand in for it —
    # the attachment phase sets it whenever less than one send timeout is
    # left, which on a 0.1 s budget is always, slice spent or not.
    assert refusals == 1, f"the report phase did not stop at its slice ({refusals} refusals)"
    assert result["deadline_reached"] is True


def test_the_handler_skips_rather_than_fails_on_a_duckdb_instance(state_backend, seeded_app_both, monkeypatch):
    """`issue_reports` is Postgres-only (A3).

    Without this the handler raises, the worker records a failure, and the
    scheduler enqueues a fresh one every interval — a permanently red job on
    an instance whose only mistake was inheriting AGNES_SUPPORT_INTAKE_URL
    from a fleet-wide env template. The scheduler already omits the row on
    DuckDB; this is the belt to that braces, for a stale or manual enqueue.
    """
    if state_backend != "duckdb":
        # The param VALUE is "duckdb" (the pytest ID is "duck") — comparing
        # against the id skips both halves and tests nothing.
        pytest.skip("this is the DuckDB-side contract")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)

    assert _run() == {"skipped": "requires_postgres_backend"}


@pytest.mark.pg_only
def test_a_url_without_a_secret_reads_as_unconfigured(state_backend, seeded_app_both, monkeypatch):
    """`_post` needs both and is silent without the secret, so a URL-only
    instance would read up to 150 rows a tick, send nothing, and log nothing
    after the boot warning."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01")
    monkeypatch.delenv("AGNES_SUPPORT_INTAKE_SECRET", raising=False)

    assert _run() == {"skipped": "not_configured"}


@pytest.mark.pg_only
def test_a_missing_cutover_skips_the_report_phase_and_says_so(state_backend, seeded_app_both, monkeypatch):
    """#2669: an absent cutover means "mirror no report", so the query that
    could only come back empty is not asked at all.

    The tick is NOT skipped, though - see the comment test below.
    """
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.delenv("AGNES_SUPPORT_CUTOVER_AT", raising=False)
    _quiet_write_path(monkeypatch)
    _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    def _never(*_a, **_kw):
        raise AssertionError("the report query ran with no cutover configured")

    monkeypatch.setattr(type(_repo()), "list_pending_reports", _never)
    result = _run()
    assert result["reports_skipped"] == "no_cutover"
    assert result["reports_sent"] == 0


@pytest.mark.pg_only
def test_an_unparseable_cutover_skips_the_report_phase_too(state_backend, seeded_app_both, monkeypatch):
    """`cutover_at()` returns None for a typo, and None mirrors nothing."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "last tuesday")

    assert _run()["reports_skipped"] == "no_cutover"


@pytest.mark.pg_only
def test_a_missing_cutover_still_retries_a_comment_on_a_report_that_filed(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """The regression a cutover-wide gate would have introduced.

    An instance mirrors for months, then the cutover is removed or typo'd.
    `list_pending_comments` takes no cutover and `_deliver_comment` never
    consults one - it asks only that the report already carry an
    `external_key` - so a reporter's follow-up here is genuinely
    deliverable. A gate that read an absent cutover as "not configured"
    would skip the tick, the scheduler row would be gone, and a
    transiently-failed comment would never be retried. Silently, which is
    the exact failure class this change exists to end.
    """
    import app.services.support_sender as sender

    # File the report and its comment WHILE a cutover is configured.
    _quiet_write_path(monkeypatch)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    monkeypatch.setattr(sender, "post_file", lambda r: sender.SendResult(external_id="SUP-9"))
    _make_due()
    assert _run()["reports_sent"] == 1
    _comment(seeded_app_both["client"], row["id"], seeded_app_both["analyst_token"], "a follow-up")

    # Now the cutover goes away. The comment is still deliverable.
    monkeypatch.delenv("AGNES_SUPPORT_CUTOVER_AT", raising=False)
    monkeypatch.setattr(sender, "post_comment", lambda c, **_kw: sender.SendResult(external_id="C-1"))
    _make_due()
    result = _run()
    assert result.get("skipped") is None, "the tick must not be skipped over a missing cutover"
    assert result["comments_sent"] == 1


@pytest.mark.pg_only
def test_the_comment_phase_stops_at_the_deadline_too(state_backend, seeded_app_both, configured, monkeypatch):
    """The deadline the report phase's own test cannot reach.

    That test spends the whole budget before the first send, so the comment
    block is never entered at all and its break is never exercised — yet the
    comment phase is the half that runs long: it is reserved a share of every
    tick whatever reports did, and its window is twice the size. Without this
    break a thread of slow sends runs past the interval and ticks pile up,
    which is the overload the per-send timeout exists to prevent arriving by
    another route.
    """
    import app.services.support_sender as sender
    import app.worker.kinds_support_sync as worker

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    for n in range(4):
        _comment(c, row["id"], token, f"reply {n}")

    sent: list[str] = []
    monkeypatch.setattr(
        sender,
        "post_comment",
        lambda cm, **_kw: sent.append(cm["id"]) or sender.SendResult(external_id=f"1203{len(sent)}"),
    )

    # A CONTROLLED clock rather than real sleeps against a real budget. Making
    # each send cost wall-clock works on this laptop and is a coin toss on a
    # loaded runner: the two queue reads are charged to the same budget, so a
    # slow moment before the loop sends everything or nothing and the test
    # reports whichever it got. Stepping the clock by a fixed amount per
    # reading makes the crossing exact — three sends, then the break — while
    # still running the real loop and the real comparison.
    class _Clock:
        def __init__(self):
            self.now = 0.0

        def monotonic(self):
            value = self.now
            self.now += 0.2
            return value

    monkeypatch.setattr(worker, "time", _Clock())
    # There are no pending reports, so the report phase reads the clock not at
    # all and the whole budget is the comment phase's to overrun.
    monkeypatch.setattr(worker, "_tick_budget_seconds", lambda: 1.0)

    _make_due()
    result = _run()

    assert result["deadline_reached"] is True, "the comment loop ran past its deadline"
    assert len(sent) == 3, f"expected the fourth send to be cut off, got {len(sent)} of 4"
    # Durable: what the deadline left behind is still queued, not lost.
    assert len(_repo().list_pending_comments()) == 1


@pytest.mark.pg_only
def test_a_wedged_prefix_does_not_starve_newer_reports(state_backend, seeded_app_both, configured, monkeypatch):
    """The starvation the comment phase's per-issue cap prevents, one level up.

    The window is ordered with a LIMIT and a transient failure writes no
    delivery marker, so ordering purely by age let reports the tracker keeps
    refusing sit at the head for ever: every tick re-attempted the same wedged
    prefix and the newest reports — the ones somebody is waiting on — were
    never attempted at all. Silently, because nothing about it is an error.
    """
    import app.services.support_sender as sender
    import app.worker.kinds_support_sync as worker

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    wedged = [_file(c, token, title=f"wedged {n}") for n in range(3)]
    wedged_ids = {r["id"] for r in wedged}
    newer = _file(c, token, title="filed after them, and perfectly deliverable")

    sent: list[str] = []

    def _only_the_newer_one_works(row):
        if row["id"] in wedged_ids:
            return sender.SendResult()  # transient, for ever
        sent.append(row["id"])
        return sender.SendResult(external_id="SUP-9")

    monkeypatch.setattr(sender, "post_file", _only_the_newer_one_works)
    # A window smaller than the wedged prefix: without backoff the prefix
    # fills it on every tick and `newer` is never reached.
    monkeypatch.setattr(worker, "_REPORT_BATCH", 3)

    _make_due()
    _run()  # tick 1: spends the window on the wedged prefix
    _run()  # tick 2: they are backed off, so the newer report gets a turn

    assert sent == [newer["id"]], "the wedged prefix starved the newer report"
    assert _repo().get(newer["id"])["external_key"] == "SUP-9"
    for row in wedged:
        stored = _repo().get(row["id"])
        assert stored["external_key"] is None and stored["external_error"] is None, "still queued, never stamped"


@pytest.mark.pg_only
def test_two_support_sync_runs_never_overlap(state_backend, seeded_app_both, configured, monkeypatch):
    from app.worker.kinds_support_sync import run_support_sync
    from app.worker.registry import Deferred

    monkeypatch.setattr("app.worker.kinds_support_sync._drain", lambda repo: {"drained": True})

    with _repo().exclusive_sync_run() as held:
        assert held
        assert run_support_sync({}) == {"skipped": "another_run"}
        deferred = run_support_sync({"retry": True})
    assert isinstance(deferred, Deferred) and deferred.run_after > datetime.now(UTC), "the early retry waits its turn"
    assert run_support_sync({"retry": True}) == {"drained": True}


@pytest.mark.pg_only
def test_a_run_whose_sends_fail_again_retries_once_more(state_backend, seeded_app_both, configured, monkeypatch):
    import sqlalchemy as sa

    import app.services.support_sender as sender
    from app.worker.kinds_support_sync import run_support_sync
    from app.worker.registry import Deferred
    from src.db_pg import get_engine
    from src.repositories import jobs_repo

    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM jobs WHERE idempotency_key = :k"), {"k": sender.RETRY_SOON_KEY})

    def _two_failures(repo):
        sender._retry_soon(2, sender.SendResult())
        sender._retry_soon(1, sender.SendResult())
        return {"drained": True}

    monkeypatch.setattr("app.worker.kinds_support_sync._drain", _two_failures)
    before = datetime.now(UTC)

    again = run_support_sync({"retry": True})
    assert isinstance(again, Deferred), "the early run re-queues itself rather than dedup into itself"
    assert before + timedelta(seconds=60) <= again.run_after < before + timedelta(seconds=65), "at the earliest one"

    assert run_support_sync({}) == {"drained": True}
    [job] = jobs_repo().list_by_idempotency_prefix(sender.RETRY_SOON_KEY, statuses=["queued"])
    assert before + timedelta(seconds=60) <= job["run_after"] < before + timedelta(seconds=65)


@pytest.mark.pg_only
def test_a_tick_leaves_a_new_report_to_the_immediate_send(state_backend, seeded_app_both, monkeypatch, request):
    import httpx

    import app.services.support_sender as sender

    filed: list[str] = []

    def _tracker(request: httpx.Request) -> httpx.Response:
        filed.append(json.loads(request.content)["issue"]["id"])
        return httpx.Response(200, json={"ok": True, "issue_key": "SUP-7"})

    client = httpx.Client(transport=httpx.MockTransport(_tracker))
    request.addfinalizer(client.close)
    monkeypatch.setattr(sender, "_client", lambda: client)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    _run()

    assert filed == [], "the tick filed a report its immediate send may still be filing"

    _make_due(row["id"])
    _run()

    assert filed == [row["id"]]
    assert _repo().get(row["id"])["external_key"] == "SUP-7"


@pytest.mark.pg_only
def test_a_report_still_waiting_for_its_screenshot_is_not_filed(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """The worker must not file what the write path deliberately deferred.

    The attachment rides the file operation and there is no "attach it later",
    while the upload is a separate request the client cannot start until it
    holds the 201. Filing in that gap records `external_key`, which takes the
    row out of the queue for good — so the screenshot is lost permanently, and
    the write path's own wait cannot prevent it because the worker is a
    different process.
    """
    import app.services.support_sender as sender

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 0.0)
    row = _file(c, token, expect_screenshot=True)

    sent: list[str] = []
    monkeypatch.setattr(sender, "post_file", lambda r: sent.append(r["id"]) or sender.SendResult(external_id="SUP-7"))
    _make_due()
    _run()

    assert sent == [], "filed without the screenshot that was still coming"
    assert _repo().get(row["id"])["external_key"] is None

    # The upload lands, and the very next tick files it WITH the attachment.
    _repo().set_screenshot(row["id"], f"issues/{row['id']}/screenshot.png")
    _make_due()
    _run()

    assert sent == [row["id"]]


@pytest.mark.pg_only
def test_the_screenshot_wait_is_bounded(state_backend, seeded_app_both, configured, monkeypatch):
    """A capture that never arrives must cost a delay, not the report.

    The deferral above is the whole reason this bound exists: without it a
    client that crashed after its 201, or a user who closed the tab, would
    leave the report deferred for ever and support would never see it at all.
    Past the deadline it files WITHOUT the attachment, because a report nobody
    sees is worse than one missing its screenshot.
    """
    import sqlalchemy as sa

    import app.services.support_sender as sender
    from src.db_pg import get_engine

    _quiet_write_path(monkeypatch)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 0.0)
    row = _file(c, token, expect_screenshot=True)

    # Age the report past the give-up window. The upload never came.
    stale = datetime.now(UTC) - timedelta(seconds=sender._SCREENSHOT_GIVE_UP_SECONDS + 60)
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET created_at = :t WHERE id = :id"), {"t": stale, "id": row["id"]})

    sent: list[str] = []
    monkeypatch.setattr(sender, "post_file", lambda r: sent.append(r["id"]) or sender.SendResult(external_id="SUP-7"))
    _make_due()
    _run()

    assert sent == [row["id"]], "a screenshot that never arrived stranded the report"
    assert _repo().get(row["id"])["external_key"] == "SUP-7"
