export const TURN_COPY = Object.freeze({
  possibly_running: "This answer may still be running",
  uncertain: "Cannot confirm whether this answer is still running",
});

export const TURN_OUTCOME_COPY = Object.freeze({
  interrupted: "This answer was interrupted — ask again if you still need it",
  not_answered: "Not answered — send again",
  stopped: "Stopped",
});

export const STOP_COPY = Object.freeze({
  requested: "Stop requested \u2014 waiting for confirmation",
  confirmed: "Stopped",
  confirmedAfterAnswer: "Stopped \u2014 the answer had already finished",
  unconfirmed: "Stop not confirmed \u2014 the answer may still be running",
  unknown: "Could not check whether Stop is available \u2014 try again",
});

export const STOP_POLL_MS = 3000;
export const STOP_POLL_MAX_MS = 30000;
export const STOP_POLL_DEADLINE_MS = 1800000;
export const STOP_MAX_TURNS = 8;

export function stopCopy(turn) {
  if (!turn || !turn.stop) return null;
  if (turn.stop === "requested") return STOP_COPY.requested;
  if (turn.stop === "unconfirmed") return STOP_COPY.unconfirmed;
  return turn.state === "completed" ? STOP_COPY.confirmedAfterAnswer : STOP_COPY.confirmed;
}

export function stopTargetIds({ tracked, streamingTurnId, turnInFlight }) {
  const ids = new Set(tracked || []);
  if (turnInFlight && typeof streamingTurnId === "string" && streamingTurnId) ids.add(streamingTurnId);
  return [...ids].slice(0, STOP_MAX_TURNS);
}

const STOP_EXEC_STATES = new Set(["reserved", "delivered", "ambiguous"]);

export function pendingStopIds(turns) {
  if (!Array.isArray(turns)) return [];
  return turns
    .filter(
      (t) =>
        t &&
        typeof t.turn_id === "string" &&
        (STOP_EXEC_STATES.has(t.exec_state) || (!t.exec_state && PENDING_TURN_STATES.has(t.state))),
    )
    .map((t) => t.turn_id)
    .slice(0, STOP_MAX_TURNS);
}

export function stopTargetsFromStatus(known, turns, turnInFlight = false) {
  const pending = pendingStopIds(turns);
  if (!known || !known.length) return pending;
  const shown = pending.filter((id) => known.includes(id));
  if (shown.length || !turnInFlight) return shown;
  return pending;
}

export function stopPollCopy(turns, ids) {
  const wanted = new Set(ids);
  const states = [];
  for (const turn of Array.isArray(turns) ? turns : []) {
    if (!turn || !wanted.has(turn.turn_id)) continue;
    if (turn.stop === "requested") states.push({ state: "requested" });
    else if (turn.stop === "unconfirmed") states.push({ state: "unconfirmed" });
    else if (turn.stop === "confirmed") states.push({ state: turn.state === "completed" ? "finished" : "stopped" });
  }
  return stopResultCopy(states);
}

export function stopEntryFromDecision(decision) {
  if (!decision || typeof decision.turn_id !== "string") return null;
  if (decision.state === "requested") return { turn_id: decision.turn_id, stop: "requested" };
  if (decision.state === "unconfirmed") return { turn_id: decision.turn_id, stop: "unconfirmed" };
  if (decision.state === "stopped") return { turn_id: decision.turn_id, stop: "confirmed", state: "stopped" };
  if (decision.state === "finished") return { turn_id: decision.turn_id, stop: "confirmed", state: "completed" };
  return null;
}

