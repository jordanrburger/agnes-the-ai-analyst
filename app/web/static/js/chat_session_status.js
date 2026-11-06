/* =====================================================================
 * chat_session_status.js — the live status dot on every conversation row,
 * and the opt-in browser notification behind it.
 *
 * WHY THIS EXISTS. The browser holds exactly ONE chat socket, to the
 * conversation that is open, and closes it on a switch (chat.js's
 * openSession). Everything else keeps running server-side: a turn left
 * behind goes on streaming, and an approval or a question raised on a
 * background conversation stays pending for its whole timeout. All of that
 * is actionable — and until this module there was nothing that could tell
 * the page about it, so the only way to find out was to open every
 * conversation and look. Hence a per-USER status stream (one socket, every
 * session the caller owns) feeding one indicator per row.
 *
 * THE TWO-RENDERER CONTRACT. The history list has two renderers — chat.js
 * on /chat, rail_history.js on every other rail page (see that file's
 * header for why) — and this module is the single owner of the indicator
 * for both: each renderer calls `decorateRow(li, session)` right after it
 * appends the row's label, and nothing else about the dot lives in either.
 * `decorateRow` is idempotent and reads the module's OWN cached status, so
 * a re-render (loadSidebar runs on every pin, rename and delete) never
 * drops or staleness-flips an indicator.
 *
 * THE TRANSPORT. POST /api/chat/status/ticket mints a one-shot ticket; the
 * socket at WS /api/chat/status/stream?ticket=… says {"type":"ready"} and
 * then forwards a {"type":"session_status", …} frame on every change. On
 * `ready` we re-read GET /api/chat/sessions, whose rows carry the same
 * payload under `status` — that is the first paint AND the gap-healer after
 * a reconnect. Nothing here is load-bearing: no ticket, no endpoint (an
 * older server), no chat grant or no Notification API all leave the rail
 * exactly as it was before this file existed.
 *
 * Classic `defer` IIFE rather than a module, for rail_history.js's reason:
 * it is loaded from the rail partial on every page, next to scripts that
 * are not modules, and publishes one global — `window.agnesSessionStatus`.
 * ===================================================================== */
