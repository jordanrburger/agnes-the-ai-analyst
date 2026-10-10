from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat_turn_status.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

HARNESS = r"""
import { wsCloseAction, stopContextHolds, chooseStopTransport, shouldSendSocketCancel, stopPollCopy, createStopLine, stopEntryFromDecision, createTurnStatusWatcher, assistantIdFromFingerprint, TURN_COPY, QUIESCE_COPY, QUIESCE_DEADLINE_MS, TURN_OUTCOME_COPY, STOP_COPY, quiesceRetryDelay, turnStateReconcileAction, reconcileStillValid, stopCopy, stopTargetIds, stopTargetsFromStatus, stopResolved, stopPollDelay, stopResultCopy } from "./chat_turn_status.js";

const flush = async () => { for (let i = 0; i < 10; i++) await Promise.resolve(); };

function makeHarness(over = {}) {
  const h = {
    clock: 0,
    timers: [],
    nextTimer: 1,
    chatId: "c1",
    gen: 1,
    hidden: false,
    live: false,
    submit: false,
    rendered: "a1",
    fetches: [],
    states: [],
    refused: [],
    outcomes: [],
    stops: [],
    summaries: [],
    line: createStopLine(),
    reconciles: [],
    fetchImpl: null,
    reconcileImpl: async () => ({ ok: true }),
  };
  h.fetchStatus = (chatId, tracked) => {
    const call = { chatId, tracked, resolve: null, reject: null };
    h.fetches.push(call);
    if (h.fetchImpl) return h.fetchImpl(chatId, call);
    return new Promise((resolve, reject) => { call.resolve = resolve; call.reject = reject; });
  };
  h.watcher = createTurnStatusWatcher({
    fetchStatus: h.fetchStatus,
    now: () => h.clock,
    setTimer: (fn, ms) => { const id = h.nextTimer++; h.timers.push({ id, fn, at: h.clock + ms, ms }); return id; },
    clearTimer: (id) => { h.timers = h.timers.filter((t) => t.id !== id); },
    isHidden: () => h.hidden,
    socketLive: () => h.live,
    currentChatId: () => h.chatId,
    openGeneration: () => h.gen,
    submitPending: () => h.submit,
    renderedAssistantId: () => h.rendered,
    reconcile: (chatId) => { h.reconciles.push(chatId); return h.reconcileImpl(chatId); },
    onState: (state, chatId) => h.states.push([state, chatId]),
    onRefused: (err, chatId) => h.refused.push([err.status, chatId]),
    onTurnOutcome: (turn, chatId) => h.outcomes.push([turn.turn_id, turn.state, chatId]),
    onStopRequested: (turn, chatId) => h.stops.push([turn.turn_id, chatId]),
    onStopTurns: (turns, chatId) => h.summaries.push([h.line.merge(turns), chatId]),
    ...over,
  });
  h.advance = async (ms) => {
    h.clock += ms;
    const due = h.timers.filter((t) => t.at <= h.clock).sort((a, b) => a.at - b.at);
    h.timers = h.timers.filter((t) => t.at > h.clock);
    for (const t of due) t.fn();
    await flush();
  };
  h.answer = async (status) => { h.fetches[h.fetches.length - 1].resolve(status); await flush(); };
  return h;
}
const snapshot = (h) => ({
  fetches: h.fetches.length,
  states: [...h.states],
  refused: [...h.refused],
  reconciles: [...h.reconciles],
  timers: h.timers.map((t) => t.ms),
  active: h.watcher.isActive(),
});
"""


