export const TURN_COPY = Object.freeze({
  possibly_running: "This answer may still be running",
  uncertain: "Cannot confirm whether this answer is still running",
});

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
    fastMs = 3000,
    slowMs = 15000,
    slowAfterMs = 120000,
  } = deps;

  let session = null;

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
    if (BUSY_STATES.has(s.state) || s.reconcilePending || s.errored) schedule(s);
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

  function handle(s, status) {
    s.state = status.state;
    onState(status.state, s.chatId);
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
      .then(() => fetchStatus(s.chatId))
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

  return { observe, stop, visibilityChanged, isActive: () => session !== null };
}