export function createStopLine() {
  const entries = new Map();
  let targets = null;
  function visible() {
    if (targets) return [...targets];
    return [...entries.keys()].filter((id) => entries.get(id).active);
  }
  function copy() {
    return stopPollCopy([...entries.values()], visible());
  }
  function merge(turns) {
    const incoming = Array.isArray(turns) ? turns : [];
    if (targets) {
      const fresh = incoming.filter((t) => t && t.stop === "requested" && !targets.has(t.turn_id));
      if (fresh.length) targets = new Set(fresh.map((t) => t.turn_id));
    }
    for (const turn of incoming) {
      if (!turn || typeof turn.turn_id !== "string" || !turn.stop) continue;
      const previous = entries.get(turn.turn_id);
      if (previous && previous.stop === "confirmed") continue;
      entries.set(turn.turn_id, {
        turn_id: turn.turn_id,
        stop: turn.stop,
        state: turn.state ?? turn.outcome ?? (previous ? previous.state : undefined),
        active: Boolean(previous && previous.active) || turn.stop !== "unconfirmed",
      });
    }
    return copy();
  }
  function follow(ids) {
    targets = new Set(ids);
    return copy();
  }
  function hasRequested(ids) {
    return ids.some((id) => entries.get(id)?.stop === "requested");
  }
  return { merge, follow, copy, hasRequested, clear: () => entries.clear() };
}

export function stopResolved(turns, ids) {
  const wanted = new Set(ids);
  const seen = new Map((Array.isArray(turns) ? turns : []).map((t) => [t.turn_id, t]));
  for (const id of wanted) {
    const turn = seen.get(id);
    if (turn && turn.stop === "requested") return false;
  }
  return true;
}

export function stopPollDelay(startedAt, now, attempt = 0) {
  if (now - startedAt >= STOP_POLL_DEADLINE_MS) return null;
  return Math.min(STOP_POLL_MAX_MS, Math.round(STOP_POLL_MS * 1.5 ** attempt));
}

export function stopResultCopy(turns) {
  const states = new Set((Array.isArray(turns) ? turns : []).map((t) => t && t.state));
  if (states.has("requested")) return STOP_COPY.requested;
  if (states.has("unconfirmed")) return STOP_COPY.unconfirmed;
  if (states.has("stopped")) return STOP_COPY.confirmed;
  if (states.has("finished")) return STOP_COPY.confirmedAfterAnswer;
  return null;
}

export const QUIESCE_COPY = Object.freeze({
  chat_turn_quiescing: "Finishing the interrupted answer\u2026",
  chat_owned_elsewhere: "Reconnecting to the server that runs this conversation\u2026",
});

const PENDING_TURN_STATES = new Set(["queued", "running", "stale", "quiescing"]);

export const QUIESCE_DEADLINE_MS = 120000;
const QUIESCE_FIRST_DELAY_MS = 2000;
const QUIESCE_MAX_DELAY_MS = 10000;
const MAX_TRACKED_TURNS = 20;

export function turnStateReconcileAction({ outcome, late, turnInFlight, submitPending }) {
  if (!outcome || (outcome === "completed" && !late)) return "skip";
  return turnInFlight || submitPending ? "defer" : "now";
}

export function reconcileStillValid({ genAtStart, genNow, markAtStart, markNow, turnInFlight, submitPending }) {
  return genAtStart === genNow && markAtStart === markNow && !turnInFlight && !submitPending;
}

export function quiesceRetryDelay(startedAt, now, attempt) {
  if (now - startedAt >= QUIESCE_DEADLINE_MS) return null;
  return Math.min(QUIESCE_MAX_DELAY_MS, QUIESCE_FIRST_DELAY_MS * 2 ** attempt);
}

const BUSY_STATES = new Set(["running", "possibly_running", "uncertain"]);
const REFUSED_STATUSES = new Set([401, 403, 404]);

export function assistantIdFromFingerprint(fingerprint) {
  if (typeof fingerprint !== "string") return undefined;
  let rows;
  try {
    rows = JSON.parse(fingerprint);
  } catch {
    return undefined;
  }
  if (!Array.isArray(rows)) return undefined;
  for (let i = rows.length - 1; i >= 0; i--) {
    if (Array.isArray(rows[i]) && rows[i][1] === "assistant") return rows[i][0] ?? null;
  }
  return null;
}