def _run(body: str) -> dict:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "chat_turn_status.mjs").write_text(MODULE.read_text(encoding="utf-8"), encoding="utf-8")
        script = (
            HARNESS.replace('"./chat_turn_status.js"', '"./chat_turn_status.mjs"')
            + "\n(async () => {\n"
            + body
            + "\n})();"
        )
        (tmp_path / "run.mjs").write_text(script, encoding="utf-8")
        proc = subprocess.run(["node", "run.mjs"], cwd=tmp, capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_running_ticket_polls_every_three_seconds_until_idle() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
const afterObserve = snapshot(h);
await h.advance(3000);
await h.answer({ state: "running", last_assistant_message_id: "a1" });
const afterRunning = snapshot(h);
await h.advance(3000);
await h.answer({ state: "idle", last_assistant_message_id: "a1" });
console.log(JSON.stringify({ afterObserve, afterRunning, end: snapshot(h) }));
"""
    )
    assert out["afterObserve"]["fetches"] == 0
    assert out["afterObserve"]["timers"] == [3000]
    assert out["afterRunning"]["fetches"] == 1
    assert out["afterRunning"]["timers"] == [3000]
    assert out["end"]["fetches"] == 2
    assert out["end"]["timers"] == []
    assert out["end"]["active"] is False
    assert out["end"]["states"][-1] == ["idle", "c1"]


def test_long_running_uncertain_state_is_observed_forever_and_never_becomes_idle() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "uncertain", last_assistant_message_id: "a1" });
for (let i = 0; i < 60; i++) {
  await h.advance(15000);
  await h.answer({ state: "uncertain", last_assistant_message_id: "a1" });
}
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["active"] is True
    assert out["timers"] == [15000]
    assert {s[0] for s in out["states"]} == {"uncertain"}


def test_completion_between_history_load_and_ticket_reconciles_on_an_idle_ticket() -> None:
    out = _run(
        """
const h = makeHarness();
h.rendered = "a1";
h.watcher.observe("c1", 1, { state: "idle", last_assistant_message_id: "a2" });
await flush();
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["reconciles"] == ["c1"]
    assert out["active"] is False
    assert out["states"] == [["idle", "c1"]]


def test_matching_answer_id_does_not_reconcile() -> None:
    out = _run(
        """
const h = makeHarness();
h.rendered = "a1";
h.watcher.observe("c1", 1, { state: "idle", last_assistant_message_id: "a1" });
await flush();
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["reconciles"] == []
    assert out["active"] is False


def test_reconcile_runs_on_every_status_response_not_just_the_ticket() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
await h.answer({ state: "idle", last_assistant_message_id: "a2" });
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["reconciles"] == ["c1"]
    assert out["active"] is False


def test_failed_reconciliation_is_retried_even_though_the_state_is_idle() -> None:
    out = _run(
        """
const h = makeHarness();
let attempts = 0;
h.reconcileImpl = async () => (++attempts < 3 ? { ok: false } : { ok: true });
h.watcher.observe("c1", 1, { state: "idle", last_assistant_message_id: "a2" });
await flush();
const first = snapshot(h);
await h.advance(3000);
await h.answer({ state: "idle", last_assistant_message_id: "a2" });
const second = snapshot(h);
await h.advance(3000);
await h.answer({ state: "idle", last_assistant_message_id: "a2" });
console.log(JSON.stringify({ first, second, end: snapshot(h) }));
"""
    )
    assert out["first"]["active"] is True
    assert out["first"]["timers"] == [3000]
    assert out["second"]["reconciles"] == ["c1", "c1"]
    assert out["second"]["active"] is True
    assert out["end"]["reconciles"] == ["c1", "c1", "c1"]
    assert out["end"]["active"] is False


def test_a_rejected_reconciliation_is_also_retried() -> None:
    out = _run(
        """
const h = makeHarness();
let attempts = 0;
h.reconcileImpl = async () => { if (++attempts === 1) throw new Error("boom"); return { ok: true }; };
h.watcher.observe("c1", 1, { state: "idle", last_assistant_message_id: "a2" });
await flush();
await h.advance(3000);
await h.answer({ state: "idle", last_assistant_message_id: "a2" });
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["reconciles"] == ["c1", "c1"]
    assert out["active"] is False


def test_late_response_after_switching_conversation_is_ignored() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
const pending = h.fetches[0];
h.chatId = "c2";
h.gen = 2;
h.watcher.stop();
pending.resolve({ state: "idle", last_assistant_message_id: "zzz" });
await flush();
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["states"] == [["running", "c1"]]
    assert out["reconciles"] == []
    assert out["timers"] == []
    assert out["active"] is False


def test_late_response_without_an_explicit_stop_is_still_ignored_after_a_switch() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
const pending = h.fetches[0];
h.chatId = "c2";
h.gen = 2;
pending.resolve({ state: "idle", last_assistant_message_id: "zzz" });
await flush();
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["states"] == [["running", "c1"]]
    assert out["reconciles"] == []
    assert out["active"] is False


def test_response_arriving_after_the_socket_resumed_streaming_is_dropped() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
h.live = true;
await h.answer({ state: "idle", last_assistant_message_id: "a2" });
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["states"] == [["running", "c1"]]
    assert out["reconciles"] == []
    assert out["active"] is False


def test_response_arriving_after_a_new_submit_is_dropped() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
h.submit = true;
await h.answer({ state: "idle", last_assistant_message_id: "a2" });
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["states"] == [["running", "c1"]]
    assert out["active"] is False


def test_only_one_request_is_outstanding() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
h.hidden = true;
h.watcher.visibilityChanged();
h.hidden = false;
h.watcher.visibilityChanged();
h.watcher.visibilityChanged();
await flush();
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["fetches"] == 1


def test_transient_failure_keeps_the_state_uncertain_and_keeps_polling() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
h.fetches[0].reject(Object.assign(new Error("502"), { status: 502 }));
await flush();
const afterFailure = snapshot(h);
await h.advance(15000);
await h.answer({ state: "running", last_assistant_message_id: "a1" });
console.log(JSON.stringify({ afterFailure, end: snapshot(h) }));
"""
    )
    assert out["afterFailure"]["states"][-1] == ["uncertain", "c1"]
    assert out["afterFailure"]["timers"] == [15000]
    assert out["afterFailure"]["active"] is True
    assert out["end"]["states"][-1] == ["running", "c1"]
    assert out["end"]["active"] is True


@pytest.mark.parametrize("status", [401, 403, 404])
def test_authorization_failure_stops_polling(status: int) -> None:
    out = _run(
        f"""
const h = makeHarness();
h.watcher.observe("c1", 1, {{ state: "running", last_assistant_message_id: "a1" }});
await h.advance(3000);
h.fetches[0].reject(Object.assign(new Error("denied"), {{ status: {status} }}));
await flush();
await h.advance(60000);
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["refused"] == [[status, "c1"]]
    assert out["fetches"] == 1
    assert out["timers"] == []
    assert out["active"] is False
    assert all(s[0] != "uncertain" for s in out["states"])


def test_polling_pauses_while_hidden_and_resumes_immediately_when_visible() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
h.hidden = true;
h.watcher.visibilityChanged();
const hiddenTimers = h.timers.length;
await h.advance(600000);
const hiddenFetches = h.fetches.length;
h.hidden = false;
h.watcher.visibilityChanged();
await flush();
const visibleFetches = h.fetches.length;
await h.answer({ state: "running", last_assistant_message_id: "a1" });
console.log(JSON.stringify({ hiddenTimers, hiddenFetches, visibleFetches, end: snapshot(h) }));
"""
    )
    assert out["hiddenTimers"] == 0
    assert out["hiddenFetches"] == 0
    assert out["visibleFetches"] == 1
    assert out["end"]["timers"] == [15000]


def test_response_landing_while_hidden_does_not_schedule_a_timer() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
h.hidden = true;
await h.answer({ state: "running", last_assistant_message_id: "a1" });
const hiddenSnapshot = snapshot(h);
h.hidden = false;
h.watcher.visibilityChanged();
await flush();
console.log(JSON.stringify({ hiddenSnapshot, fetches: h.fetches.length }));
"""
    )
    assert out["hiddenSnapshot"]["timers"] == []
    assert out["hiddenSnapshot"]["active"] is True
    assert out["fetches"] == 2


def test_observe_replaces_the_previous_watch() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
h.chatId = "c2";
h.gen = 2;
h.watcher.observe("c2", 2, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
console.log(JSON.stringify(snapshot(h)));
"""
    )
    assert out["fetches"] == 1


def test_assistant_id_is_read_from_the_rendered_fingerprint() -> None:
    out = _run(
        """
const fp = (rows) => JSON.stringify(rows);
console.log(JSON.stringify({
  none: assistantIdFromFingerprint(fp([["u1", "user", 1, 0, ""]])),
  last: assistantIdFromFingerprint(fp([["a1", "assistant"], ["u2", "user"], ["a2", "assistant"]])),
  missing: assistantIdFromFingerprint(null) === undefined,
  broken: assistantIdFromFingerprint("{") === undefined,
  copy: Object.keys(TURN_COPY),
}));
"""
    )
    assert out == {
        "none": None,
        "last": "a2",
        "missing": True,
        "broken": True,
        "copy": ["possibly_running", "uncertain"],
    }


def test_a_pending_tracked_turn_keeps_the_poll_alive_after_the_state_goes_idle_and_reports_its_outcome() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, {
  state: "running",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t1", seq: 1, state: "running", exec_state: "delivered", evidence: "unknown" }],
});
await h.advance(3000);
const firstAsk = h.fetches[0].tracked;
await h.answer({
  state: "idle",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t1", seq: 1, state: "running", exec_state: "delivered", evidence: "unknown" }],
});
const stillPolling = snapshot(h);
await h.advance(3000);
const secondAsk = h.fetches[1].tracked;
await h.answer({
  state: "idle",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t1", seq: 1, state: "interrupted", exec_state: "quiesced", evidence: "verified" }],
});
console.log(JSON.stringify({ firstAsk, secondAsk, stillPolling, end: snapshot(h), outcomes: h.outcomes }));
"""
    )
    assert out["firstAsk"] == ["t1"]
    assert out["secondAsk"] == ["t1"]
    assert out["stillPolling"]["timers"] == [3000]
    assert out["stillPolling"]["active"] is True
    assert out["outcomes"] == [["t1", "interrupted", "c1"]]
    assert out["end"]["timers"] == []
    assert out["end"]["active"] is False


def test_an_outcome_is_reported_once_and_only_for_turns_the_page_was_tracking() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "idle", last_assistant_message_id: "a1", turns: [] });
const idleStart = snapshot(h);
h.watcher.observe("c1", 1, {
  state: "idle",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t2", seq: 2, state: "queued", exec_state: "reserved", evidence: "unknown" }],
});
await h.advance(3000);
await h.answer({
  state: "idle",
  last_assistant_message_id: "a1",
  turns: [
    { turn_id: "t2", seq: 2, state: "completed", exec_state: "ended", evidence: "verified" },
    { turn_id: "other", seq: 1, state: "completed", exec_state: "ended", evidence: "verified" },
  ],
});
console.log(JSON.stringify({ idleStart, end: snapshot(h), outcomes: h.outcomes }));
"""
    )
    assert out["idleStart"]["active"] is False
    assert out["outcomes"] == [["t2", "completed", "c1"]]
    assert out["end"]["active"] is False


def test_tracking_is_capped_at_twenty_ids() -> None:
    out = _run(
        """
