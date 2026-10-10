from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MODULE_URL = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat_turn_status.js").as_uri()

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

HARNESS = r"""
import { wsCloseAction, stopContextHolds, chooseStopTransport, shouldSendSocketCancel, stopPollCopy, createStopLine, stopEntryFromDecision, createTurnStatusWatcher, assistantIdFromFingerprint, TURN_COPY, QUIESCE_COPY, QUIESCE_DEADLINE_MS, TURN_OUTCOME_COPY, STOP_COPY, quiesceRetryDelay, turnStateReconcileAction, reconcileStillValid, stopCopy, stopTargetIds, stopTargetsFromStatus, stopResolved, stopPollDelay, stopResultCopy } from MODULE_URL;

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
    script = (
        HARNESS.replace("MODULE_URL", json.dumps(MODULE_URL))
        + "\n(async () => {\n"
        + body
        + "\n})();"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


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
console.log(JSON.stringify({
  unknown: chooseStopTransport(null),
  undefinedIsUnknown: chooseStopTransport(undefined),
  socket: chooseStopTransport(false),
  http: chooseStopTransport(true),
  same: stopContextHolds("A", "s1", "A", "s1"),
  otherChat: stopContextHolds("A", "s1", "B", "s1"),
  otherSocket: stopContextHolds("A", "s1", "A", "s2"),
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