export function createTurnStatusWatcher(deps) {
  const {
    fetchStatus,
    now,
    setTimer,
    clearTimer,
    isHidden,
    socketLive,
    currentChatId,
    openGeneration,
    submitPending,
    renderedAssistantId,
    reconcile,
    onState,
    onRefused,
    onTurnOutcome = () => {},
    onStopRequested = () => {},
    onStopTurns = () => {},
    fastMs = 3000,
    slowMs = 15000,
    slowAfterMs = 120000,
  } = deps;

  let session = null;
  const carried = new Map();

  function trackedFor(chatId) {
    for (const key of [...carried.keys()]) if (key !== chatId) carried.delete(key);
    let set = carried.get(chatId);
    if (!set) {
      set = new Set();
      carried.set(chatId, set);
    }
    return set;
  }

  function retire(s) {
    if (session !== s) return;
    if (s.timer !== null) clearTimer(s.timer);
    session = null;
  }

  function alive(s) {
    if (session !== s) return false;
    if (currentChatId() !== s.chatId || openGeneration() !== s.gen || socketLive() || submitPending()) {
      retire(s);
      return false;
    }
    return true;
  }

  function delayFor(s) {
    if (s.errored) return slowMs;
    return now() - s.startedAt > slowAfterMs ? slowMs : fastMs;
  }

  function schedule(s) {
    if (s.timer !== null) {
      clearTimer(s.timer);
      s.timer = null;
    }
    if (isHidden()) {
      s.paused = true;
      return;
    }
    s.timer = setTimer(() => {
      s.timer = null;
      tick(s);
    }, delayFor(s));
  }

  function continueOrRetire(s) {
    if (!alive(s)) return;
    if (s.inFlight || s.reconciling) return;
    if (BUSY_STATES.has(s.state) || s.tracked.size > 0 || s.reconcilePending || s.errored) schedule(s);
    else retire(s);
  }

  function startReconcile(s, answerId) {
    if (s.reconciling) return;
    s.reconciling = true;
    s.reconcilePending = true;
    const done = (ok) => {
      s.reconciling = false;
      if (session !== s) return;
      if (ok) {
        s.reconciledFor = answerId;
        s.reconcilePending = false;
      }
      continueOrRetire(s);
    };
    Promise.resolve()
      .then(() => reconcile(s.chatId))
      .then(
        (result) => done(!result || result.ok !== false),
        () => done(false),
      );
  }

  function absorbTurns(s, turns) {
    if (!Array.isArray(turns)) return;
    for (const turn of turns) {
      if (!turn || typeof turn.turn_id !== "string") continue;
      if (PENDING_TURN_STATES.has(turn.state) || turn.stop === "requested") {
        if (s.tracked.size < MAX_TRACKED_TURNS) s.tracked.add(turn.turn_id);
        if (turn.stop === "requested") onStopRequested(turn, s.chatId);
      } else if (s.tracked.delete(turn.turn_id)) {
        onTurnOutcome(turn, s.chatId);
      }
    }
    const stopTurns = turns.filter((t) => t && typeof t.turn_id === "string" && t.stop);
    if (stopTurns.length) onStopTurns(stopTurns, s.chatId);
  }

  function handle(s, status) {
    s.state = status.state;
    onState(status.state, s.chatId);
    absorbTurns(s, status.turns);
    const answerId = status.last_assistant_message_id;
    if (answerId !== undefined && answerId !== s.reconciledFor && answerId !== renderedAssistantId(s.chatId)) {
      startReconcile(s, answerId);
    }
    continueOrRetire(s);
  }

  function tick(s) {
    if (!alive(s)) return;
    if (isHidden()) {
      s.paused = true;
      return;
    }
    if (s.inFlight) return;
    s.inFlight = true;
    Promise.resolve()
      .then(() => fetchStatus(s.chatId, [...s.tracked]))
      .then(
        (status) => {
          s.inFlight = false;
          if (!alive(s)) return;
          s.errored = false;
          handle(s, status);
        },
        (err) => {
          s.inFlight = false;
          if (!alive(s)) return;
          if (err && REFUSED_STATUSES.has(err.status)) {
            retire(s);
            onRefused(err, s.chatId);
            return;
          }
          s.errored = true;
          s.state = "uncertain";
          onState("uncertain", s.chatId);
          continueOrRetire(s);
        },
      );
  }

  function observe(chatId, gen, status) {
    stop();
    if (!status || !status.state) return;
    const s = {
      chatId,
      gen,
      startedAt: now(),
      state: status.state,
      timer: null,
      inFlight: false,
      paused: false,
      errored: false,
      tracked: trackedFor(chatId),
      reconciling: false,
      reconcilePending: false,
      reconciledFor: undefined,
    };
    session = s;
    handle(s, status);
  }

  function stop() {
    if (session) retire(session);
  }

  function visibilityChanged() {
    const s = session;
    if (!s) return;
    if (isHidden()) {
      if (s.timer !== null) {
        clearTimer(s.timer);
        s.timer = null;
      }
      s.paused = true;
      return;
    }
    if (s.paused) {
      s.paused = false;
      tick(s);
    }
  }

  function trackedIds(chatId) {
    return [...(carried.get(chatId) || [])].slice(0, MAX_TRACKED_TURNS);
  }

  function untrack(chatId, turnId) {
    const set = carried.get(chatId);
    if (set) set.delete(turnId);
  }

  return { observe, stop, visibilityChanged, trackedIds, untrack, isActive: () => session !== null };
}