const h = makeHarness();
const turns = Array.from({ length: 30 }, (_, i) => ({ turn_id: "t" + i, seq: i, state: "queued", exec_state: "reserved", evidence: "unknown" }));
h.watcher.observe("c1", 1, { state: "idle", last_assistant_message_id: "a1", turns });
await h.advance(3000);
console.log(JSON.stringify({ asked: h.fetches[0].tracked.length }));
"""
    )
    assert out["asked"] == 20


def test_a_page_with_no_tracked_turn_asks_for_none() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
console.log(JSON.stringify({ asked: h.fetches[0].tracked }));
"""
    )
    assert out["asked"] == []


def test_quiesce_retry_backs_off_from_two_to_ten_seconds_and_stops_at_two_minutes() -> None:
    out = _run(
        """
const delays = [0, 1, 2, 3, 4, 5].map((attempt) => quiesceRetryDelay(0, 1000, attempt));
console.log(JSON.stringify({
  delays,
  atDeadline: quiesceRetryDelay(0, QUIESCE_DEADLINE_MS, 0),
  justBefore: quiesceRetryDelay(0, QUIESCE_DEADLINE_MS - 1, 0),
  copy: QUIESCE_COPY.chat_turn_quiescing,
  other: QUIESCE_COPY.chat_owned_elsewhere,
  outcomes: TURN_OUTCOME_COPY,
}));
"""
    )
    assert out["delays"] == [2000, 4000, 8000, 10000, 10000, 10000]
    assert out["atDeadline"] is None
    assert out["justBefore"] == 2000
    assert out["copy"] == "Finishing the interrupted answer\u2026"
    assert out["other"].startswith("Reconnecting")
    assert out["outcomes"]["not_answered"] == "Not answered \u2014 send again"