(function () {
  "use strict";

  // Loaded once from _app_rail.html, but the rail partial renders on /chat
  // too — where chat.js then calls into this. A second execution would open a
  // second socket and double every notification.
  if (window.agnesSessionStatus) return;

  // ── pure: begin ──
  // Everything between these two markers is pure: no window, no document, no
  // localStorage, no fetch. tests/test_chat_session_status_ui.py slices this
  // exact region out of the file and runs it under node with no stubs at all,
  // so the decision rules below are tested as shipped rather than re-described
  // in a test. Keep it that way — a `document.` in here breaks the harness.

  /** Order two ISO-8601 instants. Falls back to string ordering for anything
   *  Date cannot parse (including the empty string, which is how a payload
   *  with no `at` sorts before every real timestamp). */
  function compareAt(a, b) {
    const ta = Date.parse(a);
    const tb = Date.parse(b);
    if (!Number.isNaN(ta) && !Number.isNaN(tb)) return ta === tb ? 0 : ta < tb ? -1 : 1;
    const sa = String(a);
    const sb = String(b);
    return sa === sb ? 0 : sa < sb ? -1 : 1;
  }

  /** What to draw on a row, or null for nothing.
   *
   *  `running` and `attention` are states of the world — they show whatever
   *  the reader has seen. `done` and `error` are NEWS, so they are relative
   *  to `seenAt` (the `at` of the last status this reader looked at): an
   *  answer you already read leaves no tick behind. `cancelled` is never
   *  news — the reader is the one who cancelled it. */
  const AVATAR_STATE = { running: "working", attention: "attention", done: "success", error: "error" };

  function deriveIndicator(status, seenAt) {
    if (!status || !status.state) return null;
    if (status.state === "running") return "running";
    if (status.state === "awaiting_approval" || status.state === "awaiting_answer") return "attention";
    if (status.state !== "idle") return null;
    const outcome = status.outcome;
    if (!outcome || outcome === "cancelled") return null;
    const at = status.at ? String(status.at) : "";
    const seen = seenAt ? String(seenAt) : "";
    if (seen && compareAt(seen, at) >= 0) return null;
    if (outcome === "completed") return "done";
    if (outcome === "error" || outcome === "budget") return "error";
    return null;
  }

  /** Whether this status change is worth a desktop notification.
   *
   *  The suppressions are what keep it from being noise: the preference must
   *  be on; `prev == null` is the snapshot we take on connect, not a change
   *  the reader missed; and a conversation that is open in a visible, focused
   *  tab is already showing the reader the very thing we would notify about.
   *  What remains is a transition INTO "I need something from you", and the
   *  end of a run — never a cancellation, which the reader performed. */
  function shouldNotify(opts) {
    const o = opts || {};
    if (!o.enabled) return false;
    const status = o.status;
    if (!status || !status.state) return false;
    const prev = o.prev;
    if (prev === null || prev === undefined) return false;
    const isCurrent = !!o.currentChatId && status.chat_id === o.currentChatId;
    if (isCurrent && o.visible && o.focused) return false;
    const state = status.state;
    const prevState = prev.state || null;
    if (state === prevState && (status.outcome || null) === (prev.outcome || null)) return false;
    if (state === "awaiting_approval" || state === "awaiting_answer") return prevState !== state;
    if (state === "idle" && prevState === "running") {
      const outcome = status.outcome;
      return outcome === "completed" || outcome === "error" || outcome === "budget";
    }
    return false;
  }

  /** The two lines of a notification. `title` is the conversation's name as
   *  the row shows it; anything blank falls back rather than rendering a
   *  notification whose body is empty.
   *
   *  `brand` is the instance's configurable product name (see
   *  chat_errors.js's own `BRAND`); this module is a classic, non-module
   *  script (see the file header), so it cannot `import` that export and
   *  instead takes the same value as a parameter from the caller, which DOES
   *  have `window` — this function stays inside the pure region below,
   *  which the node harness runs with no `window` at all. Defaults to the
   *  literal "Agnes" so every existing call in this file and its tests keeps
   *  working unchanged. */
  function notificationCopy(status, title, brand) {
    const name = (title && String(title).trim()) || "Untitled chat";
    const brandName = (brand && String(brand).trim()) || "Agnes";
    const state = status && status.state;
    if (state === "awaiting_approval") {
      return { title: brandName + " needs your input", body: name + ": approve a tool call" };
    }
    if (state === "awaiting_answer") {
      return { title: brandName + " needs your input", body: name + ": answer a question" };
    }
    const outcome = status && status.outcome;
    if (outcome === "error" || outcome === "budget") return { title: "Turn failed", body: name };
    return { title: "Answer ready", body: name };
  }

  /** How many conversations are waiting on the reader — the number the tab
   *  title carries. Accepts the module's Map or a plain object, so a caller
   *  (and the harness) can hand over either. */
  function attentionCount(statusMap) {
    if (!statusMap) return 0;
    let n = 0;
    const count = (status) => {
      if (deriveIndicator(status, null) === "attention") n += 1;
    };
    if (typeof statusMap.forEach === "function" && typeof statusMap.get === "function") {
      statusMap.forEach((status) => count(status));
    } else {
      for (const key of Object.keys(statusMap)) count(statusMap[key]);
    }
    return n;
  }
  // ── pure: end ──

  // ---- State ------------------------------------------------------------
  // `seen` is soft, per-browser state: it exists so a "finished while you
  // were away" tick survives a reload while it is still unread, and stops
  // existing the moment it is read. Storage being unavailable (private mode)
  // costs a tick across reloads and nothing else, so every access is
  // try/caught rather than guarded.
  const SEEN_KEY = "agnes.sessionStatus.seen";
  const NOTIFY_PREF_KEY = "agnes.notify.browser";

  const INDICATOR_LABEL = {
    running: "Running",
    attention: "Needs your input",
    done: "Finished",
    error: "Failed",
  };

  const INDICATOR_TONE = { running: "running", attention: "needs-you", done: "found", error: "failed" };
  const INDICATOR_COLOR = { running: "info", attention: "warning", done: "neutral", error: "destructive" };
  const INDICATOR_SHAPE = { running: "loader-circle", attention: "triangle-alert", error: "octagon-alert" };

  function indicatorMark(indicator) {
    const mark = document.createElement("span");
    mark.className = "status-mark status-mark--compact";
    mark.setAttribute("data-tone", INDICATOR_TONE[indicator]);
    mark.setAttribute("data-color", INDICATOR_COLOR[indicator]);
    mark.setAttribute("aria-hidden", "true");
    const box = document.createElement("span");
    box.className = "status-mark__box";
    const shape = INDICATOR_SHAPE[indicator];
    if (shape) {
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("class", "ds-icon status-mark__shape" + (indicator === "running" ? " status-mark__spin" : ""));
      svg.setAttribute("aria-hidden", "true");
      const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
      use.setAttribute("href", "#" + shape);
      svg.appendChild(use);
      box.appendChild(svg);
    } else {
      const dot = document.createElement("span");
      dot.className = "status-mark__dot";
      dot.setAttribute("aria-hidden", "true");
      box.appendChild(dot);
    }
    mark.appendChild(box);
    return mark;
  }

  const statusByChat = new Map();
  const lastNotified = new Map();
  let seen = loadSeen();
  let currentChatId = null;
  // Captured before anything can prefix it, so returning to zero restores the
  // page's own title exactly rather than a stripped approximation.
  const originalTitle = document.title;

  function loadSeen() {
    try {
      const raw = localStorage.getItem(SEEN_KEY);
      const parsed = raw ? JSON.parse(raw) : null;
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function persistSeen() {
    try {
      localStorage.setItem(SEEN_KEY, JSON.stringify(seen));
    } catch (_) {
      /* soft state — the in-memory copy still holds for this page load */
    }
  }

  // ---- Rows -------------------------------------------------------------

  /** Every rendered row for a conversation: the feed plus the pinned shelf,
   *  which both renderers fill (see rail_history.js). Matched by reading
   *  `dataset.id` rather than building a selector out of an id that came from
   *  the server — there is no selector to escape this way. */
  function rowsFor(chatId) {
    const out = [];
    for (const listId of ["chat-list", "pinned-chat-list"]) {
      const ul = document.getElementById(listId);
      if (!ul) continue;
      for (const li of ul.querySelectorAll("li[data-id]")) {
        if (li.dataset.id === chatId) out.push(li);
      }
    }
    return out;
  }

  /** The conversation's name as the reader sees it. `data-full-title` is
   *  chat.js's stash for a collapsed (initials-only) sidebar — without it a
   *  notification from a collapsed topnav would be titled "R". */
  function rowTitle(chatId) {
    for (const li of rowsFor(chatId)) {
      const label = li.querySelector(".cloud-chat-list-label");
      if (!label) continue;
      const text = label.dataset.fullTitle || label.textContent || "";
      if (text.trim()) return text.trim();
    }
    return "Untitled chat";
  }

  /** Record a status if it is not older than what we already hold. Returns
   *  whether it landed, so a late/duplicate frame can be dropped whole
   *  instead of re-firing the notification the fresher one already fired. */
  function record(chatId, status) {
    if (!status || !status.state) return false;
    const known = statusByChat.get(chatId);
    if (known && compareAt(String(known.at || ""), String(status.at || "")) > 0) return false;
    // The sessions-list snapshot is the frame minus `type`, so it normally
    // carries its own chat_id — stamp it when it doesn't, because shouldNotify
    // reads it to decide whether this is the conversation on screen.
    statusByChat.set(chatId, status.chat_id ? status : { ...status, chat_id: chatId });
    return true;
  }

  /** Ensure the row carries exactly the indicator its status implies.
   *
   *  Idempotent, and safe to call on a row this module has never seen: it
   *  takes the REST snapshot off `session.status` on the first render and
   *  then prefers whatever it already holds, so a re-render mid-turn cannot
   *  put a stale "idle" back on a running conversation. */
  function decorateRow(li, session) {
    if (!li) return;
    const chatId = (session && session.id) || li.dataset.id;
    if (!chatId) return;
    if (session && session.status) record(chatId, session.status);
    const status = statusByChat.get(chatId) || null;
    const indicator = deriveIndicator(status, seen[chatId] || null);
    const mark = li.querySelector(".agent-mark[data-agent-avatar-kind]");
    if (mark) {
      const face = AVATAR_STATE[indicator] || "idle";
      if (mark.dataset.agentAvatarState !== face) mark.dataset.agentAvatarState = face;
    }
    let dot = li.querySelector(".cloud-chat-list-status");
    if (!indicator) {
      if (dot) dot.remove();
      return;
    }
    if (!dot) {
      dot = document.createElement("span");
      dot.className = "cloud-chat-list-status";
      dot.setAttribute("role", "img");
      const label = li.querySelector(".cloud-chat-list-label");
      // Right after the label, i.e. before the surface/paused/pin badges and
      // the row menu: the state of the conversation reads with its name, and
      // the badges keep their order relative to each other.
      if (label) label.after(dot);
      else li.appendChild(dot);
    }
    if (dot.dataset.state !== indicator) {
      dot.dataset.state = indicator;
      const previous = dot.querySelector(".status-mark");
      if (previous) previous.remove();
      dot.appendChild(indicatorMark(indicator));
    }
    dot.classList.toggle("is-on-avatar", !!mark);
    dot.setAttribute("aria-label", INDICATOR_LABEL[indicator] || "");
    dot.title = INDICATOR_LABEL[indicator] || "";
    syncChatsBadge();
  }

  function syncChatsBadge() {
    const n = attentionCount(statusByChat);
    for (const id of ["nav-chats", "rail-chats-toggle"]) {
      const el = document.getElementById(id);
      if (!el) continue;
      if (n > 0) el.dataset.attention = String(n);
      else delete el.dataset.attention;
    }
    const toggle = document.getElementById("rail-chats-toggle");
    if (!toggle) return;
    if (n > 0) toggle.setAttribute("aria-label", "Chats, " + n + (n === 1 ? " needs" : " need") + " you");
    else toggle.removeAttribute("aria-label");
  }

  function redecorate(chatId) {
    for (const li of rowsFor(chatId)) decorateRow(li, null);
  }

  function syncTitle() {
    syncChatsBadge();
    const n = attentionCount(statusByChat);
    document.title = n > 0 ? "(" + n + ") " + originalTitle : originalTitle;
  }

  // ---- Seen -------------------------------------------------------------

  function rememberSeen(chatId) {
    const status = statusByChat.get(chatId);
    const at = (status && status.at) || new Date().toISOString();
    if (seen[chatId] === at) return false;
    seen[chatId] = at;
    persistSeen();
    return true;
  }

  function markSeen(chatId) {
    if (!chatId) return;
    rememberSeen(chatId);
    redecorate(chatId);
    syncTitle();
  }

  // ---- Notifications ----------------------------------------------------

  function notificationsSupported() {
    return "Notification" in window;
  }

  function isBrowserNotifyEnabled() {
    if (!notificationsSupported()) return false;
    let pref = null;
    try {
      pref = localStorage.getItem(NOTIFY_PREF_KEY);
    } catch (_) {
      pref = null;
    }
    // Both halves are required: a granted permission the user never asked us
    // to use is not consent, and a stored preference outlives a permission
    // revoked in browser settings.
    return pref === "1" && window.Notification.permission === "granted";
  }

  /** Ask for permission (when it has not been decided) and store the
   *  preference on a grant. Resolves to the resulting permission string —
   *  "granted" / "denied" / "default", or "unsupported" where there is no
   *  Notification API at all — so a caller can say what happened. */
  function enableBrowserNotifications() {
    if (!notificationsSupported()) return Promise.resolve("unsupported");
    const Notif = window.Notification;
    const settle = (permission) => {
      if (permission === "granted") {
        try {
          localStorage.setItem(NOTIFY_PREF_KEY, "1");
        } catch (_) {
          /* preference lost on reload; the permission itself still stands */
        }
      }
      return permission;
    };
    if (Notif.permission !== "default") return Promise.resolve(settle(Notif.permission));
    return new Promise((resolve) => {
      let done = false;
      const finish = (permission) => {
        if (done) return;
        done = true;
        resolve(settle(permission || Notif.permission));
      };
      // Safari's older signature takes a callback and returns nothing; every
      // current browser returns a promise. Accept both, resolve once.
      let result;
      try {
        result = Notif.requestPermission(finish);
      } catch (_) {
        finish(Notif.permission);
        return;
      }
      if (result && typeof result.then === "function") {
        result.then(finish, () => finish(Notif.permission));
      }
    });
  }

  function disableBrowserNotifications() {
    try {
      localStorage.removeItem(NOTIFY_PREF_KEY);
    } catch (_) {
      /* nothing persisted, nothing to clear */
    }
  }

  function faviconIcon() {
    const link = document.querySelector('link[rel="icon"]');
    return (link && link.href) || undefined;
  }

  function notify(chatId, status) {
    if (!notificationsSupported()) return;
    // One notification per (state, timestamp): the same change can reach us
    // twice at the seam between a reconnect's snapshot and the live stream.
    const key = String(status.state) + "|" + String(status.at || "");
    if (lastNotified.get(chatId) === key) return;
    lastNotified.set(chatId, key);
    const copy = notificationCopy(status, rowTitle(chatId), window.AGNES_BRAND_SHORT);
    let n;
    try {
      n = new window.Notification(copy.title, {
        body: copy.body,
        // Same tag per conversation, so a second change replaces the first
        // rather than stacking a column of them.
        tag: "agnes-session-" + chatId,
        icon: faviconIcon(),
      });
    } catch (_) {
      return;
    }
    n.onclick = () => {
      try {
        window.focus();
      } catch (_) {
        /* a browser may refuse the focus; the open below still runs */
      }
      const open =
        window.agnesOpenSession ||
        ((id) => {
          window.location.href = "/chat?session=" + encodeURIComponent(id);
        });
      try {
        open(chatId);
      } catch (_) {
        /* never let a click handler throw into the browser's notification UI */
      }
      n.close();
    };
  }

  // ---- Apply ------------------------------------------------------------

  function apply(chatId, status) {
    if (!chatId || !status) return;
    const prev = statusByChat.get(chatId) || null;
    if (!record(chatId, status)) return;
    const stored = statusByChat.get(chatId);
    const visible = document.visibilityState === "visible";
    const focused = typeof document.hasFocus === "function" ? document.hasFocus() : true;
    if (
      shouldNotify({
        status: stored,
        prev,
        currentChatId,
        visible,
        focused,
        enabled: isBrowserNotifyEnabled(),
      })
    ) {
      notify(chatId, stored);
    }
    // Reading the answer as it lands IS having seen it — no tick on a reply
    // that appeared in front of you. Visibility is the whole test here, not
    // focus: a tab on a second monitor with the keyboard elsewhere still has
    // the answer on screen. Focus gates only the NOTIFICATION above, where
    // "not focused" is exactly the reader an OS notification is for.
    if (chatId === currentChatId && visible) rememberSeen(chatId);
    redecorate(chatId);
    syncTitle();
    document.dispatchEvent(
      new CustomEvent("agnes:session-status", {
        detail: { chatId, status: stored, indicator: deriveIndicator(stored, seen[chatId] || null) },
      }),
    );
  }

  function setCurrent(chatId) {
    currentChatId = chatId || null;
  }

  function getStatus(chatId) {
    return statusByChat.get(chatId) || null;
  }

  // ---- Transport --------------------------------------------------------

  const PING_MS = 30000;
  const BACKOFF_MIN_MS = 1000;
  const BACKOFF_MAX_MS = 30000;
  const MAX_HARD_REJECTS = 3;

  let sock = null;
  let backoff = BACKOFF_MIN_MS;
  let pingTimer = null;
  let retryTimer = null;
  let hardRejects = 0;
  let stopped = false;

  function stop(reason) {
    if (stopped) return;
    stopped = true;
    stopPing();
    if (retryTimer) {
      clearTimeout(retryTimer);
      retryTimer = null;
    }
    // Said once, at debug level, and never thrown: a page with no status
    // stream is the rail exactly as it was before this file, which is a
    // perfectly usable page.
    try {
      console.debug("session status: " + reason);
    } catch (_) {
      /* no console (or a console that refuses) is not a reason to fail */
    }
  }

  function startPing() {
    stopPing();
    pingTimer = setInterval(() => {
      if (!sock || sock.readyState !== 1) return;
      try {
        sock.send(JSON.stringify({ type: "ping" }));
      } catch (_) {
        /* the close handler will reconnect */
      }
    }, PING_MS);
  }

  function stopPing() {
    if (pingTimer === null) return;
    clearInterval(pingTimer);
    pingTimer = null;
  }

  function scheduleReconnect() {
    if (stopped || retryTimer) return;
    const delay = backoff;
    backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
    retryTimer = setTimeout(() => {
      retryTimer = null;
      connect();
    }, delay);
  }

  async function mintTicket() {
    const r = await fetch("/api/chat/status/ticket", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
    });
    if (!r.ok) {
      const err = new Error("status ticket " + r.status);
      err.status = r.status;
      throw err;
    }
    return r.json();
  }

  /** Re-read the sessions list and apply every status it carries.
   *
   *  Run on each `ready`. On the FIRST one it is the snapshot — nothing is
   *  cached yet, so every `prev` is null and nothing notifies. On a later one
   *  it is the gap-healer: whatever changed while the socket was down is a
   *  real change the reader missed, and notifies exactly like a live frame. */
  let firstHydrate = true;

  async function hydrate() {
    let sessions;
    const seen = firstHydrate ? window.agnesSessionsSeen : null;
    firstHydrate = false;
    if (seen && (seen.at === 0 || Date.now() - seen.at < 5000)) {
      try {
        sessions = await seen.promise;
      } catch (_) {
        sessions = undefined;
      }
    }
    if (sessions === undefined) {
      try {
        const r = await fetch("/api/chat/sessions", {
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
        });
        if (!r.ok) return;
        sessions = await r.json();
      } catch (_) {
        return;
      }
    }
    if (!Array.isArray(sessions)) return;
    for (const s of sessions) {
      if (s && s.id && s.status) apply(s.id, s.status);
    }
  }

  async function connect() {
    if (stopped || sock) return;
    let ticket;
    try {
      // Always a FRESH ticket, which is also what answers a 4401 close: the
      // one we had was consumed or had expired, and there is nothing to
      // re-use.
      ticket = await mintTicket();
    } catch (err) {
      const status = err && err.status;
      // Chat is off on this instance, the caller has no grant, or the server
      // predates the endpoint. None of those resolve by retrying.
      if (status === 401 || status === 403 || status === 404 || status === 405 || status === 501) {
        stop("ticket refused (" + status + ")");
        return;
      }
      scheduleReconnect();
      return;
    }
    const wsUrl = ticket && ticket.ws_url;
    if (!wsUrl) {
      stop("ticket carried no ws_url");
      return;
    }
    const proto = window.location.protocol === "https:" ? "wss://" : "ws://";
    let next;
    try {
      next = new WebSocket(proto + window.location.host + wsUrl);
    } catch (_) {
      scheduleReconnect();
      return;
    }
    sock = next;
    next.onmessage = (ev) => {
      let frame;
      try {
        frame = JSON.parse(ev.data);
      } catch (_) {
        return;
      }
      if (!frame || typeof frame !== "object") return;
      if (frame.type === "ready") {
        // A handshake is the only proof the socket works — reset both budgets
        // here rather than on open.
        backoff = BACKOFF_MIN_MS;
        hardRejects = 0;
        startPing();
        hydrate();
        return;
      }
      if (frame.type === "voice_call") {
        window.dispatchEvent(new CustomEvent("agnes:voice-call", { detail: frame }));
        return;
      }
      if (
        frame.type === "background_result_ready" &&
        typeof frame.chat_id === "string" &&
        typeof frame.message_id === "string" &&
        typeof frame.run_id === "string"
      ) {
        window.dispatchEvent(new CustomEvent("agnes:background-result-ready", { detail: frame }));
        return;
      }
      if (frame.type === "session_status" && frame.chat_id) apply(frame.chat_id, frame);
    };
    next.onerror = () => {
      /* onclose always follows — reconnect bookkeeping lives there */
    };
    next.onclose = (ev) => {
      sock = null;
      stopPing();
      if (stopped) return;
      const code = ev && ev.code;
      if (code === 4403 || code === 4503) {
        // Not a transport hiccup: a refusal. Three of them and this page stops
        // asking, rather than hammering a server that has already said no.
        hardRejects += 1;
        if (hardRejects >= MAX_HARD_REJECTS) {
          stop("status stream refused " + hardRejects + "x (" + code + ")");
          return;
        }
      }
      scheduleReconnect();
    };
  }

  // Coming back to the tab is the reader catching up on the conversation they
  // left open — clear its terminal marker the way opening a row does.
  function catchUpOnCurrent() {
    if (document.visibilityState !== "visible") return;
    if (!currentChatId) return;
    const indicator = deriveIndicator(statusByChat.get(currentChatId), seen[currentChatId] || null);
    if (indicator === "done" || indicator === "error") markSeen(currentChatId);
  }
  document.addEventListener("visibilitychange", catchUpOnCurrent);
  // Same catch-up when the WINDOW regains focus: a turn that ended while the
  // tab was visible but the reader was typing elsewhere left its tick (and
  // owed them a notification); clicking back into the page is reading it.
  window.addEventListener("focus", catchUpOnCurrent);

  window.agnesSessionStatus = {
    decorateRow,
    apply,
    markSeen,
    setCurrent,
    getStatus,
    isBrowserNotifyEnabled,
    enableBrowserNotifications,
    disableBrowserNotifications,
    // The pure helpers are part of the public surface: the profile row and the
    // onboarding nudge read them, and the node harness runs them.
    deriveIndicator,
    shouldNotify,
    notificationCopy,
    attentionCount,
  };

  const openedByLink =
    window.parent === window &&
    window.location.pathname.replace(/\/$/, "") === "/agents" &&
    /[?&]open=/.test(window.location.search) &&
    !/[?&](section|schedule|drawer|tpl|template|new)=/.test(window.location.search);
  const waiting = [];
  let released = !openedByLink;
  function releaseAfterPaint() {
    if (released) return;
    released = true;
    for (const run of waiting.splice(0)) run();
  }
  if (!released) {
    window.addEventListener("message", (e) => {
      if (e.origin === window.location.origin && e.data && e.data.type === "agnes:history-painted") releaseAfterPaint();
    });
    setTimeout(releaseAfterPaint, 2500);
    const destination = () => {
      const q = new URLSearchParams(window.location.search);
      return window.location.pathname + "|" + q.get("open") + "|" + [...q.keys()].filter((k) => k !== "open" && k !== "session" && k !== "ask").join(",");
    };
    const original = destination();
    const leftDestination = () => {
      if (destination() !== original) releaseAfterPaint();
    };
    window.addEventListener("popstate", leftDestination);
    for (const method of ["pushState", "replaceState"]) {
      const native = window.history[method];
      window.history[method] = function (...args) {
        const result = native.apply(this, args);
        leftDestination();
        return result;
      };
    }
  }
  window.agnesAfterEmbeddedPaint = (run) => {
    if (released) run();
    else waiting.push(run);
  };

  // `defer` means DOMContentLoaded has not fired yet but the document IS
  // parsed, so the lists exist and there is nothing to wait for.
  window.agnesAfterEmbeddedPaint(connect);
})();