export function wsCloseAction(code, reason, { rejected, shuttingDown, quiesce }) {
  if (rejected.has(code)) return "rejected";
  if (shuttingDown.has(code)) return "shutting_down";
  if (code === 1013 && quiesce[reason]) return "quiesce_retry";
  if (code === 1000) return "final";
  return "reconnect";
}

export function stopContextHolds(clickChat, clickSocket, nowChat, nowSocket) {
  return clickChat === nowChat && clickSocket === nowSocket;
}

export function chooseStopTransport(durable) {
  if (durable === null || durable === undefined) return "unknown";
  return durable ? "http" : "socket";
}

export function shouldSendSocketCancel({ transport, holds, ids = [], untracked = false }) {
  if (!holds) return false;
  if (transport === "socket") return true;
  return transport === "http" && ids.length === 0 && untracked === true;
}

export const SOCKET_PROBE_CHECK_MS = 5000;
export const SOCKET_PROBE_AFTER_MS = 20000;
export const SOCKET_PROBE_DEADLINE_MS = 15000;
export const SOCKET_PROBE_SUBMIT_DEADLINE_MS = 45000;
export const SOCKET_PROBE_STALE_RECHECK_MS = 3000;
export const SOCKET_PROBE_STALE_PONGS = 2;

export function createSocketProbe({ now, sendPing, isActive, awaitingSubmit = () => false, onDead, onStale }) {
  let lastFrameAt = now();
  let pingAt = null;
  let stalePongs = 0;

  function reset() {
    lastFrameAt = now();
    pingAt = null;
    stalePongs = 0;
  }

  function noteFrame() {
    lastFrameAt = now();
  }

  function check() {
    if (!isActive()) {
      reset();
      return;
    }
    const t = now();
    if (pingAt !== null && lastFrameAt > pingAt) pingAt = null;
    if (pingAt !== null) {
      const deadline = awaitingSubmit() ? SOCKET_PROBE_SUBMIT_DEADLINE_MS : SOCKET_PROBE_DEADLINE_MS;
      if (t - pingAt >= deadline) {
        reset();
        onDead();
      }
      return;
    }
    if (t - lastFrameAt >= SOCKET_PROBE_AFTER_MS && sendPing()) pingAt = t;
  }

  function pong(frame) {
    pingAt = null;
    if (!isActive() || awaitingSubmit() || !frame || frame.turn_in_flight !== false) {
      stalePongs = 0;
      return;
    }
    stalePongs += 1;
    if (stalePongs >= SOCKET_PROBE_STALE_PONGS) {
      reset();
      onStale();
      return;
    }
    lastFrameAt = now() - SOCKET_PROBE_AFTER_MS + SOCKET_PROBE_STALE_RECHECK_MS;
  }

  return { reset, noteFrame, check, pong };
}