def test_tracked_turns_survive_a_reopen_and_the_outcome_copy_is_not_cleared_by_the_state_callback() -> None:
    out = _run(
        """
const order = [];
const h = makeHarness({
  onState: (state) => order.push("state:" + state),
  onTurnOutcome: (turn) => order.push("outcome:" + turn.state),
});
h.watcher.observe("c1", 1, {
  state: "running",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t1", seq: 1, state: "running", exec_state: "delivered", evidence: "unknown" }],
});
h.watcher.stop();
const carried = h.watcher.trackedIds("c1");
h.watcher.observe("c1", 1, { state: "running", last_assistant_message_id: "a1" });
await h.advance(3000);
const asked = h.fetches[0].tracked;
await h.answer({
  state: "idle",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t1", seq: 1, state: "interrupted", exec_state: "quiesced", evidence: "verified" }],
});
console.log(JSON.stringify({ carried, asked, order, other: h.watcher.trackedIds("other") }));
"""
    )
    assert out["carried"] == ["t1"]
    assert out["asked"] == ["t1"]
    assert out["order"][-2:] == ["state:idle", "outcome:interrupted"]
    assert out["other"] == []


def test_turn_state_reconciliation_is_skipped_deferred_or_run_now() -> None:
    out = _run(
        """
const act = (o) => turnStateReconcileAction(o);
console.log(JSON.stringify({
  completed: act({ outcome: "completed", turnInFlight: false, submitPending: false }),
  none: act({ outcome: undefined, turnInFlight: false, submitPending: false }),
  streaming: act({ outcome: "interrupted", turnInFlight: true, submitPending: false }),
  submitting: act({ outcome: "not_answered", turnInFlight: false, submitPending: true }),
  idle: act({ outcome: "interrupted", turnInFlight: false, submitPending: false }),
  lateCompleted: act({ outcome: "completed", late: true, turnInFlight: false, submitPending: false }),
}));
"""
    )
    assert out == {
        "completed": "skip",
        "none": "skip",
        "streaming": "defer",
        "submitting": "defer",
        "idle": "now",
        "lateCompleted": "now",
    }


def test_a_fetched_history_is_rendered_only_if_no_turn_or_submit_intervened() -> None:
    out = _run(
        """
const base = { genAtStart: 1, genNow: 1, markAtStart: 4, markNow: 4, turnInFlight: false, submitPending: false };
console.log(JSON.stringify({
  quiet: reconcileStillValid(base),
  switched: reconcileStillValid({ ...base, genNow: 2 }),
  submitted: reconcileStillValid({ ...base, markNow: 5 }),
  streaming: reconcileStillValid({ ...base, turnInFlight: true }),
  submitting: reconcileStillValid({ ...base, submitPending: true }),
}));
"""
    )
    assert out == {"quiet": True, "switched": False, "submitted": False, "streaming": False, "submitting": False}


def test_a_stop_is_reported_requested_until_confirmed_and_never_stopped_early() -> None:
    out = _run(
        """
console.log(JSON.stringify({
  requested: stopCopy({ stop: "requested", state: "running" }),
  requestedAfterOutcome: stopCopy({ stop: "requested", state: "completed" }),
  confirmed: stopCopy({ stop: "confirmed", state: "stopped" }),
  confirmedAfterAnswer: stopCopy({ stop: "confirmed", state: "completed" }),
  none: stopCopy({ state: "running" }),
  nothing: stopCopy(null),
  copy: STOP_COPY,
  unconfirmed: stopCopy({ stop: "unconfirmed", state: "completed" }),
  outcome: TURN_OUTCOME_COPY.stopped,
}));
"""
    )
    assert out["requested"] == out["requestedAfterOutcome"] == out["copy"]["requested"]
    assert len({out["requested"], out["confirmed"], out["confirmedAfterAnswer"], out["unconfirmed"]}) == 4
    assert out["confirmed"] == out["copy"]["confirmed"] == out["outcome"]
    assert out["confirmedAfterAnswer"] == out["copy"]["confirmedAfterAnswer"]
    assert out["none"] is None and out["nothing"] is None
    assert out["unconfirmed"] == out["copy"]["unconfirmed"]


def test_stop_targets_are_the_turns_the_page_showed_that_are_still_pending() -> None:
    out = _run(
        """
const pending = (id, state) => ({ turn_id: id, seq: 1, state, exec_state: "delivered", evidence: "unknown" });
console.log(JSON.stringify({
  known: stopTargetIds({ tracked: ["a"], streamingTurnId: "b", turnInFlight: true }),
  idle: stopTargetIds({ tracked: ["a"], streamingTurnId: "b", turnInFlight: false }),
  capped: stopTargetIds({ tracked: Array.from({ length: 12 }, (_, i) => `t${i}`), streamingTurnId: null, turnInFlight: true }).length,
  rolledOver: stopTargetsFromStatus(["old"], [pending("new", "running")]),
  stillPending: stopTargetsFromStatus(["a", "gone"], [pending("a", "running"), pending("b", "queued")]),
  unknownPage: stopTargetsFromStatus([], [pending("a", "running"), pending("b", "queued"), { turn_id: "c", state: "completed" }]),
  none: stopTargetsFromStatus([], undefined),
  staleKnown: stopTargetsFromStatus(["a"], [{ turn_id: "a", state: "completed", exec_state: "ended" }, pending("b", "running")], true),
  staleKnownIdle: stopTargetsFromStatus(["a"], [pending("b", "running")], false),
  byExecution: stopTargetsFromStatus([], [
    { turn_id: "answered", state: "completed", exec_state: "delivered", evidence: "unknown" },
    { turn_id: "stale", state: "stale", exec_state: "delivered", evidence: "unknown" },
    { turn_id: "over", state: "completed", exec_state: "ended", evidence: "verified" },
    { turn_id: "gone", state: "interrupted", exec_state: "quiesced", evidence: "verified" },
  ]),
}));
"""
    )
    assert out["known"] == ["a", "b"]
    assert out["idle"] == ["a"]
    assert out["capped"] == 8
    assert out["rolledOver"] == []
    assert out["stillPending"] == ["a"]
    assert out["unknownPage"] == ["a", "b"]
    assert out["none"] == []
    assert out["staleKnown"] == ["b"] and out["staleKnownIdle"] == []
    assert out["byExecution"] == ["answered", "stale"]


def test_the_stop_poll_ends_only_when_no_asked_turn_is_still_requested_and_gives_up_after_thirty_minutes() -> None:
    out = _run(
        """
const turn = (id, stop) => ({ turn_id: id, state: "completed", exec_state: "delivered", evidence: "unknown", stop });
console.log(JSON.stringify({
  open: stopResolved([turn("a", "requested"), turn("b", "confirmed")], ["a", "b"]),
  exhausted: stopResolved([turn("a", "unconfirmed")], ["a"]),
  closed: stopResolved([turn("a", "confirmed")], ["a"]),
  unrelated: stopResolved([turn("z", "requested")], ["a"]),
  missing: stopResolved([], ["a"]),
  early: stopPollDelay(0, 1000),
  backedOff: stopPollDelay(0, 1000, 20),
  pastTwoMinutes: stopPollDelay(0, 120000),
  late: stopPollDelay(0, 1800000),
}));
"""
    )
    assert out["open"] is False
    assert out["exhausted"] is True
    assert out["closed"] is True and out["unrelated"] is True and out["missing"] is True
    assert out["early"] == 3000
    assert out["backedOff"] == 30000
    assert out["pastTwoMinutes"] == 3000
    assert out["late"] is None


def test_a_terminal_turn_with_an_outstanding_stop_keeps_the_poll_alive_until_it_is_confirmed() -> None:
    out = _run(
        """
const h = makeHarness();
h.watcher.observe("c1", 1, {
  state: "idle",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t1", seq: 1, state: "completed", exec_state: "delivered", evidence: "unknown", stop: "requested" }],
});
const afterObserve = snapshot(h);
await h.advance(3000);
const asked = h.fetches[0].tracked;
await h.answer({
  state: "idle",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t1", seq: 1, state: "completed", exec_state: "delivered", evidence: "unknown", stop: "requested" }],
});
const stillPolling = snapshot(h);
await h.advance(3000);
await h.answer({
  state: "idle",
  last_assistant_message_id: "a1",
  turns: [{ turn_id: "t1", seq: 1, state: "completed", exec_state: "quiesced", evidence: "verified", stop: "confirmed" }],
});
console.log(JSON.stringify({ afterObserve, asked, stillPolling, end: snapshot(h), outcomes: h.outcomes, stops: h.stops }));
"""
    )
    assert out["afterObserve"]["timers"] == [3000]
    assert out["asked"] == ["t1"]
    assert out["stillPolling"]["timers"] == [3000]
    assert out["outcomes"] == [["t1", "completed", "c1"]]
    assert out["stops"] == [["t1", "c1"], ["t1", "c1"]]
    assert out["end"]["timers"] == [] and out["end"]["active"] is False


def test_each_stop_response_state_is_shown_explicitly_and_stopped_only_when_proven() -> None:
    out = _run(
        """
const t = (state) => ({ turn_id: "t", state });
console.log(JSON.stringify({
  onlyUnconfirmed: stopResultCopy([t("unconfirmed")]),
  requested: stopResultCopy([t("requested"), t("stopped")]),
  stopped: stopResultCopy([t("stopped")]),
  finished: stopResultCopy([t("finished")]),
  unconfirmedBeatsStopped: stopResultCopy([t("stopped"), t("unconfirmed")]),
  notFound: stopResultCopy([t("not_found")]),
  empty: stopResultCopy([]),
  copy: STOP_COPY,
}));
"""
    )
    copy = out["copy"]
    assert out["onlyUnconfirmed"] == copy["unconfirmed"]
    assert out["requested"] == copy["requested"]
    assert out["stopped"] == copy["confirmed"]
    assert out["finished"] == copy["confirmedAfterAnswer"]
    assert out["unconfirmedBeatsStopped"] == copy["unconfirmed"]
    assert out["notFound"] is None and out["empty"] is None


def test_the_poll_aggregates_every_requested_target_and_unconfirmed_outranks_stopped() -> None:
    out = _run(
        """
const turn = (id, stop, state = "stopped") => ({ turn_id: id, stop, state });
const ids = ["a", "b"];
console.log(JSON.stringify({
  mixed: stopPollCopy([turn("a", "unconfirmed"), turn("b", "confirmed")], ids),
  mixedReversed: stopPollCopy([turn("b", "confirmed"), turn("a", "unconfirmed")], ids),
  allProven: stopPollCopy([turn("a", "confirmed"), turn("b", "confirmed")], ids),
  stillRequested: stopPollCopy([turn("a", "requested"), turn("b", "confirmed")], ids),
  laterConfirmation: stopPollCopy([turn("a", "unconfirmed"), turn("b", "requested")], ids),
  outsideTargets: stopPollCopy([turn("z", "unconfirmed")], ids),
  copy: STOP_COPY,
}));
"""
    )
    copy = out["copy"]
    assert out["mixed"] == out["mixedReversed"] == copy["unconfirmed"]
    assert out["allProven"] == copy["confirmed"]
    assert out["stillRequested"] == out["laterConfirmation"] == copy["requested"]
    assert out["outsideTargets"] is None


def test_the_background_watcher_aggregates_every_stop_target_and_unconfirmed_outranks_stopped() -> None:
    out = _run(
        """
const h = makeHarness();
const turn = (id, stop) => ({ turn_id: id, seq: 1, state: "completed", exec_state: "ended", evidence: "unknown", stop });
h.watcher.observe("c1", 1, { state: "idle", last_assistant_message_id: "a1", turns: [turn("a", "requested"), turn("b", "requested")] });
await h.advance(3000);
await h.answer({ state: "idle", last_assistant_message_id: "a1", turns: [turn("a", "unconfirmed"), turn("b", "confirmed")] });
console.log(JSON.stringify({ summaries: h.summaries, copy: STOP_COPY, end: snapshot(h) }));
"""
    )
    assert out["summaries"][-1] == [out["copy"]["unconfirmed"], "c1"]
    assert out["summaries"][0][0] == out["copy"]["requested"]
    assert out["end"]["active"] is False


def test_socket_frames_polls_and_decisions_share_one_stop_line() -> None:
    out = _run(
        """
const line = createStopLine();
const first = line.merge([
  stopEntryFromDecision({ turn_id: "a", state: "requested" }),
  stopEntryFromDecision({ turn_id: "b", state: "requested" }),
]);
const afterPoll = line.merge([{ turn_id: "a", stop: "unconfirmed", state: "completed" }]);
const afterFrame = line.merge([{ turn_id: "b", stop: "confirmed", state: "stopped" }]);
const restarted = line.merge([stopEntryFromDecision({ turn_id: "a", state: "requested" })]);
const afterLaterProof = line.merge([{ turn_id: "a", stop: "confirmed", outcome: "stopped" }]);
console.log(JSON.stringify({
  first, afterPoll, afterFrame, afterLaterProof, restarted,
  decisions: ["stopped", "finished", "unconfirmed", "not_found"].map((state) => stopEntryFromDecision({ turn_id: "x", state })),
  copy: STOP_COPY,
}));
"""
    )
    copy = out["copy"]
    assert out["first"] == copy["requested"]
    assert out["afterPoll"] == copy["requested"]
    assert out["afterFrame"] == copy["unconfirmed"]
    assert out["afterLaterProof"] == copy["confirmed"]
    assert out["restarted"] == copy["requested"]
    assert out["decisions"][3] is None and out["decisions"][1]["state"] == "completed"


def test_a_confirmed_turn_is_never_downgraded_by_a_stale_response_and_the_poll_follows_the_line() -> None:
    out = _run(
        """
const line = createStopLine();
line.follow(["a", "b"]);
line.merge([{ turn_id: "a", stop: "requested" }, { turn_id: "b", stop: "requested" }]);
line.merge([{ turn_id: "a", stop: "confirmed", state: "stopped" }]);
const stale = line.merge([{ turn_id: "a", stop: "requested", state: "running" }, { turn_id: "b", stop: "requested" }]);
const staleUnconfirmed = line.merge([{ turn_id: "a", stop: "unconfirmed", state: "completed" }]);
const stillRequested = line.hasRequested(["a", "b"]);
line.merge([{ turn_id: "b", stop: "confirmed", state: "stopped" }]);
console.log(JSON.stringify({ stale, staleUnconfirmed, stillRequested, done: line.hasRequested(["a", "b"]), final: line.copy(), copy: STOP_COPY }));
"""
    )
    copy = out["copy"]
    assert out["stale"] == copy["requested"]
    assert out["staleUnconfirmed"] == copy["requested"]
    assert out["stillRequested"] is True and out["done"] is False
    assert out["final"] == copy["confirmed"]


def test_the_stop_line_follows_only_the_current_stop_not_old_unconfirmed_ones() -> None:
    out = _run(
        """
const watcherLine = createStopLine();
watcherLine.merge([{ turn_id: "old", stop: "unconfirmed", state: "completed" }]);
const onlyOld = watcherLine.copy();
const withNew = watcherLine.merge([{ turn_id: "new", stop: "requested" }]);
const afterConfirm = watcherLine.merge([{ turn_id: "new", stop: "confirmed", state: "stopped" }]);
const line = createStopLine();
line.merge([{ turn_id: "old", stop: "unconfirmed", state: "completed" }]);
line.follow(["new"]);
const followed = line.merge([{ turn_id: "new", stop: "confirmed", state: "stopped" }]);
console.log(JSON.stringify({ onlyOld, withNew, afterConfirm, followed, copy: STOP_COPY }));
"""
    )
    copy = out["copy"]
    assert out["onlyOld"] is None
    assert out["withNew"] == copy["requested"]
    assert out["afterConfirm"] == copy["confirmed"] == out["followed"]


def test_a_newer_stop_outside_the_followed_scope_replaces_it_and_a_reopen_resets_the_line() -> None:
    out = _run(
        """
const line = createStopLine();
line.follow(["a"]);
line.merge([{ turn_id: "a", stop: "confirmed", state: "stopped" }]);
const settled = line.copy();
const newer = line.merge([{ turn_id: "b", stop: "requested" }]);
const newerDone = line.merge([{ turn_id: "b", stop: "confirmed", state: "stopped" }]);
const reopened = createStopLine();
const fresh = reopened.merge([]);
console.log(JSON.stringify({ settled, newer, newerDone, fresh, copy: STOP_COPY }));
"""
    )
    copy = out["copy"]
    assert out["settled"] == copy["confirmed"]
    assert out["newer"] == copy["requested"]
    assert out["newerDone"] == copy["confirmed"]
    assert out["fresh"] is None


def test_the_stop_transport_is_chosen_from_durability_and_the_click_time_identity() -> None:
    out = _run(
        """
const click = { chatId: "A", socket: "s1" };
console.log(JSON.stringify({
  unknown: chooseStopTransport(null),
  undefinedIsUnknown: chooseStopTransport(undefined),
  socket: chooseStopTransport(false),
  http: chooseStopTransport(true),
  same: stopContextHolds(click, { chatId: "A", socket: "s1" }),
  otherChat: stopContextHolds(click, { chatId: "B", socket: "s1" }),
  otherSocket: stopContextHolds(click, { chatId: "A", socket: "s2" }),
  plainSocket: shouldSendSocketCancel({ transport: "socket", holds: true }),
  plainSocketSwitched: shouldSendSocketCancel({ transport: "socket", holds: false }),
  untrackedRunning: shouldSendSocketCancel({ transport: "http", holds: true, ids: [], untracked: true }),
  untrackedSwitched: shouldSendSocketCancel({ transport: "http", holds: false, ids: [], untracked: true }),
  trackedNothing: shouldSendSocketCancel({ transport: "http", holds: true, ids: [], untracked: false }),
  hasTargets: shouldSendSocketCancel({ transport: "http", holds: true, ids: ["t"], untracked: true }),
}));
"""
    )
    assert (out["unknown"], out["undefinedIsUnknown"], out["socket"], out["http"]) == ("unknown", "unknown", "socket", "http")
    assert out["same"] is True and out["otherChat"] is False and out["otherSocket"] is False
    assert out["plainSocket"] is True and out["plainSocketSwitched"] is False
    assert out["untrackedRunning"] is True and out["untrackedSwitched"] is False
    assert out["trackedNothing"] is False and out["hasTargets"] is False


def test_a_service_restart_close_reconnects_while_final_rejected_and_draining_closes_do_not() -> None:
    out = _run(
        """
const sets = { rejected: new Set([4404, 4409]), shuttingDown: new Set([4512]), quiesce: { chat_turn_quiescing: "x" } };
console.log(JSON.stringify({
  stopTeardown: wsCloseAction(1012, "stop_teardown", sets),
  clean: wsCloseAction(1000, "", sets),
  rejected: wsCloseAction(4404, "", sets),
  draining: wsCloseAction(4512, "", sets),
  quiescing: wsCloseAction(1013, "chat_turn_quiescing", sets),
  otherBusy: wsCloseAction(1013, "other", sets),
  abnormal: wsCloseAction(1006, "", sets),
}));
"""
    )
    assert out == {
        "stopTeardown": "reconnect",
        "clean": "final",
        "rejected": "rejected",
        "draining": "shutting_down",
        "quiescing": "quiesce_retry",
        "otherBusy": "reconnect",
        "abnormal": "reconnect",
    }
