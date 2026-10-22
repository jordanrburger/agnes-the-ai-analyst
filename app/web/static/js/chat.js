// app/web/static/js/chat.js
import {
  initChatOnboarding,
  noteComposerSubmitted as onboardingNoteComposerSubmitted,
  onUserMessage as onboardingOnUserMessage,
  noteAnswered as onboardingNoteAnswered,
  noteTurnStarted as onboardingNoteTurnStarted,
  noteTurnEnded as onboardingNoteTurnEnded,
} from "./chat_onboarding.js";
import { initChatDashboard, showSuggestionFailure, updateDashboardSuggestions } from "./chat_dashboard.js";
import { applyInlineIcons, iconEl } from "./chat_icons.js";
import { loadFoldCommentPrefill } from "./chat_fold_comment.js";
import {
  QUIESCE_COPY,
  SOCKET_STOP_ACK_MS,
  SOCKET_STOP_SETTLING_FRAMES,
  STOP_COPY,
  TURN_COPY,
  TURN_OUTCOME_COPY,
  assistantIdFromFingerprint,
  createTurnStatusWatcher,
  quiesceRetryDelay,
  reconcileStillValid,
  chooseStopTransport,
  createStopLine,
  noStopTargetCopy,
  shouldSendSocketCancel,
  socketStopCopy,
  stopContextHolds,
  stopEntryFromDecision,
  stopSignalCopy,
  wsCloseAction,
  stopPollDelay,
  stopTargetIds,
  stopTargetsFromStatus,
  turnStateReconcileAction,
} from "./chat_turn_status.js";
import { LIVE_NOTE_SELECTOR, createVoiceRefresh, refreshKeepingNotes } from "./chat_voice_refresh.js";

const _voiceRefresh = createVoiceRefresh({
  currentChatId: () => currentChatId,
  turnInFlight: () => _turnInFlight,
  refresh: (chatId) =>
    refreshKeepingNotes({
      container: document.getElementById("chat-messages"),
      selector: LIVE_NOTE_SELECTOR,
      reconcile: reconcileHistory,
      chatId,
    }),
});
import {
  chatErrorCopy,
  chatErrorDetail,
  chatErrorTone,
  refusalCopy,
  requestErrorCopy,
  requestErrorTone,
  SAY,
} from "./chat_errors.js";
import {
  CITATION_PANEL_KINDS,
  closeCitationPanel,
  openCitationPanel,
  setCitationReturn,
} from "./chat_citation_panel.js";

const $ = (id) => document.getElementById(id);

// ---------- Journey metrics (#2951) ------------------------------------------
// Four web-chat journeys are timed in the reader's own browser and posted to
// `POST /api/telemetry/web-journeys`, so what a person actually waits for can
// be read as p50/p75/p95 next to the server-side telemetry:
//   chat_load         navigation start → composer usable
//   chat_new          "+ New chat" → the empty conversation ready
//   chat_open         a history click → that conversation's history painted
//   chat_first_token  a submit → the first answer text on screen
// A sample is timings only (the endpoint refuses any other key), so nothing
// here may put a message, a title or an id into one.
//
// A journey that is superseded, fails before it finishes, or spends any of its
// window in a hidden tab is CANCELLED, never reported: a wrong number is worse
// than a missing one, because it lands in a percentile nobody can take back
// out. Hidden tabs throttle timers and frames, so their numbers are wrong by
// construction. Every entry point is a no-op unless the server stamped
// `data-web-journey-metrics="1"` (the switch on AND a Postgres backend), read
// at call time like `_streamSealingEnabled`, and none of it may throw into the
// chat — every function below swallows its own failures.
const _JOURNEY_URL = "/api/telemetry/web-journeys";
const _JOURNEY_BATCH = 10; // queued samples that trigger a flush
const _JOURNEY_MAX_PER_POST = 20; // the endpoint's own per-request ceiling
const _JOURNEY_QUEUE_MAX = 100; // a page that cannot post keeps no backlog past this
const _JOURNEY_IDLE_MS = 15000;
const _JOURNEY_MAX_MS = 600000; // the contract's duration ceiling
/** Journeys whose duration stops at a MARK (the first painted answer text)
 *  while their long-task window runs on to the end of the turn: the issue asks
 *  for the main-thread cost DURING streaming, not only the wait before it. */
const _JOURNEY_MARKED = new Set(["chat_first_token"]);
const _journeys = new Map(); // name -> the one pending journey of that name
const _journeyQueue = [];
let _journeyIdleTimer = null;
let _journeyObserver; // undefined = not tried yet, null = unsupported
let _journeyEndpointGone = false; // a 404/501 once → silent for the page's life
const _journeySocketChat = new WeakMap(); // socket -> the conversation it was opened for

function _journeysEnabled() {
  try {
    return !_journeyEndpointGone && document.body?.dataset.webJourneyMetrics === "1";
  } catch (_) {
    return false;
  }
}

/** rAF runs BEFORE the frame paints; a task queued from it runs after. That
 *  is the cheapest honest "it is on screen now" a page can observe. */
function _afterNextPaint(cb) {
  requestAnimationFrame(() => setTimeout(cb, 0));
}

/** Credit long tasks and layout shifts to every journey whose window they
 *  fall in. A long task counts when it ENDS after the journey began: the task
 *  running the click handler itself began before the click's
 *  `performance.now()`, and it is exactly the cost the journey is about.
 *  Shifts right after an input are the reader's own doing (`hadRecentInput`)
 *  and are left out, as CLS leaves them out. */
function _journeyTakeEntries(entries) {
  for (const e of entries) {
    for (const j of _journeys.values()) {
      if (e.entryType === "longtask") {
        if (e.startTime + e.duration > j.start) {
          j.longTasks += 1;
          j.longTaskMs += e.duration;
        }
      } else if (e.entryType === "layout-shift") {
        if (!e.hadRecentInput && e.startTime >= j.start) j.layoutShift += e.value || 0;
      }
    }
  }
}

/** One observer for the page, made on the first journey. `buffered: true`
 *  hands it what was recorded before chat.js evaluated, which is how
 *  `chat_load` counts the long tasks of the page's own bootstrap. A browser
 *  without these entry types still reports durations, with zeros. */
function _journeyEnsureObserver() {
  if (_journeyObserver !== undefined) return;
  _journeyObserver = null;
  try {
    const supported = (typeof PerformanceObserver === "function" && PerformanceObserver.supportedEntryTypes) || [];
    const types = ["longtask", "layout-shift"].filter((t) => supported.includes(t));
    if (!types.length) return;
    const obs = new PerformanceObserver((list) => {
      try { _journeyTakeEntries(list.getEntries()); } catch (_) { /* never into the chat */ }
    });
    for (const type of types) obs.observe({ type, buffered: true });
    _journeyObserver = obs;
  } catch (_) {
    _journeyObserver = null;
  }
}

/** The pending journey `name`, but only when it carries `tag` (if one is
 *  given). A tagged call is about ONE open or ONE socket; a journey bound to
 *  another is none of its business and is left exactly as it is. */
function _journeyFor(name, tag) {
  const j = _journeys.get(name);
  if (!j) return null;
  if (tag !== undefined && j.tag !== tag) return null;
  return j;
}

/** Start `name` now, or at `at` (a `performance.now()` value; 0 is the
 *  navigation start). A second start cancels the first: the reader moved on,
 *  and the first one's end would be measured against the wrong gesture. */
function _journeyStart(name, { at } = {}) {
  try {
    _journeys.delete(name);
    if (!_journeysEnabled() || document.visibilityState === "hidden") return null;
    _journeyEnsureObserver();
    const j = {
      start: typeof at === "number" ? at : performance.now(),
      tag: undefined,
      markRequested: false,
      markAt: null,
      longTasks: 0,
      longTaskMs: 0,
      layoutShift: 0,
    };
    _journeys.set(name, j);
    return j;
  } catch (_) { return null; /* never into the chat */ }
}

/** Bind a pending, still-unbound journey to what will end it: the open that
 *  was claimed for it, the socket a submit went down. Held only in memory. */
function _journeyTag(name, tag) {
  try {
    const j = _journeys.get(name);
    if (j && j.tag === undefined) j.tag = tag;
  } catch (_) { /* never into the chat */ }
}

/** Move a pending journey bound to `from` onto `to` — a reconnect of the
 *  SAME conversation replaces the socket its answer will arrive on. */
function _journeyRetag(name, from, to) {
  try {
    const j = _journeys.get(name);
    if (j && j.tag === from) j.tag = to;
  } catch (_) { /* never into the chat */ }
}

/** Drop `entry` — the object `_journeyStart` returned — only if it is still
 *  the pending `name`: a caller that failed late must not cancel the journey
 *  a later gesture has started since. */
function _journeyDrop(name, entry) {
  try {
    if (entry && _journeys.get(name) === entry) _journeys.delete(name);
  } catch (_) { /* never into the chat */ }
}

/** Cancel `name` (only the one carrying `tag`, if given). `unlessMarked`
 *  keeps a journey whose mark already landed: an error AFTER the first text
 *  painted does not make that wait any less real. */
function _journeyCancel(name, tag, { unlessMarked = false } = {}) {
  try {
    const j = _journeyFor(name, tag);
    if (j && !(unlessMarked && j.markRequested)) _journeys.delete(name);
  } catch (_) { /* never into the chat */ }
}

/** The first answer text is on its way to the screen: stamp the mark once
 *  that frame has painted. Whitespace is not an answer anybody can read. */
function _journeyMark(name, tag, text) {
  try {
    const j = _journeyFor(name, tag);
    if (!j || j.markRequested || !/\S/.test(text || "")) return;
    j.markRequested = true;
    _afterNextPaint(() => {
      if (_journeys.get(name) === j && j.markAt === null) j.markAt = performance.now();
    });
  } catch (_) { /* never into the chat */ }
}

/** End `name` now and queue its sample. A marked journey without its mark (a
 *  stream that ended before any answer text painted) is dropped, as is a
 *  duration outside the contract's range — clamping one would be inventing
 *  it. The counters, which only ever err by being large, are clamped. */
function _journeyEnd(name, tag) {
  try {
    const j = _journeyFor(name, tag);
    if (!j) return;
    // Drain what the observer has queued but not yet delivered BEFORE the
    // journey leaves the map, or the window's last tasks are never credited.
    if (_journeyObserver) _journeyTakeEntries(_journeyObserver.takeRecords());
    _journeys.delete(name);
    if (!_journeysEnabled() || document.visibilityState === "hidden") return;
    const endAt = _JOURNEY_MARKED.has(name) ? j.markAt : performance.now();
    if (endAt === null) return;
    const duration = endAt - j.start;
    if (!(duration >= 0 && duration <= _JOURNEY_MAX_MS)) return;
    const clamp = (v, hi) => Math.min(hi, Math.max(0, Number.isFinite(v) ? v : 0));
    _journeyEnqueue({
      journey: name,
      duration_ms: Math.round(duration * 10) / 10,
      long_tasks: Math.round(clamp(j.longTasks, 10000)),
      long_task_ms: Math.round(clamp(j.longTaskMs, _JOURNEY_MAX_MS) * 10) / 10,
      layout_shift: Math.round(clamp(j.layoutShift, 100) * 10000) / 10000,
    });
  } catch (_) { /* never into the chat */ }
}

/** `_journeyEnd` once the frame now being built has painted — "painted" is
 *  the journey's end, not the DOM write that precedes it. Queued after any
 *  mark requested earlier, so a mark and an end in one frame land in order. */
function _journeyEndAfterPaint(name, tag) {
  try {
    const j = _journeyFor(name, tag);
    if (!j) return;
    _afterNextPaint(() => {
      if (_journeys.get(name) === j) _journeyEnd(name, tag);
    });
  } catch (_) { /* never into the chat */ }
}

/** Every `openSession` claims the open-shaped journeys before its first
 *  await. `chat_open` is started by the history click right before the call
 *  it makes, so an untagged one is that click's and binds to this open;
 *  `chat_new` is tagged "opening" by `newChat` just before it opens the row it
 *  created. ANY other open while either is pending — a second click, a deep
 *  link, a reconnect — supersedes it, and it is cancelled rather than ended by
 *  whichever open happens to finish. */
function _journeyClaimOpen(openGen) {
  try {
    const open = _journeys.get("chat_open");
    if (open) {
      if (open.tag === undefined) open.tag = openGen;
      else _journeys.delete("chat_open");
    }
    const fresh = _journeys.get("chat_new");
    if (fresh) {
      if (fresh.tag === "opening") fresh.tag = openGen;
      else _journeys.delete("chat_new");
    }
  } catch (_) { /* never into the chat */ }
}

function _journeyEnqueue(sample) {
  _journeyQueue.push(sample);
  if (_journeyQueue.length > _JOURNEY_QUEUE_MAX) {
    _journeyQueue.splice(0, _journeyQueue.length - _JOURNEY_QUEUE_MAX);
  }
  if (_journeyQueue.length >= _JOURNEY_BATCH) {
    _journeyFlush();
    return;
  }
  if (_journeyIdleTimer) clearTimeout(_journeyIdleTimer);
  _journeyIdleTimer = setTimeout(_journeyFlush, _JOURNEY_IDLE_MS);
}

/** Post the queue, at most `_JOURNEY_MAX_PER_POST` per request. `keepalive`
 *  lets the pagehide flush outlive the page. Same credentials and headers as
 *  `api()`: the JSON content type is what keeps a cross-site form from
 *  posting here. Fire-and-forget — a lost sample costs nothing — except that
 *  a 404 (an older server) or 501 (the DuckDB app-state backend) says no
 *  later post can land either, so the page stops trying. */
function _journeyFlush() {
  try {
    if (_journeyIdleTimer) {
      clearTimeout(_journeyIdleTimer);
      _journeyIdleTimer = null;
    }
    if (!_journeysEnabled()) {
      _journeyQueue.length = 0;
      return;
    }
    while (_journeyQueue.length) {
      const samples = _journeyQueue.splice(0, _JOURNEY_MAX_PER_POST);
      fetch(_JOURNEY_URL, {
        method: "POST",
        keepalive: true,
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ samples }),
      })
        .then((r) => {
          if (r.status === 404 || r.status === 501) {
            _journeyEndpointGone = true;
            _journeyQueue.length = 0;
            _journeys.clear();
          }
        })
        .catch(() => {});
    }
  } catch (_) { /* never into the chat */ }
}

// Going to the background cancels everything in flight (see the header) and
// ships what is already measured; so does leaving the page, which may never
// come back to flush an idle timer.
document.addEventListener("visibilitychange", () => {
  try {
    if (document.visibilityState !== "hidden") return;
    _journeys.clear();
    _journeyFlush();
  } catch (_) { /* never into the chat */ }
});
window.addEventListener("pagehide", () => {
  try {
    _journeys.clear();
    _journeyFlush();
  } catch (_) { /* never into the chat */ }
});
// `performance.now()` counts from the navigation start, so the load journey
// starts at 0; the bootstrap at the foot of this file ends it.
_journeyStart("chat_load", { at: 0 });

// ---------- SVG chart fences ----------------------------------------------
// A chart reaches the reader as raw inline <svg> in the answer (see the
// containment rule in chat.css). A model that has just written the SVG by
// hand reads it as code, though, and fences it — ```svg — and a fence renders
// as a code block: the reader got the chart's markup where the chart should
// be. Observed on a live instance on both charts of one answer, with the
// prompt's Charts section in force.
//
// So in an ANSWER (renderAnswerMarkdown — plans, tool results and quotes keep
// the plain renderer) a fence whose body is one SVG document renders as that
// document. marked emits it verbatim, exactly as it emits a raw inline <svg>,
// and AgnesMarkdown.render's sanitizer (components/markdown_safe.js) walks it
// afterwards: a fenced chart gets no trust an unfenced one does not have.
// `xml` and `html` count too when the body is nothing but the document —
// matplotlib's file opens with an XML prolog, which is what makes a model call
// it xml. Anything else — a document still streaming in, markup with prose or
// wrappers around it, another language — stays a code block.
// ── svg fence helpers ──
// tests/test_chat_answer_provenance_and_charts.py runs this block under node
// with the vendored marked, so it may reach for `marked` but not the DOM.
const _SVG_FENCE_LANGS = new Set(["svg", "xml", "html"]);
// Every rule below mirrors the HTML parser, because that is what finally reads
// the chart (renderMarkdownSafe parses into a <template>), not an XML parser:
// where the two disagree — a `<?…` runs to its first `>` in HTML, a comment
// also ends at `--!>` — the scan must see the document the browser will see.
// A disagreement could only mis-shape a chart, never unsafe it: whatever this
// accepts still goes through the sanitizer. Scanned by index, never by a
// backtracking regex: this runs on every streaming tick, and the first
// version's `(?:<!--[\s\S]*?-->\s*)*` took 17 ms at 22 comments and roughly
// tripled with each two more.
// A root start tag: `<svg` then whitespace, `/` or `>` — not `<svg-chart`.
const _SVG_ROOT_RE = /^<svg[\s/>]/i;
// An end tag for `svg` as HTML sees one: the name, then whitespace, `/` or
// `>`. Only the XML spelling — optional whitespace, then `>` — ends a chart;
// any other (junk or quoted attributes, `/>`, a bracket still streaming in)
// ends the scan with no document, so every mistake lands on the "shows as
// code" side. Sticky, so each try is anchored where the scan stands, and a
// failed one costs only the whitespace it read: the scan stops right there,
// never re-reads the rest of the fence for the next candidate.
const _SVG_END_TAG_RE = /<\/svg[\s/>]/iy;
const _SVG_CLOSE_RE = /<\/svg\s*>/iy;
const _SVG_COMMENT_END_RE = /--!?>/g;

/** Whether `text` has the ASCII `prefix` at `at`, ignoring case. Compares a
 *  prefix-sized slice, never a lowercased copy of the whole text: lowercasing
 *  can change a string's length ("İ" becomes two code units), and indices
 *  found in such a copy would not point into `text`. */
function _svgHasAt(text, prefix, at) {
  return text.slice(at, at + prefix.length).toLowerCase() === prefix;
}

/** Where the HTML parser ends the comment, CDATA section, processing
 *  instruction or other `<!…>` markup that opens at `lt`: the index just past
 *  it, -1 when it is still open (streaming in, or never closed), or null when
 *  none opens there. None of them can close the root. */
function _svgSkipMarkup(text, lt) {
  if (text.startsWith("<!--", lt)) {
    const body = lt + 4;
    if (text.startsWith(">", body)) return body + 1; // <!-->
    if (text.startsWith("->", body)) return body + 2; // <!--->
    _SVG_COMMENT_END_RE.lastIndex = body;
    const end = _SVG_COMMENT_END_RE.exec(text);
    return end ? end.index + end[0].length : -1;
  }
  // CDATA is case-sensitive; any other `<!…` — and every `<?…` — is a bogus
  // comment to HTML, ended by its first `>`.
  if (text.startsWith("<![CDATA[", lt)) {
    const end = text.indexOf("]]>", lt + 9);
    return end < 0 ? -1 : end + 3;
  }
  if (text.startsWith("<!", lt) || text.startsWith("<?", lt)) {
    const end = text.indexOf(">", lt + 2);
    return end < 0 ? -1 : end + 1;
  }
  return null;
}

/** Index just past the first </svg> in `text` at or after `from` that is not
 *  inside skipped markup, or -1 — also when that first end tag is not spelt
 *  `</svg>` / `</svg >`. One pass over the `<`s. */
function _svgEndTagEnd(text, from) {
  let at = from;
  for (;;) {
    const lt = text.indexOf("<", at);
    if (lt < 0) return -1;
    const skipped = _svgSkipMarkup(text, lt);
    if (skipped === -1) return -1;
    if (skipped !== null) {
      at = skipped;
      continue;
    }
    _SVG_END_TAG_RE.lastIndex = lt;
    if (_SVG_END_TAG_RE.test(text)) {
      _SVG_CLOSE_RE.lastIndex = lt;
      return _SVG_CLOSE_RE.test(text) ? _SVG_CLOSE_RE.lastIndex : -1;
    }
    at = lt + 1;
  }
}

/** The SVG document a fenced code block holds, or null when it holds anything
 *  else. `infostring` is the fence's info string (`svg`, `xml title=…`). */
function svgFenceDocument(infostring, body) {
  const lang = String(infostring || "").trim().split(/\s+/)[0].toLowerCase();
  if (!_SVG_FENCE_LANGS.has(lang)) return null;
  const text = String(body || "").trim();
  // Ahead of the root: whatever markup matplotlib writes there — an XML
  // declaration, a doctype, comments — and nothing else.
  let at = 0;
  for (;;) {
    while (at < text.length && /\s/.test(text[at])) at++;
    const skipped = _svgSkipMarkup(text, at);
    if (skipped === null) break;
    if (skipped === -1) return null;
    at = skipped;
  }
  if (!_SVG_ROOT_RE.test(text.slice(at, at + 5))) return null;
  // ONE document: its root's </svg> is the first in the fence outside
  // skipped markup, and the last thing in it. A second document, prose
  // between two, or a nested <svg> closes one earlier and stays code; one
  // still streaming in has none yet.
  return _svgEndTagEnd(text, at) === text.length ? text.slice(at) : null;
}

let _answerParseOptions = null;
/** `marked.parse` options that render an SVG fence as its picture. Per call,
 *  not `marked.use`: every other renderMarkdownSafe caller keeps showing a
 *  fence as code. Built on first use rather than at module evaluation, so it
 *  never depends on when the vendored marked script ran. */
function answerParseOptions() {
  if (_answerParseOptions) return _answerParseOptions;
  const renderer = new marked.Renderer();
  const renderCode = renderer.code.bind(renderer);
  renderer.code = (body, infostring, escaped) => {
    const svg = svgFenceDocument(infostring, body);
    return svg === null ? renderCode(body, infostring, escaped) : svg + "\n";
  };
  _answerParseOptions = { renderer };
  return _answerParseOptions;
}
// ── end svg fence helpers ──

// --- Safe Markdown rendering (security audit F3) --------------------------
// `marked.parse(x)` assigned to innerHTML is a stored-XSS sink (a co-presence
// peer's message renders here too). The sanitizer lives in ONE place,
// components/markdown_safe.js (`AgnesMarkdown.render`), shared with the
// builder pages; route EVERY marked.parse()->innerHTML through
// renderMarkdownSafe(). Never assign marked.parse() output to innerHTML
// directly, and never grow a second sanitizer here.
function renderMarkdownSafe(text, parseOptions) {
  // The icon pass runs AFTER the sanitizer on purpose (see markdown_safe.js):
  // it builds its <svg><use> nodes itself from allowlisted names, see
  // chat_icons.js.
  return window.AgnesMarkdown.render(text, _markdownDecorator(), parseOptions);
}

function _markdownDecorator() {
  if (!window.ArtifactDock || !_isArtifactConversation()) return applyInlineIcons;
  return (fragment) => {
    window.ArtifactDock.neutraliseRemoteImages(fragment, window.location.origin);
    applyInlineIcons(fragment);
  };
}

let ws = null;
let currentChatId = null;
let _agentConvSeq = 0;
let _agentConvHint = null;
let _agentConvDetail = null;
let _agentLoading = false;
let _heroOwed = false;
let _threadWiped = false;
let _agentSwitchSeq = 0;
let _agentLoadTimer = null;
/** The agent the EMPTY STATE is currently showing, held until the first
 *  message binds it. Two values because the two consumers differ: the slug is
 *  what `newChat` posts, and the id is what the panel ticks and
 *  `_agentById` resolves for the hero. `null` on both means the default agent
 *  — the plain chat — which posts no `agent_slug` at all. */
let _pendingAgentSlug = null;
let _pendingAgentId = null;
/** Whether a pick was MADE, independent of what it resolved to. Both values
 *  above are legitimately null for the plain chat, so neither can answer
 *  "did the reader choose this, or is it just the default?" — and that is the
 *  question both `_selectedAgent` and `ensureWsReady` actually ask. */
let _pendingAgentPicked = false;
let _agentLanding = null;

/** Forget the empty state's uncommitted agent pick.
 *
 *  Called when a DIFFERENT session becomes current (`openSession`, gated on
 *  `_switchingSession` — a reconnect of the session the landing already sits
 *  on keeps the pick) and when the reader asks for a fresh default chat. The pair is an INTENTION held for one
 *  landing: once a conversation exists it is either spent (this is the session
 *  it created) or superseded (the reader went somewhere else).
 *
 *  Nothing let it go before. `_selectedAgent` only HIDES it while a session is
 *  open, so the stale value was invisible right up to the moment the reader
 *  cleared or archived that session — and then the landing came back showing
 *  an agent picked some time ago, and `ensureWsReady` bound the next message
 *  to it (review on #2389). Both halves go: the slug is what gets sent,
 *  the id is what the hero renders, and leaving either shows one agent while
 *  starting another. */
const AGENT_REFUSAL_TEXT = "Agent unavailable or you lack access.";

function _isAgentRefusal(err) {
  return !!err && err.status === 404 && err.code === "agent_not_found";
}

function _setAgentRefusal(on) {
  const host = $("chat-agent-refusal");
  if (!host) return;
  host.textContent = "";
  host.hidden = !on;
  if (!on) return;
  if (window.agnesNotice) host.appendChild(window.agnesNotice(AGENT_REFUSAL_TEXT, "info", { placement: "inline" }));
  else host.textContent = AGENT_REFUSAL_TEXT;
}

function _clearPendingAgent() {
  _agentLanding = null;
  _pendingAgentSlug = null;
  _pendingAgentId = null;
  _pendingAgentPicked = false;
  _pendingMemoryOff = false;
  _memoryAdoptedFor = null;
  if (typeof _syncCallButton === "function") _syncCallButton();
}

const _userMemoryOn = !!(document.body && document.body.dataset && document.body.dataset.userMemory === "1");
let _pendingMemoryOff = false;
let _memoryAdoptedFor = null;

function _memorySessionRow() {
  return currentChatId ? _sessionsCache.find((s) => s.id === currentChatId) || null : null;
}

function _memoryPlainChat(row) {
  if (_pendingAgentPicked) return _pendingAgentId == null;
  if (!row) return true;
  return row.agent_is_default === true && !row.subject && !row.artifact_chat;
}

function _memoryOffDiffers(row) {
  if (!_userMemoryOn || !row || _sessionHasTurns || !_memoryPlainChat(row)) return false;
  return !!row.memory_off !== _pendingMemoryOff;
}

function _syncMemoryControl() {
  const toggle = $("chat-memory-toggle");
  const chip = $("chat-memory-chip");
  const hint = $("chat-memory-hint");
  const label = $("chat-thread-memory");
  const row = _memorySessionRow();
  const inPlay = _userMemoryOn && !_sessionHasTurns && _memoryPlainChat(row);
  if (toggle) {
    toggle.hidden = !inPlay;
    toggle.setAttribute("aria-pressed", _pendingMemoryOff ? "true" : "false");
    toggle.classList.toggle("is-off", _pendingMemoryOff);
    toggle.title = _pendingMemoryOff ? "This chat won't use memory \u2014 click to use it" : "Start this chat without memory";
  }
  if (chip) chip.hidden = !(inPlay && _pendingMemoryOff);
  if (hint) {
    let text = "";
    if (inPlay && _pendingMemoryOff) {
      text = "This chat won't use your saved notes or suggest new ones.";
    } else if (inPlay && _userNoteCount > 0) {
      text = `Using your ${_userNoteCount} saved ${_userNoteCount === 1 ? "note" : "notes"}.`;
    }
    if (hint.textContent !== text) hint.textContent = text;
    hint.hidden = !text;
  }
  if (label) label.hidden = !(_userMemoryOn && _sessionHasTurns && !!row && row.memory_off === true);
  const noted = $("chat-auto-noted");
  if (noted) noted.hidden = !(inPlay && !_pendingMemoryOff);
}

const _memoryToggle = $("chat-memory-toggle");
if (_memoryToggle) {
  _memoryToggle.addEventListener("click", () => {
    _pendingMemoryOff = !_pendingMemoryOff;
    _syncMemoryControl();
  });
}

function _isDefaultAgentSlug(agentSlug) {
  if (!agentSlug) return true;
  const fallback = _agentsCache.find((a) => a.is_default);
  return !!fallback && fallback.slug === agentSlug;
}

function _memoryOffForNewChat(agentSlug, artifactId) {
  if (!_pendingMemoryOff || !_userMemoryOn || artifactId) return false;
  return _isDefaultAgentSlug(agentSlug);
}

function _readyUploadIds(attachments) {
  return attachments.filter((item) => item.status === "ready" && item.uploadId && item.uploadChatId);
}

async function _uploadIdsToCarry(attachments, chatId = null) {
  await Promise.all(attachments.map((item) => item.promise).filter(Boolean));
  const wanted = attachments.filter(
    (item) => item.status === "ready" && item.uploadName && item.uploadChatId && item.uploadChatId !== chatId,
  );
  if (!wanted.length) return [];
  const uploads = (await api("/api/chat/uploads")) || [];
  return wanted.map((item) => {
    const row = uploads.find(
      (upload) => upload.filename === item.uploadName && (upload.visible_chat_ids || []).includes(item.uploadChatId),
    );
    if (!row) throw new Error(`upload ${item.uploadName} not found`);
    return { item, id: row.id };
  });
}

async function _carryUploadsToChat(attachments, chatId) {
  const carried = await _uploadIdsToCarry(attachments, chatId);
  await Promise.all(
    carried.map(async ({ item, id }) => {
      await api(`/api/chat/uploads/${encodeURIComponent(id)}/attach`, {
        method: "POST",
        body: JSON.stringify({ chat_id: chatId }),
      });
      item.uploadChatId = chatId;
    }),
  );
  return true;
}

function _settleMemoryChoice() {
  const row = _memorySessionRow();
  if (row && !_memoryOffDiffers(row)) _pendingMemoryOff = false;
}

function _adoptSessionMemoryChoice() {
  if (!_sessionHasTurns && currentChatId !== _memoryAdoptedFor) {
    const row = _memorySessionRow();
    _pendingMemoryOff = !!row && row.memory_off === true;
    _memoryAdoptedFor = currentChatId;
  }
  _syncMemoryControl();
}
/** Bumped by every `openSession` call. A call whose generation is no longer
 *  the newest one has been superseded — the user clicked another conversation,
 *  or a submit re-opened this one — and must not paint into the transcript or
 *  claim the global socket after its awaits resolve (#1973 review: the
 *  deep-link restore now runs alongside the rest of boot, so a click landing
 *  during it is an ordinary race rather than a rare one). */
let _openGeneration = 0;
let inFlightToolCalls = new Map();
// Cards rendered by renderToolCallStart during the turn in progress. Collapsed
// in one pass once the turn ends (see _collapseFinishedToolCalls) so the
// transcript settles into answer + a scannable trail of "what ran" instead of
// a permanently-expanded dump of every stdout/stderr. Cleared by that same
// pass — a card belongs to exactly one turn's collapse.
let _currentTurnToolCards = [];
// The open tool-call GROUP — the <details> that consecutive cards share (see
// "Tool-call groups" below) — and, before there are two of them, the lone card
// still standing on its own in the stream. Both are cleared by anything that
// ends a run: a text token, an approval/question card, or the turn itself.
let _currentToolGroup = null;
let _looseToolCard = null;
// tool_use_id -> bare tool name of in-flight preview tools (their tool_call
// renders no card). A tool_result now names its tool, but a frame emitted
// before that (replayed on reconnect, or read back from storage) carries the
// call id in `frame.tool`, so a non-directive preview result (error /
// data_apps_disabled) is still recognized through the id remembered here.
const _previewToolCallIds = new Map();
// Per-session monotonic frame sequence tracking (wave-2F task 2). The
// server stamps every outbound WS frame with `seq` (monotonic int per
// chat_id) + `id` (see app.chat.frame_seq.stamp_frame) — this map tracks
// the highest `seq` seen per chat_id, for two things (wave-2F task 3):
//   1. openSession sends it back as `?last_seq=` on (re)connect so the
//      server can replay anything missed, or send `full_refresh` if it
//      can't confidently do that (see handleFrame's "full_refresh" case).
//   2. handleFrame uses it to drop a frame whose seq is <= the highest
//      already applied — a defensive dedup guard against the replay
//      window and the manager's own mid-turn turn_buffer resend
//      (app.chat.manager.ChatManager._seat_sink) ever overlapping.
// Frames without a numeric `seq` (older server, or a frame kind that
// isn't stamped) are simply skipped either way — "a client that ignores
// seq works exactly as today" still holds for those.
let lastSeenSeqByChat = new Map();
// Frame types whose handlers are idempotent (keyed by request_id) and
// which therefore must survive the seq-dedup guard on a reconnect replay.
const REPLAYABLE_FRAME_TYPES = new Set([
  "approval_request",
  "approval_resolved",
  "question_request",
  "question_resolved",
]);
const _HINT_ENDING_FRAME_TYPES = new Set([
  "token",
  "tool_call",
  "tool_result",
  "assistant_message",
  "done",
  "error",
  "cancelled",
  "approval_request",
  "question_request",
  "confirmation_required",
]);
// Approval cards the user has not answered yet, keyed by request_id. Same
// reason the server keeps them outside its turn buffer: a pending approval
// is not part of the transcript, so it must be re-rendered after ANY redraw
// of the transcript — a full_refresh reloads history asynchronously and
// wipes #chat-messages, which could otherwise erase a card that had just
// been replayed onto the socket (review finding on #1145).
const pendingApprovalFrames = new Map();
// Ids the user has already answered. A replayed request must not resurrect
// one: the durable replay stream re-sends the original request frame, and
// after a transcript wipe there is no DOM card left to dedup against.
const answeredApprovalIds = new Set();
// Question cards (AskUserQuestion round-trip) — same lifecycle rules as the
// approval maps above, kept separate because the render/resolve handlers
// differ.
const pendingQuestionFrames = new Map();
const DECISION_ISLAND = '[data-agnes-island="decision-panel"][data-ready]';
const _islandQuestionIds = new Set();
const _islandApprovalIds = new Set();
const answeredQuestionIds = new Set();

// §5.3 Co-presence: the current user's email for per-message sender attribution.
// Sourced from <body data-user-email="..."> set by the server-rendered template.
// Empty string for unauthenticated / anonymous views — co-presence degrades
// gracefully (no attribution rendered) in that case.
const currentUserEmail = document.body.dataset.userEmail || "";

// --- Cross-surface deep link (/chat?session=<id>) ------------------------
// chat.html's <body data-initial-session="<id>"> hook carries an optional
// session id from the ?session= query param. We open it ONCE on boot,
// after the sidebar cache is populated, and only if the user hasn't
// already navigated into a session (``!currentChatId``). Consumed once
// (set to null) so a later loadSidebar() refresh can't re-hijack the view.
// On an unknown / forbidden id, openSession proceeds (it sets currentChatId
// and clears the message pane) but its session-scoped endpoint calls
// (GET /sessions/{id}/messages, POST /sessions/{id}/ticket) fail their RBAC
// guards and surface a status message via setStatus — no page crash, no
// data leak; the view simply lands on an empty "Untitled chat" with an
// error status. (This is not a clean no-op: a bad deep link leaves the UI
// in an empty/error state, which is acceptable and RBAC-safe.)
let _initialSessionId = (document.body.dataset.initialSession || "").trim() || null;

const COMPOSER_DRAFT_PREFIX = `agnes-chat-composer:${currentUserEmail}:`;
let _composerDraftOwner = _initialSessionId;
const _unsentChats = new Set();

const _composerDraftKey = (chatId) => COMPOSER_DRAFT_PREFIX + (chatId || "new");

/** Write `value` as this tab's composer draft; an empty value removes it. */
function _saveComposerDraft(value, chatId = _composerDraftOwner) {
  try {
    if (value && value.trim()) sessionStorage.setItem(_composerDraftKey(chatId), value);
    else sessionStorage.removeItem(_composerDraftKey(chatId));
  } catch (_) {
    /* storage unavailable (private browsing, quota) — the draft lives on screen only */
  }
}

/** This tab's saved composer draft, or "" when there is none. */
function _readComposerDraft(chatId = _composerDraftOwner) {
  try {
    return sessionStorage.getItem(_composerDraftKey(chatId)) || "";
  } catch (_) {
    return "";
  }
}

function _moveComposerDraft(fromChatId, toChatId) {
  const draft = _readComposerDraft(fromChatId);
  _saveComposerDraft("", fromChatId);
  if (draft) _saveComposerDraft(draft, toChatId);
}

let _linkedQuestionPending = "";

function _startsWithQuestion(text, question) {
  return text === question || text.startsWith(`${question}\n\n`);
}

function _withLinkedQuestion(question, draft) {
  if (!draft) return question;
  if (_startsWithQuestion(draft, question)) return draft;
  return `${question}\n\n${draft}`;
}

function _switchComposerDraft(toChatId) {
  const toKey = toChatId && !_unsentChats.has(toChatId) ? toChatId : null;
  if (toKey === _composerDraftOwner) return;
  const ta = $("chat-input");
  const question = _linkedQuestionPending;
  _linkedQuestionPending = "";
  const keepQuestion = !!(ta && question && ta.value.trim() === question.trim());
  if (ta && !keepQuestion) _saveComposerDraft(ta.value, _composerDraftOwner);
  _composerDraftOwner = toKey;
  if (!ta) return;
  ta.value = keepQuestion ? _withLinkedQuestion(question, _readComposerDraft()) : _readComposerDraft();
  autosizeComposer();
}

function _claimComposerDraft(chatId) {
  if (!chatId || !_unsentChats.delete(chatId) || _composerDraftOwner !== null) return;
  const ta = $("chat-input");
  if (!ta || ta.value === _readComposerDraft(null)) _moveComposerDraft(null, chatId);
  _composerDraftOwner = chatId;
}

// Gap C (TEAG-126, minimal): the composer refill a 401 mid-submit wrote is
// about to die with the page `handleExpiredSession` is navigating to — see
// the sessionStorage write in `submitUserMessage`'s catch block. Recovered
// here, once, at the same point `_initialSessionId` (this page's own
// `?session=` deep link, which /login's `next=` round-trips back to) is
// read — before anything else can touch the composer. Silent when there is
// nothing to recover: no deep link, no stashed draft, or a composer the
// page has already put something else into.
let _recoveredDraftAttachments = [];
let _recoveredDraftArtifacts = [];
if (_initialSessionId) {
  let _recoveredDraft = null;
  try {
    const key = `agnes-chat-draft:${_initialSessionId}`;
    _recoveredDraft = sessionStorage.getItem(key);
    if (_recoveredDraft) sessionStorage.removeItem(key);
  } catch (_) {
    /* storage unavailable (private browsing, quota) — nothing to recover */
  }
  if (_recoveredDraft) {
    let _draft = { text: _recoveredDraft, attachments: [], artifacts: [] };
    try {
      const parsed = JSON.parse(_recoveredDraft);
      if (parsed && typeof parsed === "object") {
        _draft = {
          text: String(parsed.text || ""),
          attachments: Array.isArray(parsed.attachments) ? parsed.attachments : [],
          artifacts: Array.isArray(parsed.artifacts) ? parsed.artifacts : [],
        };
      }
    } catch (_) {
      /* a plain-text stash from an older build — the text is all there is */
    }
    const _draftTa = $("chat-input");
    if (_draftTa && !_draftTa.value && _draft.text) {
      _draftTa.value = _draft.text;
      // Deferred until the module has finished evaluating: autosizing reaches
      // `let`s declared further down (the scroll bookkeeping), and touching
      // one this early throws from the temporal dead zone and kills the page.
      queueMicrotask(autosizeComposer);
    }
    // The chips are rebuilt once `ChatAttachments` exists — it is defined
    // further down this module, after this boot-time block has run.
    _recoveredDraftAttachments = _draft.attachments;
    // ...and the artifact chips once the picker strip is bound (same reason).
    _recoveredDraftArtifacts = _draft.artifacts;
  }
}
// TEAG-205: then the ordinary draft — what the composer held when this tab
// last left the page. After the sign-in recovery above, and never instead of
// it: when that refilled the box, a draft it does not already hold is the
// question typed while the refused send was waiting, so it is appended the way
// the stash joins its own parts (its deferred autosize, queued above, then
// mirrors both). Into an empty composer, not under a `/chat?q=…` link:
// following an "Ask Agnes" link is a new question, and the prefill further
// down fills only an empty composer.
{
  const _draftTa = $("chat-input");
  const _savedDraft = _readComposerDraft();
  const _linkedQuestion = new URLSearchParams(window.location.search).get("q");
  _linkedQuestionPending = _linkedQuestion || "";
  if (_draftTa && _savedDraft && _draftTa.value) {
    if (!_draftTa.value.includes(_savedDraft.trim())) _draftTa.value += `\n\n${_savedDraft}`;
  } else if (_draftTa && _savedDraft && !_linkedQuestion) {
    _draftTa.value = _savedDraft;
    queueMicrotask(autosizeComposer); // deferred for the reason given just above
  } else if (_draftTa && _savedDraft && _composerDraftOwner) {
    _draftTa.value = _withLinkedQuestion(_linkedQuestion, _savedDraft);
    _linkedQuestionPending = "";
    queueMicrotask(autosizeComposer);
  }
}

/** The in-flight deep-link restore, or null when none was started. Set by
 *  `_restoreInitialSessionEarly` and read by `_maybeOpenInitialSession` so the
 *  two can never both open the same session (#1973). */
let _initialRestorePromise = null;

/** Start the deep-link restore IMMEDIATELY, before anything the boot awaits.
 *
 *  #1973: the restore used to wait for `loadSidebar()` (a network round-trip)
 *  and then for a `requestAnimationFrame`, and only after that fetched history
 *  and minted a ticket. For all of those seconds the page showed the
 *  pre-conversation hero — "Ask Agnes anything" — with the `?session=` param
 *  already stripped from the URL by `openSession`. That is indistinguishable
 *  from being dropped into a new chat, and it is what the reporter saw. So:
 *  the hero comes down synchronously here and the fetches start now instead
 *  of after the sidebar. No status line for the wait itself — connecting is
 *  not an event the reader has to be told about.
 *
 *  The session id is deliberately NOT consumed: `_hadInitialSession` (the
 *  `?agent=` race guard) is captured later in boot and must still see it. */
function _restoreInitialSessionEarly() {
  if (!_initialSessionId || currentChatId || _initialRestorePromise) return null;
  // A deep link names a conversation that exists — never show the
  // pre-conversation dashboard for it, not even for one frame.
  hideCapabilities();
  _initialRestorePromise = openSession(_initialSessionId, undefined, { restoring: true }).catch((err) => {
    console.error("chat: deep-link restore failed", err);
  });
  return _initialRestorePromise;
}

/** Open the deep-linked session exactly once on boot. No-op if there's no
 *  deep link, if the user already opened a session, or after first use.
 *  Retained as the late-boot fallback for the case where the early restore
 *  above could not start (a session opened from a click in between). */
function _maybeOpenInitialSession() {
  if (_initialRestorePromise) {
    _initialSessionId = null;          // the early restore owns it
    return;
  }
  if (!_initialSessionId || currentChatId) return;
  const id = _initialSessionId;
  _initialSessionId = null;            // consume once — refreshes can't re-fire
  requestAnimationFrame(() => {
    if (currentChatId) return;          // re-check: a click may have raced in
    openSession(id, undefined, { restoring: true });
  });
}

/** Whether the open conversation is about an artifact (`artifact-discuss` /
 *  `artifact-companion`) — the session row projects `artifact_chat` for those
 *  profiles only. */
function _isArtifactConversation() {
  const meta = currentChatId ? _sessionsCache.find(s => s.id === currentChatId) : null;
  return Boolean(meta && meta.artifact_chat);
}

/** Re-read the open conversation's title/agent from the sidebar cache.
 *
 *  The early deep-link restore runs BEFORE `loadSidebar()` resolves, so it has
 *  no cached row to read a title from and `_markConversationStarted` falls back
 *  to "Untitled chat". Called once the cache is populated so the header ends up
 *  saying what the conversation is actually called. */
function _resyncOpenSessionMeta() {
  if (!currentChatId) return;
  const meta = _sessionsCache.find(s => s.id === currentChatId);
  if (!meta) return;
  // The early deep-link restore had no row to read the subject from either
  // — nor the Editor's suggested questions (issue #2983) an empty Discuss
  // conversation offers as chips under it; both come from this same row.
  _syncSubjectLine(meta.subject);
  _syncArtifactStarterChips(meta);
  if (meta.agent_id && !_currentAgentId) _currentAgentId = meta.agent_id;
  // Always: the header's agent badge reads this row, which an early deep-link
  // restore did not have yet — so a plain-chat conversation, or one whose
  // agent id was already known, kept an empty badge until the next open.
  _syncAgentIdentity();
  // …and the composer's invitation, which reads the same row: a scheduled
  // run's conversation opened from a link says "Reply to …", not the
  // new-chat prompt the early restore fell back to (Devin Review on #3066).
  if (_sessionHasTurns) _syncComposerForRun(meta);
  if (meta.title && _sessionHasTurns) setThreadTitle(meta.title);
  if (typeof _syncThreadMoreVisibility === "function") _syncThreadMoreVisibility();
}

// Promise that resolves on the first ``ready`` / ``runner_ready`` frame from
// the server after we open a WebSocket. ``ws.readyState === 1`` (the TCP/HTTP
// handshake) does NOT mean the server-side ``ChatManager.attach`` has finished
// spawning the runner and populated ``live[chat_id]`` — that takes ~5 s for
// sandbox creation. If we send ``user_msg`` during that window the server
// raises ``SessionNotFound`` and closes the WS with 4404, with the turn the
// user just sent silently lost. All ``user_msg`` sends now ``await`` this
// promise first.
let serverReadyPromise = null;
let resolveServerReady = null;
// Which conversation's attach the current promise is waiting on, and whether
// it has already been resolved. The pair is what lets a same-conversation
// re-arm BRIDGE rather than cut.
let _serverReadyChatId = null;
let _serverReadySettled = false;
/** Arm the ready gate for ``chatId``'s attach.
 *
 *  A submit can already be awaiting this promise when the socket drops — the
 *  close handler re-arms, and the reconnect's ``openSession`` re-arms again.
 *  Replacing the promise there strands that waiter: the reconnect's ``ready``
 *  frame resolves only the newest promise, so the submit sits out its whole
 *  30 s timeout even though recovery succeeded. An UNRESOLVED promise for the
 *  same conversation is therefore kept, and the next ``ready`` frame releases
 *  whoever is already on it.
 *
 *  A different conversation always gets a fresh promise: bridging across a
 *  switch would let session B's ``ready`` release a submit aimed at session A,
 *  which would then send into B's socket. */
function resetServerReady(chatId = null) {
  if (serverReadyPromise && !_serverReadySettled && chatId !== null && chatId === _serverReadyChatId) return;
  _serverReadyChatId = chatId;
  _serverReadySettled = false;
  serverReadyPromise = new Promise((r) => { resolveServerReady = r; });
}
resetServerReady();

// --- background reconnect ----------------------------------------
// A dropped socket is OUR problem, not the reader's: while the sandbox is
// alive, losing the stream and getting it back is backend bookkeeping and must
// be invisible. So a close of the live socket re-opens the same conversation
// on its own — ``openSession`` re-mints a per-conversation ticket — silently,
// and only a recovery that ran out of attempts says anything.
//
// Mirrors keboola/ui's kai-chat reconnect (``packages/kai-chat/src/
// useStreamReconnect.ts`` + ``constants.ts``, rendered by
// ``apps/kbc-ui/.../SheetChatContent.tsx``): three attempts, exponential
// ``2^n × 1000 ms``, nothing shown while a retry is pending (that host passes
// ``errorMessage: isReconnecting ? null : …`` — the error is suppressed
// outright, there is no "reconnecting…" copy), the error surfacing only once
// the budget is spent, and the counter resetting on a turn that COMPLETED
// rather than on one that merely started — a network bad enough to burn the
// budget stops retrying behind the user's back.
const WS_RECONNECT_MAX_ATTEMPTS = 3;
// The one line a connection failure earns: what the reader can do, not what
// broke. Sockets, tickets and runners are not their vocabulary.
const WS_RECONNECT_FAILED_COPY =
  "Could not get back to this conversation. Send your message again, or reload the page.";
// Close codes a browser can actually observe on THIS route and that a fresh
// socket would be refused identically for, so they skip the retries.
//
// Only 4404 qualifies. ``ws_stream`` sends 4401 (bad/expired ticket) and 4503
// (coordination unavailable) BEFORE ``ws.accept()`` (``app/api/chat.py``), and
// a pre-accept close is an HTTP handshake rejection — the browser reports an
// abnormal 1006, never the code (``tests/e2e/test_adversarial.py`` asserts on
// exactly that handshake rejection). Listing them would be dead code. It also
// would not be the behavior we want: every attempt below mints its OWN ticket,
// so a stale one cannot be what the next attempt presents, and the ticket
// failures that a retry genuinely cannot cure are caught at the HTTP mint,
// where the status IS legible. 4403 belongs to the co-drive ``join`` route,
// which this handler never opens.
// 4409: an artifact companion the server refused to make live (access,
// switch, chat_enabled, pin, version — app/api/chat.py's ws_stream/ws_join).
// The refusal already arrived as a `companion_access` error frame; retrying
// would only reproduce it.
const WS_CLOSE_REJECTED = new Set([4404, 4409]);
function _agentConversationsOn() {
  return document.body.dataset.agentConversations === "1";
}
function _agentTopicsOn() {
  return document.body.dataset.agentTopics === "1";
}
let _openTopic = null;
let _openTopicClosed = false;
function _isTopicMeta(meta) {
  return !!meta && meta.agent_thread === "topic";
}
const _agentAccessRevoked = new Set();
// The server's own drain (app/chat/manager.py's ChatShuttingDown) closes
// with this dedicated code instead of leaving an unhandled exception to
// uvicorn's generic 1011 — see app/api/chat.py's ws_stream. Retrying INTO a
// drain achieves nothing (a replacement process is what comes back, not
// this one), so this skips the silent reconnect the same way a rejection
// does; unlike a rejection it also puts an undelivered submit back in the
// composer, since the drain can land between a client's `ws.send` and the
// server ever answering it (TEAG-126 / gap B).
const WS_CLOSE_SHUTTING_DOWN = new Set([4512]);
// Mint failures no retry can cure: the conversation is gone, or not this
// caller's. Anything else — 408/429, a 5xx, a refused connection — is the
// transient case retrying exists for.
const WS_MINT_FATAL_STATUS = new Set([401, 403, 404]);

/** A 401 anywhere in the chat path means the BROWSER'S SESSION is gone, not
 *  that chat is broken — and the two need opposite reactions from the reader.
 *  Rendering the raw status left them with "Could not start chat: 401" and
 *  nothing to do; the actual fix was to sign in again, which nobody has a
 *  reason to guess from a number.
 *
 *  Says what happened, then goes to the login they need, carrying the page
 *  they were on in `?next=` so signing in returns them here instead of the
 *  dashboard.
 *
 *  403 is the OTHER half and must NOT be answered the same way. That caller
 *  IS signed in — `require_chat_access` refuses them because their group's
 *  grant on chat was revoked or never made. Sending them to a login they will
 *  pass and bounce straight off again is a loop that hides the real cause, so
 *  403 gets its own sentence, naming who can undo it, and stays on the page.
 *
 *  Returns true when it handled the error, so a caller can skip its generic
 *  branch — and false for every other failure, which is still a real chat
 *  error and must keep its own message. */
function handleExpiredSession(err) {
  const status = err && err.status;
  if (status === 401) _snapshots.clear();
  if (status === 403) {
    // Two 403s reach here. `require_chat_access` refuses a reader with no
    // grant; the read-only view-as middleware refuses every WRITE while an
    // admin is viewing Agnes as someone else (`error: "view_as_read_only"`,
    // carried on `err.code` by `api()`). The second is not a missing grant —
    // said as one, it sent an admin hunting for a group grant that the
    // colleague, whose own conversations were listed in the rail, already
    // had. The sentence is the shared one, so the pill and the inline
    // notice on every other surface cannot describe the mode differently.
    setStatus(
      err.code === "view_as_read_only"
        ? SAY.viewAsReadOnly
        : err.code === "agent_paused"
          ? "This agent is paused."
          : err.code === "agent_owner_deactivated"
            ? "This agent is paused: its owner's account is deactivated."
            : "You do not have access to chat — ask an administrator to grant it.",
      "error",
    );
    return true;
  }
  if (status !== 401) return false;
  setStatus("Your session expired — taking you to sign in\u2026", "error");
  // pathname + search + hash: the fragment never reaches the server, so a
  // client-side bounce is the ONLY place that can carry it through sign-in.
  const next = encodeURIComponent(location.pathname + location.search + location.hash);
  // A beat before navigating: the sentence above is the only explanation the
  // reader gets, and a redirect fired in the same tick renders it unread.
  setTimeout(() => { location.href = `/login?next=${next}`; }, 1200);
  return true;
}
let _wsReconnectAttempts = 0;
let _wsReconnectTimer = null;
// Invalidates a recovery already past its `setTimeout`. Clearing the timer
// cannot cancel a ticket request in flight, and by the time that request
// resolves the reader may have re-opened or submitted — ``currentChatId`` can
// match again — so the stale callback would close the replacement socket and
// spend the freshly reset budget. Same idiom as ``_openGeneration``.
let _wsReconnectGen = 0;

const WS_HEARTBEAT_INTERVAL_MS = 20000;
const WS_HEARTBEAT_STALL_MS = 45000;
const WS_HEARTBEAT_UNCONFIRMED_STALL_MS = 90000;
const WS_HEARTBEAT_IDLE_PONGS = 2;

const _sessionReadOnlyNotices = new Map();

function _sessionReadOnlyNotice(chatId = currentChatId) {
  return _sessionReadOnlyNotices.get(chatId) || "";
}

function _requireResumableSession(chatId = currentChatId) {
  const notice = _sessionReadOnlyNotice(chatId);
  if (!notice) return;
  const error = new Error(notice);
  throw error;
}

function _isSessionReadOnlyKind(kind) {
  return kind === "session_plugins_changed";
}

function _markSessionReadOnly(chatId, message, kind = "session_plugins_changed") {
  if (!chatId) return;
  const notice = chatErrorCopy(message, kind);
  _sessionReadOnlyNotices.set(chatId, notice);
  if (chatId !== currentChatId) return;
  _resetWsReconnect();
  _stopTurnWatcher();
  setTurnInFlight(false);
  _paintPausedComposer(_selectedAgent());
  setStatus(notice, "warn");
  if (_serverReadyChatId === chatId && resolveServerReady) resolveServerReady();
}

function _wsStallDeadline(confirmed, frameSeen) {
  if (confirmed) return WS_HEARTBEAT_STALL_MS;
  return !frameSeen && _turnInFlight ? WS_HEARTBEAT_UNCONFIRMED_STALL_MS : null;
}

function _armWsHeartbeat(sock, onStall) {
  let pingSentAt = null;
  let confirmed = false;
  let frameSeen = false;
  const ping = () => {
    pingSentAt = Date.now();
    try {
      sock.send(JSON.stringify({ type: "ping" }));
    } catch (_) {
      pingSentAt = null;
    }
  };
  sock.addEventListener("open", ping);
  const timer = setInterval(() => {
    if (ws !== sock || sock.readyState > WebSocket.OPEN) {
      clearInterval(timer);
      return;
    }
    if (sock.readyState !== WebSocket.OPEN) return;
    if (pingSentAt === null) {
      ping();
      return;
    }
    const deadline = _wsStallDeadline(confirmed, frameSeen);
    if (deadline === null || Date.now() - pingSentAt < deadline) return;
    clearInterval(timer);
    onStall();
  }, WS_HEARTBEAT_INTERVAL_MS);
  return {
    heard(frame) {
      pingSentAt = null;
      frameSeen = true;
      if (frame && (frame.type === "pong" || (frame.type === "ready" && frame.heartbeat === true))) confirmed = true;
    },
  };
}

/** Drop a pending retry, invalidate one already awaiting, and restore the
 *  budget. This is the manual escape hatch from a spent budget — the user
 *  sending a message is the gesture kai-chat's ``resetReconnect`` button is. */
function _resetWsReconnect() {
  if (_wsReconnectTimer !== null) {
    clearTimeout(_wsReconnectTimer);
    _wsReconnectTimer = null;
  }
  _wsReconnectGen++;
  _wsReconnectAttempts = 0;
}

/** Re-open ``chatId`` after an unexpected drop — silently — or, with the
 *  budget spent, tell the reader what to do about it. */
function _scheduleWsReconnect(chatId) {
  if (_sessionReadOnlyNotice(chatId) || _agentAccessRevoked.has(chatId)) return;
  if (_wsReconnectAttempts >= WS_RECONNECT_MAX_ATTEMPTS) {
    _stopTurnWatcher();
    setStatus(WS_RECONNECT_FAILED_COPY, "error");
    // A turn nobody can reach any more has stopped, whatever the server is
    // still doing with it: no frame can arrive on a socket we have given up
    // re-opening, so no terminal frame is coming to take the signal down.
    // Before #2156 this left a stale Stop button, which was already wrong;
    // deriving the indicator from the same state would have upgraded it to a
    // spinner running forever under an abandoned answer. The copy above is
    // what the reader acts on, and it says to send the message again.
    setTurnInFlight(false);
    // TEAG-126: a submit sent on the socket that just dropped, with the
    // budget now spent trying to get it back — the same silent loss as a
    // successful reconnect's own wipe, just via the OTHER exit from this
    // function. Restore its text so "send the message again" has something
    // to send. (`_restoreUndeliveredSubmits` itself restores only into the
    // conversation on screen — `chatId` unless the reader has already moved
    // on, in which case the entry waits for that chat's next open.)
    _restoreUndeliveredSubmits(chatId);
    return;
  }
  const delay = 2 ** _wsReconnectAttempts * 1000;
  _wsReconnectAttempts++;
  const gen = _wsReconnectGen;
  if (_wsReconnectTimer !== null) clearTimeout(_wsReconnectTimer);
  _wsReconnectTimer = setTimeout(async () => {
    _wsReconnectTimer = null;
    if (gen !== _wsReconnectGen) return;
    // Both checks mean the drop already resolved itself: the reader moved to
    // another conversation (or out of one), or a submit's ``ensureWsReady``
    // beat this timer to the reconnect.
    if (currentChatId !== chatId) return;
    if (ws && ws.readyState === 1) return;
    try {
      // Minted HERE, and handed to ``openSession`` through the override it
      // already takes, so a failed mint is one more silent attempt instead of
      // the reader-facing resume-failure block: that block is the right answer
      // when THEY asked to open the conversation, not for a recovery they
      // never saw start. A server coming back up usually refuses the first
      // ticket and serves the second.
      const t = await api(`/api/chat/sessions/${chatId}/ticket`, { method: "POST", headers: { "X-Turn-Ids": _turnWatcher.trackedIds(chatId).join(",") } });
      if (gen !== _wsReconnectGen) return;
      if (currentChatId !== chatId) return;
      // The watermark is dropped by `openSession` itself now, for every caller
      // rather than only this one — see the comment at the top of it.
      await openSession(chatId, t.ws_url, {
        reconnecting: true,
        // #1973's working state, which the ticket alone knows before the
        // socket exists. Dropped, it left a mid-answer recovery with no
        // spinner and no Stop button until the new socket said `ready`.
        turnInFlight: !!(t && t.turn_in_flight),
        turnStatus: t && t.turn_status ? t.turn_status : null,
      });
    } catch (err) {
      console.error("chat: background reconnect attempt failed", err);
      if (gen !== _wsReconnectGen) return;
      if (err && WS_MINT_FATAL_STATUS.has(err.status)) {
        // Not a dropped connection: this conversation is gone or was never
        // this caller's, and a fourth try changes neither. No replacement
        // socket will open, so nothing this chat still had on the wire will
        // ever be answered here: shown as not sent, like the spent budget
        // below (review on #2701, round 12). A 401 here is as often
        // the server restarting as a sign-in that expired, so it is not
        // sent to /login from a background recovery; the tracker's
        // sessionStorage mirror carries these submits through the sign-in
        // the reader's own next action will trigger if it did expire. The
        // turn this socket was carrying can never finish here either: its
        // spinner, Stop button and long-run nudge come down with it (round
        // 13), as the spent budget below already does.
        _stopTurnWatcher();
        setTurnInFlight(false);
        onboardingNoteTurnEnded();
        _restoreUndeliveredSubmits(chatId);
        setStatus(WS_RECONNECT_FAILED_COPY, "error");
        return;
      }
      // One more attempt if the budget allows; the line above if it does not.
      _scheduleWsReconnect(chatId);
    }
  }, delay);
}

// --- capability empty-state panel ---------------------------------
// Populated from a server-embedded JSON blob
// (``<script type="application/json" id="chat-capabilities-data">``).
// The previous shape fetched ``/api/catalog`` + ``/api/marketplaces``
// from JS, but those URLs were wrong / admin-only, so the panel always
// rendered "Catalog unavailable" / "No plugins" regardless of what the
// caller actually had access to. The server now resolves the RBAC-
// filtered view via ``_chat_capability_snapshot`` in
// ``app/web/router.py``, embeds the result here, and we render
// synchronously — no round-trip, no auth races.

function hideCapabilities() {
  _heroOwed = false;
  const panel = $("chat-capabilities");
  if (panel) panel.hidden = true;
}
function _hideCapabilitiesUnderTranscript() {
  const panel = $("chat-capabilities");
  const first = $("chat-messages")?.firstElementChild;
  if (panel && !panel.hidden && first && !first.classList.contains("cloud-chat-history-loading")) panel.hidden = true;
}
function showCapabilities() {
  if (_openTopicClosed && document.documentElement.dataset.embedded !== "pane") return;
  if (_agentLoading) {
    _heroOwed = true;
    return;
  }
  const panel = $("chat-capabilities");
  if (panel) panel.hidden = false;
}

function _beginAgentLoad() {
  _agentLoading = true;
  document.documentElement.dataset.agentLoading = "1";
  hideCapabilities();
  clearTimeout(_agentLoadTimer);
  _agentLoadTimer = setTimeout(_endAgentLoad, 15000);
}

function _endAgentLoad() {
  clearTimeout(_agentLoadTimer);
  _agentLoadTimer = null;
  if (!_agentLoading) return;
  _agentLoading = false;
  delete document.documentElement.dataset.agentLoading;
  if (_heroOwed) {
    _heroOwed = false;
    showCapabilities();
  }
}

// --- history-loading skeleton (TEAG-158) ---------------------------
// Painted by loadAndRenderHistory while switching onto a different
// conversation's history is in flight — see that function's ``switching``
// doc comment for why this is gated the way it is.

function _paintHistoryLoading() {
  const host = $("chat-messages");
  if (!host) return;
  const wrap = document.createElement("div");
  wrap.className = "cloud-chat-history-loading";
  // Deliberately its own markup rather than reused .msg/.msg-bubble nodes:
  // the rail layout restyles those per-role (avatars dropped, assistant
  // bubbles go transparent/full-width, user bubbles get a forced solid
  // fill — chat.css ~4316), all at higher specificity than a shimmer
  // override could win cleanly. Shaped to match what rail actually draws
  // instead: assistant turns as plain text lines, one user pill on the
  // right — see chat.css's ``.cloud-chat-history-loading`` rules.
  //
  // #chat-messages is `aria-live="polite"` (chat.html), which is what a
  // sighted reader gets for free from the shimmer and what a screen-reader
  // user got NONE of before this: the whole wrap used to be aria-hidden, so
  // the only accessible content during a switch was silence (Devin Review
  // on #2814) — the exact complaint this ticket is about, just for a
  // population who never saw the bug report because they can't see a
  // spinner either way. The bars stay aria-hidden (decorative); the status
  // line is the one thing meant to be announced.
  wrap.innerHTML = [
    '<span class="chl-status">Loading conversation…</span>',
    '<div class="chl-line" aria-hidden="true" style="width:70%"></div>',
    '<div class="chl-line" aria-hidden="true" style="width:46%"></div>',
    '<div class="chl-bubble" aria-hidden="true" style="width:34%"></div>',
    '<div class="chl-line" aria-hidden="true" style="width:60%"></div>',
    '<div class="chl-line" aria-hidden="true" style="width:38%"></div>',
  ].join("");
  host.appendChild(wrap);
}

function _clearHistoryLoading() {
  const host = $("chat-messages");
  if (host) host.innerHTML = "";
}

/** Set the chat-status banner with a visual tone.
 *  ``kind`` is one of "info" | "ok" | "warn" | "error". CSS maps each
 *  to a colored variant so a "Disconnected." line stands out from a
 *  "Connected." one. Clears any prior class when ``text`` is empty. */
function setStatus(text, kind = "info") {
  const el = $("chat-status");
  if (!el) return;
  el.textContent = text;
  el.classList.remove("is-info", "is-ok", "is-warn", "is-error");
  if (text) el.classList.add(`is-${kind}`);
}

const _toolsNoteByChat = new Map();

const TOOLS_NOTE_LABEL = "Passthrough tools, checked at run start";

function _groupToolsBySource(tools, sentenceOf) {
  const groups = new Map();
  for (const [index, t] of tools.entries()) {
    const source = t.source_name || "a connection you cannot see";
    const sentence = sentenceOf(t);
    const key = t.source_id ? `${t.source_id}\u0000${sentence}` : `unidentified\u0000${index}`;
    if (!groups.has(key)) groups.set(key, { source, sentence, names: [] });
    groups.get(key).names.push(t.name || "a tool");
  }
  return [...groups.values()];
}

function _toolsGroupLine(prefix, group) {
  const count = group.names.length;
  const subject = count === 1
    ? `${group.names[0]} (${group.source})`
    : `${count} tools from ${group.source}`;
  return { text: `${prefix}: ${subject} - ${group.sentence}`, names: group.names };
}

function _toolsNoteLines(snapshot) {
  if (!snapshot || !snapshot.tools_check) return [];
  const label = snapshot.tools_label || TOOLS_NOTE_LABEL;
  const unavailableSentence = (t) => t.detail || t.reason || "";
  const limitedSentence = (t) => [t.message, t.remedy].filter(Boolean).join(" ") || t.code || "";
  const unavailableLines = (tools) =>
    _groupToolsBySource(tools, unavailableSentence).map((g) => _toolsGroupLine("Not available", g));
  if (snapshot.tools_check === "not_supported") {
    return [
      { text: "Tool availability not checked for this engine" },
      ...unavailableLines(snapshot.tools_unavailable || []),
    ];
  }
  if (snapshot.tools_check === "failed") {
    return [{ text: `${label}: the check failed, so which of this agent's tools work is unknown.` }];
  }
  const unavailable = snapshot.tools_unavailable || [];
  const limited = snapshot.tools_limited || [];
  const hidden = Number(snapshot.tools_hidden_unavailable) || 0;
  if (!unavailable.length && !limited.length && !hidden) return [];
  const lines = [{ text: `${label}:` }, ...unavailableLines(unavailable)];
  for (const group of _groupToolsBySource(limited, limitedSentence)) {
    lines.push(_toolsGroupLine("Limited", group));
  }
  if (hidden) lines.push({ text: `${hidden} more ${hidden === 1 ? "tool is" : "tools are"} unavailable; the agent's owner can say why.` });
  return lines;
}

const _TOOLS_NOTE_DISMISSED_KEY = "agnes-chat-tools-note-dismissed";
const _TOOLS_NOTE_DISMISSED_MAX = 200;
const _CONNECTIONS_HREF = "/settings/connections";

function _toolsNoteDismissedIds() {
  try {
    const raw = JSON.parse(localStorage.getItem(_TOOLS_NOTE_DISMISSED_KEY) || "[]");
    return Array.isArray(raw) ? raw.filter((id) => typeof id === "string") : [];
  } catch (e) {
    return [];
  }
}

function _isToolsNoteDismissed(chatId) {
  return !!chatId && _toolsNoteDismissedIds().includes(chatId);
}

function _rememberToolsNoteDismissed(chatId) {
  if (!chatId) return;
  const ids = _toolsNoteDismissedIds().filter((id) => id !== chatId);
  ids.push(chatId);
  try {
    localStorage.setItem(_TOOLS_NOTE_DISMISSED_KEY, JSON.stringify(ids.slice(-_TOOLS_NOTE_DISMISSED_MAX)));
  } catch (e) {
    return;
  }
}

function _toolsNoteSummary(snapshot, agentId) {
  if (!snapshot || !snapshot.tools_check) return null;
  if (snapshot.tools_check === "failed") {
    return { text: "Tool availability could not be checked", linkLabel: "", href: "" };
  }
  const unavailable = snapshot.tools_unavailable || [];
  const limited = snapshot.tools_limited || [];
  const hidden = Number(snapshot.tools_hidden_unavailable) || 0;
  if (!unavailable.length && !limited.length && !hidden) return null;
  const notSignedIn = [
    ...unavailable.map((t) => ({ code: t.reason, source_id: t.source_id })),
    ...limited.map((t) => ({ code: t.code, source_id: t.source_id })),
  ];
  const onlyNotSignedIn = !hidden && notSignedIn.every((t) => t.code === "credential_missing");
  if (onlyNotSignedIn) {
    const connections = new Set(notSignedIn.map((t, i) => t.source_id || `unidentified-${i}`)).size;
    return {
      text: `${connections} ${connections === 1 ? "connection" : "connections"} not connected \u2013 some tools are unavailable`,
      linkLabel: "Connect",
      href: _CONNECTIONS_HREF,
    };
  }
  return {
    text: "Some tools are unavailable in this chat",
    linkLabel: "Details",
    href: agentId && agentId !== _defaultAgent()?.id ? `/agents?open=${encodeURIComponent(agentId)}` : _CONNECTIONS_HREF,
  };
}

function _hideToolsNote() {
  const host = $("chat-tools-note");
  if (host) host.hidden = true;
}

function _renderToolsNote(snapshot, chatId = currentChatId, agentId = _currentAgentId) {
  const host = $("chat-tools-note");
  const body = $("chat-tools-note-body");
  if (!host || !body) return;
  const dismiss = $("chat-tools-note-dismiss");
  if (dismiss) {
    dismiss.onclick = () => {
      _rememberToolsNoteDismissed(chatId);
      _hideToolsNote();
    };
  }
  body.textContent = "";
  const summary = _isToolsNoteDismissed(chatId) ? null : _toolsNoteSummary(snapshot, agentId);
  if (!summary) {
    host.hidden = true;
    return;
  }
  const text = document.createElement("span");
  text.textContent = summary.text;
  const details = _toolsNoteLines(snapshot).map((line) => line.text).join("; ");
  if (details) {
    text.dataset.tip = details;
    text.tabIndex = 0;
  }
  body.appendChild(text);
  if (summary.href) {
    body.append(" \u00b7 ");
    const link = document.createElement("a");
    link.href = summary.href;
    link.textContent = summary.linkLabel;
    body.appendChild(link);
  }
  host.hidden = false;
}

/** The one live note action on screen, if any — see `renderSystemNote`.
 *
 *  A note's action is an OFFER about the conversation's current tail ("pick up
 *  from this point"), and the moment a user message lands that tail has moved.
 *  Disabling it in its own click handler is not enough: an offer nobody
 *  clicked stays live in scrollback forever, so replying by hand and then
 *  scrolling back an hour later would fire `continue` into a conversation
 *  that has long since moved on (Devin Review on #2605). */
let _liveNoteAction = null;

/** Withdraw the offer. Called wherever a user message is drawn — whoever sent
 *  it, this client or a co-drive peer — which is the one seam every path to a
 *  new turn passes through. */
const TRANSCRIPT_ISLAND = '[data-agnes-island="transcript-items"][data-ready]';
let _transcriptItemSeq = 0;
let _liveNoteActionId = null;
const _transcriptNoteActions = new Map();

function _transcriptSlot() {
  if (!document.querySelector(TRANSCRIPT_ISLAND)) return null;
  const slot = document.createElement("div");
  slot.className = "tailwindcss-preflight";
  slot.setAttribute("data-agnes-transcript-item", "");
  slot.setAttribute("data-agnes-spa-portal", "");
  return { slot, id: `item-${++_transcriptItemSeq}` };
}

function _followTranscriptSlot(slot) {
  if (typeof globalThis.ResizeObserver === "undefined") return;
  const observer = new ResizeObserver(() => {
    if (!slot.isConnected) {
      observer.disconnect();
      return;
    }
    if (_stickToBottom) scrollToFloor($("chat-messages"));
  });
  observer.observe(slot);
  setTimeout(() => observer.disconnect(), 5000);
}

function _historyNoteNode(text) {
  const item = _transcriptSlot();
  if (item) {
    document.dispatchEvent(new CustomEvent("agnes:transcript-notice", {
      detail: { id: item.id, slot: item.slot, text, tone: "info" },
    }));
    _followTranscriptSlot(item.slot);
    return item.slot;
  }
  const note = window.agnesNotice
    ? window.agnesNotice(text, "info", { placement: "inline", extraClass: "cloud-chat-system-note" })
    : Object.assign(document.createElement("div"), { className: "cloud-chat-system-note is-info", textContent: text });
  note.setAttribute("role", "status");
  return note;
}

function _clearTranscriptItems() {
  _islandRun = null;
  _transcriptNoteActions.clear();
  _liveNoteActionId = null;
  document.dispatchEvent(new CustomEvent("agnes:transcript-clear"));
}

document.addEventListener("agnes:transcript-notice-action", (e) => {
  const id = e.detail && e.detail.id;
  const action = id ? _transcriptNoteActions.get(id) : null;
  if (!action) return;
  _retireNoteAction();
  action.onClick();
});

function _retireNoteAction() {
  if (_liveNoteActionId) {
    _transcriptNoteActions.delete(_liveNoteActionId);
    document.dispatchEvent(new CustomEvent("agnes:transcript-notice-retire", { detail: { id: _liveNoteActionId } }));
    _liveNoteActionId = null;
  }
  if (!_liveNoteAction) return;
  _liveNoteAction.remove();
  _liveNoteAction = null;
}

/** A short, tinted line IN the transcript for events that end or interrupt a
 *  turn. The status bar clears on the next event; the transcript is what the
 *  reader scrolls back through — a turn that stopped early must say so where
 *  the reader is looking.
 *
 *  `action` (optional) is `{ label, onClick }` — the one control that resolves
 *  what the note says, for a note whose sentence would otherwise ask the
 *  reader to type something. At most one is ever live: a newer one withdraws
 *  the one before it, and `_retireNoteAction` withdraws it as soon as any user
 *  message is drawn. The sentence stays — it is the record of what happened —
 *  and only the control goes. */
function renderSystemNote(text, tone, { action, detail } = {}) {
  const kind = tone === "error" ? "error" : tone === "info" ? "info" : "warn";
  const item = _transcriptSlot();
  if (item) {
    if (action) {
      _retireNoteAction();
      _transcriptNoteActions.set(item.id, action);
      _liveNoteActionId = item.id;
    }
    document.dispatchEvent(new CustomEvent("agnes:transcript-notice", {
      detail: { id: item.id, slot: item.slot, text, tone: kind, detail: detail || undefined, actionLabel: action ? action.label : undefined },
    }));
    _endToolGroup();
    $("chat-messages").appendChild(item.slot);
    _followTranscriptSlot(item.slot);
    maybeScrollToBottom();
    return;
  }
  // window.agnesNotice (app.js) builds the shared .notice — one icon+message
  // layout for the transcript, the upload dialogs and every toast. The
  // `cloud-chat-system-note` class rides along so chat.css keeps its column
  // sizing hook (and so the guards that name it stay valid).
  const note = window.agnesNotice
    ? window.agnesNotice(text, kind, { placement: "inline", extraClass: "cloud-chat-system-note" })
    : (() => {
        // app.js absent (a page that loads chat.js alone) — a plain line
        // still says what happened rather than nothing.
        const n = document.createElement("div");
        n.className = `cloud-chat-system-note is-${kind}`;
        n.textContent = text;
        return n;
      })();
  note.setAttribute("role", "status");
  note.dataset.liveNote = "1";
  if (detail) {
    const more = document.createElement("details");
    more.className = "cloud-chat-system-note-detail";
    const summary = document.createElement("summary");
    summary.textContent = "Technical details";
    const code = document.createElement("code");
    code.textContent = detail;
    more.append(summary, code);
    (note.querySelector(".notice__msg") || note).appendChild(more);
  }
  if (action) {
    _retireNoteAction();
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-primary btn-sm notice__action";
    btn.textContent = action.label;
    btn.addEventListener("click", () => {
      // Disabled as well as retired: `onClick` sends, and the send is what
      // draws the user bubble that calls `_retireNoteAction` — but only
      // after an await or two, and a double-click is faster than that.
      btn.disabled = true;
      action.onClick();
    });
    note.appendChild(btn);
    _liveNoteAction = btn;
  }
  _endToolGroup();
  $("chat-messages").appendChild(note);
  maybeScrollToBottom();
}

/** Show an ephemeral toast at the bottom-right. ``kind`` of "ok" /
 *  "warn" / "error" tints the chip. Auto-dismisses after 2.4s; can
 *  be dismissed early with a click. Multiple toasts stack. */
function showToast(text, kind = "ok", { durationMs = 2400 } = {}) {
  const stack = $("chat-toasts");
  if (!stack) return;
  // Same shared .notice as the transcript and the dialogs; `cloud-chat-toast`
  // stays for chat.css's stack positioning and leave animation.
  const toast = window.agnesNotice
    ? window.agnesNotice(text, kind, { placement: "floating", extraClass: "cloud-chat-toast" })
    : (() => {
        const t = document.createElement("div");
        t.className = `cloud-chat-toast is-${kind}`;
        t.textContent = text;
        return t;
      })();
  // No per-toast role="status" — the parent #chat-toasts already
  // carries aria-live="polite" which announces any appended child.
  // Stacking both was belt-and-suspenders that caused some screen
  // readers to double-announce.
  const dismiss = () => {
    toast.classList.add("is-leaving");
    setTimeout(() => toast.remove(), 160);
  };
  toast.onclick = dismiss;
  stack.appendChild(toast);
  setTimeout(dismiss, durationMs);
}

function _ensureThreadMoreMenu(header) {
  if (!header || header.querySelector(".cloud-chat-thread-more") || !window.chatRowMenu) return;
  const filesBtn = $("chat-session-files");
  const copyBtn = $("chat-copy-transcript");
  const btn = window.chatRowMenu.trigger({
    label: "this conversation",
    heading: () => {
      const chip = $("chat-thread-agent");
      const name = chip && !chip.hidden
        ? (chip.querySelector(".cloud-chat-thread-agent-name") || chip).textContent.trim()
        : "";
      return { title: ($("chat-thread-title")?.textContent || "").trim(), subtitle: name ? `with ${name}` : "" };
    },
    actions: () => {
      const badge = $("chat-files-count");
      const count = badge && !badge.hidden ? badge.textContent.trim() : "";
      return [
        filesBtn && {
          id: "files",
          label: "Session files",
          meta: count,
          run: () => {
            filesBtn.click();
            const heading = $("chat-files-title");
            if (heading && filesBtn.getAttribute("aria-expanded") === "true") {
              heading.tabIndex = -1;
              heading.focus();
            }
          },
        },
        copyBtn && { id: "copy", label: "Copy transcript", run: () => copyBtn.click() },
        _currentTopicMeta() && _openTopicIsCurrent() && !_openTopic.closed_at && {
          id: "rename-topic",
          label: "Rename topic",
          run: () => renameOpenTopic(),
        },
        _currentTopicMeta() && _openTopicIsCurrent() && !_openTopic.closed_at && {
          id: "close-topic",
          label: "Mark done",
          run: () => closeOpenTopic(),
        },
        _currentMainConversation() && {
          id: "separate-chat",
          label: "Open as a separate chat",
          run: () => {
            const main = _currentMainConversation();
            if (main) newChat(main.meta.agent_id).catch((err) => console.error("chat: could not open a separate chat", err));
          },
        },
        _currentMainConversation()?.row?.is_personal_agent && {
          id: "agent-settings",
          label: "Agent settings",
          run: () => _openAgentPanel(_currentMainConversation().row.agent_id, "/me/personal-agent"),
        },
        _agentPanelEnabled() && !_currentMainConversation()?.row?.is_personal_agent && $("chat-thread-agent")?.dataset.agentPanel && {
          id: "agent-panel",
          label: "Agent panel",
          run: () => _openAgentPanel($("chat-thread-agent").dataset.agentPanel),
        },
      ];
    },
  });
  btn.classList.add("cloud-chat-thread-more");
  header.appendChild(btn);
}

function _syncThreadMoreVisibility() {
  const btn = document.querySelector("#chat-thread-header .cloud-chat-thread-more");
  if (!btn) return;
  const topic = _currentTopicMeta();
  const hasOwnActions = topic ? !!_openTopic && _openTopicIsCurrent() && !_openTopic.closed_at : !!_currentMainConversation();
  btn.classList.toggle("has-own-actions", hasOwnActions);
}

/** Set the title strip above the messages area. Pass ``null`` to
 *  hide it (empty-state / new-chat shell), pass a string to show it.
 *  Long titles ellipsis via CSS. */
function setThreadTitle(title) {
  const header = $("chat-thread-header");
  const node = $("chat-thread-title");
  if (!header || !node) return;
  if (title) {
    node.textContent = title;
    header.hidden = false;
    if (typeof _syncTitleOpener === "function") _syncTitleOpener();
    _ensureThreadMoreMenu(header);
    if (typeof _syncThreadMoreVisibility === "function") _syncThreadMoreVisibility();
  } else {
    header.hidden = true;
    if (_openTopicClosed) _paintTopicBanner(false);
  }
  // Mirror the active-conversation state onto the shell so the rail
  // layout can reveal the floating +New-chat button only inside a
  // thread (hidden in the empty state) — see chat.css.
  const shell = document.querySelector(".cloud-chat-shell");
  if (shell) shell.classList.toggle("has-thread", !!title);
  // Rail nav: the "New chat" item is "where you are" exactly when the
  // pre-conversation dashboard is showing (no thread) — it's the single chat
  // entry point and the rail landing item (there's no separate Dashboard item).
  // Server-rendered for the initial load (_app_rail.html); kept in sync here
  // across in-page open-session / new-chat transitions. Absent on topnav — no-op.
  const railNewChat = document.getElementById("new-chat");
  if (railNewChat) {
    railNewChat.classList.toggle("on", !title);
    if (title) railNewChat.removeAttribute("aria-current");
    else railNewChat.setAttribute("aria-current", "page");
  }
}

/** Longest artifact title the "Discussing" line shows. The server already
 *  truncates to the same length (`SUBJECT_TITLE_MAX` in
 *  app/chat/profile_context.py); repeated here because the title is
 *  untrusted author text and this is the last place it passes through. */
const SUBJECT_TITLE_MAX = 120;

const ARTIFACT_BOUND_AGENT_LABEL = "About this artifact";

/** The "Discussing: <title> (vN)" line above a conversation that is ABOUT
 *  something — today an `artifact-discuss` session opened from an artifact
 *  reader's "Discuss in Agnes". `subject` is the `{kind, title, version, url}`
 *  object `POST`/`GET /api/chat/sessions` carry (null for every other
 *  session, which hides the line). Without it such a session looked exactly
 *  like the empty chat home and readers thought nothing had happened.
 *
 *  The title is untrusted author text: textContent only, never innerHTML.
 *  The link takes only an http(s) URL, set via `href`. */
function _syncSubjectLine(subject) {
  _syncArtifactDock(subject);
  _syncAgentSelect();
  _syncAgentIdentity();
  const line = $("chat-subject");
  const link = $("chat-subject-link");
  const version = $("chat-subject-version");
  if (!line || !link || !version) return;
  // The fold-request note rides on this line and is pinned per session.
  _syncFoldCommentNote();
  if (typeof _syncActionNote === "function") _syncActionNote();
  if (!subject || subject.kind !== "artifact" || typeof subject.title !== "string") {
    line.hidden = true;
    // No subject, no starter chips (issue #2983): every reset path — a
    // failed create, an inaccessible restore, an archive — comes through
    // here with `null`, and a chip left behind would prefill an artifact
    // question into a conversation that is no longer about it.
    _syncArtifactStarterChips(null);
    return;
  }
  let title = subject.title.trim() || "Untitled artifact";
  if (title.length > SUBJECT_TITLE_MAX) title = title.slice(0, SUBJECT_TITLE_MAX - 1) + "\u2026";
  link.textContent = title;
  const url = typeof subject.url === "string" && /^https?:\/\//.test(subject.url) ? subject.url : "";
  if (url) link.href = url;
  else link.removeAttribute("href");
  const shownVersion = _dockedSubject(subject).version;
  version.textContent = Number.isInteger(shownVersion) ? `\u00b7 v${shownVersion}` : "";
  line.hidden = false;
}

// ---------- Artifacts strip -----------------------------------------------
// "Artifacts in this conversation" (#2983): every artifact the conversation
// touched, once, with what happened to it. The "Discussing" line above names
// only the artifact the chat was STARTED from; a session that read one
// dashboard and commented on a second document showed nothing about the
// second. The list is the SERVER's, derived from the session's own
// successful artifact tool calls (app/chat/artifact_sources.py) — it rides
// the `assistant_message` frame as `artifacts` and the last assistant row of
// GET /sessions/{id}/messages, so a live turn and a reload draw the same
// strip. Never from the model's text.
//
// Every title is author-written: textContent only. Every link is the
// server-built reader URL, http(s) or nothing.

//: How many rows show before the rest fold behind "N artifacts".
const _ARTIFACTS_VISIBLE = 2;

//: Reader-facing copy per role. Keys are the server's vocabulary
//: (`_ROLE_ORDER` in app/chat/artifact_sources.py); tests pin the two.
const _ARTIFACT_ROLE = {
  discussed: "discussed",
  "new version": "new version",
  commented: "commented",
  read: "read",
};

function _artifactRow(item) {
  const row = document.createElement("span");
  row.className = "cloud-chat-artifact";
  const href = _artifactHref(item.url);
  const link = document.createElement(href ? "a" : "span");
  link.className = "cloud-chat-artifact-title";
  if (href) {
    link.href = href;
    link.target = "_blank";
    link.rel = "noopener";
  }
  let title = typeof item.title === "string" ? item.title.trim() : "";
  if (!title) title = "Untitled artifact";
  if (title.length > SUBJECT_TITLE_MAX) title = title.slice(0, SUBJECT_TITLE_MAX - 1) + "\u2026";
  link.textContent = title;
  row.appendChild(link);
  if (Number.isInteger(item.version)) {
    const v = document.createElement("span");
    v.className = "cloud-chat-artifact-version";
    v.textContent = `v${item.version}`;
    row.appendChild(v);
  }
  for (const role of Array.isArray(item.roles) ? item.roles : []) {
    if (!Object.prototype.hasOwnProperty.call(_ARTIFACT_ROLE, role)) continue;
    const commentHref = role === "commented" ? _artifactHref(item.comment_url) : "";
    const badge = document.createElement(commentHref ? "a" : "span");
    badge.className = `cloud-chat-artifact-role is-role-${role.replace(/\s+/g, "-")}`;
    if (commentHref) {
      badge.href = commentHref;
      badge.target = "_blank";
      badge.rel = "noopener";
    }
    let text = _ARTIFACT_ROLE[role];
    if (role === "new version" && Number.isInteger(item.new_version)) text = `new version v${item.new_version}`;
    badge.textContent = text;
    row.appendChild(badge);
  }
  const dockBtn = _showBesideChatButton(item, "cloud-chat-artifact-dock-btn");
  if (dockBtn) row.appendChild(dockBtn);
  return row;
}

let _lastArtifactsStrip = null;

/** Draw (or hide) the strip. `items` is the server's list — `null`/empty
 *  hides it, which is also how a conversation that never touched an
 *  artifact, or a freshly opened one, looks. */
function _syncArtifactsStrip(items) {
  _lastArtifactsStrip = items;
  const strip = $("chat-artifacts");
  const list = $("chat-artifacts-list");
  const more = $("chat-artifacts-more");
  if (!strip || !list || !more) return;
  const rows = Array.isArray(items) ? items.filter((it) => it && typeof it === "object") : [];
  if (!rows.length) {
    strip.hidden = true;
    list.replaceChildren();
    more.hidden = true;
    return;
  }
  const nodes = rows.map(_artifactRow);
  const paint = (expanded) => list.replaceChildren(...(expanded ? nodes : nodes.slice(0, _ARTIFACTS_VISIBLE)));
  if (nodes.length <= _ARTIFACTS_VISIBLE) {
    paint(true);
    more.hidden = true;
  } else {
    // Collapsed past two: the strip is a header line, not a panel. The
    // toggle carries the count so the folded rows are still announced.
    let expanded = false;
    paint(false);
    more.hidden = false;
    more.textContent = `${nodes.length} artifacts`;
    more.setAttribute("aria-expanded", "false");
    more.onclick = () => {
      expanded = !expanded;
      paint(expanded);
      more.setAttribute("aria-expanded", expanded ? "true" : "false");
      more.textContent = expanded ? "Show fewer" : `${nodes.length} artifacts`;
    };
  }
  strip.hidden = false;
}

/** The strip's state as of a history payload: the LAST assistant row that
 *  carries the server's list (only the conversation's last one does). */
function _artifactsFromHistory(history) {
  for (let i = history.length - 1; i >= 0; i--) {
    const m = history[i];
    if (m && m.role === "assistant" && Array.isArray(m.artifacts)) return m.artifacts;
  }
  return [];
}
// ---------- end artifacts strip ------------------------------------------

const _artifactReaderOrigin = document.body ? document.body.dataset.artifactReaderOrigin || "" : "";
const _artifactDock = window.ArtifactDock && window.ArtifactSelectionPanel && $("chat-artifact-dock")
  ? window.ArtifactDock.create({
      frame: $("chat-artifact-dock-frame"),
      status: $("chat-artifact-dock-status"),
      title: $("chat-artifact-dock-title"),
      modeBox: $("chat-artifact-dock-mode"),
      chip: {
        box: $("chat-artifact-selection"),
        label: $("chat-artifact-selection-label"),
        text: $("chat-artifact-selection-text"),
        more: $("chat-artifact-selection-more"),
        full: $("chat-artifact-selection-full"),
        images: $("chat-artifact-selection-images"),
        clear: $("chat-artifact-selection-clear"),
      },
      readerOrigin: _artifactReaderOrigin,
      brand: _brandName(),
    })
  : null;
let _dockChatId = null;
let _dockDismissed = false;

function _boundDiscussMeta() {
  const meta = currentChatId ? _sessionsCache.find(s => s.id === currentChatId) : null;
  if (!meta || !meta.artifact_chat || meta.artifact_chat.bound !== true) return null;
  if (meta.profile_context && meta.profile_context.version !== undefined) return null;
  return meta;
}

function _artifactDockAvailable() {
  return !!(_artifactDock && _artifactReaderOrigin && _boundDiscussMeta());
}

function _setArtifactDockOpen(open) {
  const aside = $("chat-artifact-dock");
  if (!aside) return;
  aside.hidden = !open;
  document.body.classList.toggle("chat-artifact-dock-open", !!open);
  const reopen = $("chat-subject-dock");
  if (reopen) reopen.hidden = open || !_artifactDockAvailable();
}

function _showBesideChat(item) {
  if (!_artifactDockAvailable()) return;
  const target = window.ArtifactDock.targetFrom(item);
  if (!target) {
    showToast("This artifact cannot be shown beside the chat.", "warn");
    return;
  }
  _dockDismissed = false;
  _setArtifactDockOpen(true);
  _artifactDock.show(target);
}

function _syncNewArtifactConversationButton(subject) {
  const btn = $("chat-subject-new");
  if (!btn) return;
  btn.hidden = !(subject && subject.kind === "artifact" && _boundDiscussMeta() && window.ArtifactDock
    && window.ArtifactDock.targetFrom(subject));
}

function _legacyCompanionMeta() {
  const meta = currentChatId ? _sessionsCache.find(s => s.id === currentChatId) : null;
  if (!meta || !meta.artifact_chat || meta.artifact_chat.bound !== true) return null;
  return meta.profile_context && meta.profile_context.version !== undefined ? meta : null;
}

function _syncLegacyCompanionButton() {
  const legacy = !_legacyCompanionMeta();
  const btn = $("chat-subject-legacy");
  if (btn) btn.hidden = legacy;
  const line = $("chat-legacy-companion");
  if (line) line.hidden = legacy;
}

function _errorCode(err) {
  if (!err) return "";
  if (err.code) return String(err.code);
  const d = err.detail;
  return d && typeof d === "object" && typeof d.error === "string" ? d.error : "";
}

function _continueLegacyCompanionInNewChat() {
  const meta = _legacyCompanionMeta();
  const btn = $("chat-subject-legacy");
  if (!meta || (btn && btn.disabled)) return;
  if (btn) btn.disabled = true;
  api(`/api/chat/sessions/${encodeURIComponent(meta.id)}/open-in-full-chat`, { method: "POST" })
    .then((res) => {
      const url = res && typeof res.url === "string" ? res.url : "";
      if (url.indexOf("/chat?session=") !== 0) throw new Error("open_in_full_chat_failed");
      window.location.href = url;
    })
    .catch((err) => {
      if (btn) btn.disabled = false;
      if (handleExpiredSession(err)) return;
      const busy = _errorCode(err) === "companion_busy";
      showToast(
        busy
          ? "An answer is still being written. Try again once it has finished."
          : "This conversation could not be continued in a new chat.",
        "error",
      );
    });
}

async function _startFreshBoundArtifactChat(ref) {
  const inputGenAtStart = _composerInputGen;
  const sessionId = await newChat(null, ref, { ask: true });
  if (sessionId) _prefillArtifactStarter(ref, null, sessionId, inputGenAtStart);
  return sessionId;
}

let _newBoundConversationPending = null;

function _startNewBoundArtifactConversation() {
  if (_newBoundConversationPending) return _newBoundConversationPending;
  const meta = _boundDiscussMeta();
  const target = meta && meta.subject && window.ArtifactDock ? window.ArtifactDock.targetFrom(meta.subject) : null;
  if (!target) return null;
  const btn = $("chat-subject-new");
  if (btn) btn.disabled = true;
  _newBoundConversationPending = Promise.resolve()
    .then(() => _startFreshBoundArtifactChat(target.ref))
    .catch((err) => {
      if (!handleExpiredSession(err)) showToast(_artifactStartMessage(err), "error");
    })
    .finally(() => {
      _newBoundConversationPending = null;
      if (btn) btn.disabled = false;
    });
  return _newBoundConversationPending;
}

let _pendingDockVersion = null;
let _dockedVersion = null;

function _dockedSubject(subject) {
  if (!subject || !_dockedVersion || _dockedVersion.chatId !== currentChatId) return subject;
  return Object.assign({}, subject, { version: _dockedVersion.version });
}

function _takePendingDockVersion() {
  const pending = _pendingDockVersion;
  if (!pending || pending.chatId !== currentChatId) return null;
  _pendingDockVersion = null;
  return pending.version;
}

function _syncArtifactDock(subject) {
  _syncNewArtifactConversationButton(subject);
  _syncLegacyCompanionButton();
  if (!_artifactDock) return;
  const bound = _artifactDockAvailable() && subject && subject.kind === "artifact";
  if (!bound && !subject && _artifactDockAvailable() && _dockChatId === currentChatId) {
    _setArtifactDockOpen(!_dockDismissed);
    return;
  }
  if (!bound) {
    if (_dockChatId !== null || !$("chat-artifact-dock").hidden) {
      _dockChatId = null;
      _dockDismissed = false;
      _artifactDock.hide();
      _setArtifactDockOpen(false);
    }
    return;
  }
  const requested = _takePendingDockVersion();
  if (requested) _dockedVersion = { chatId: currentChatId, version: requested };
  const shown = _dockedSubject(subject);
  if (_dockChatId === currentChatId) {
    if (requested) {
      _showBesideChat(shown);
      return;
    }
    _setArtifactDockOpen(!_dockDismissed);
    return;
  }
  _dockChatId = currentChatId;
  _dockDismissed = false;
  const target = window.ArtifactDock.targetFrom(shown);
  _setArtifactDockOpen(true);
  _artifactDock.show(target);
  _syncArtifactsStrip(_lastArtifactsStrip);
}

function _adoptPublishedVersion(artifacts, previous) {
  const meta = _boundDiscussMeta();
  const subject = meta && meta.subject;
  const target = subject && window.ArtifactDock ? window.ArtifactDock.targetFrom(subject) : null;
  if (!target || !Array.isArray(artifacts)) return;
  const matches = (item) => item && (item.share_id === target.ref || item.artifact_id === target.ref);
  const published = artifacts.find((item) => matches(item)
    && Array.isArray(item.roles) && item.roles.includes("new version"));
  if (!published) return;
  const before = Array.isArray(previous) ? previous.find(matches) : null;
  const hadPublished = !!before && Array.isArray(before.roles) && before.roles.includes("new version");
  if (hadPublished && before.new_version === published.new_version) return;
  const version = Number.isInteger(published.new_version) ? published.new_version : published.head_version;
  if (!Number.isInteger(version) || version <= target.version) return;
  meta.subject = Object.assign({}, subject, { version });
  _syncSubjectLine(meta.subject);
  const pinned = !!_dockedVersion && _dockedVersion.chatId === currentChatId;
  if (!pinned && !_dockDismissed) _showBesideChat(meta.subject);
}

function _showBesideChatButton(item, cls) {
  if (!_artifactDockAvailable() || !window.ArtifactDock.targetFrom(item)) return null;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = cls;
  btn.textContent = "Show beside chat";
  btn.addEventListener("click", () => _showBesideChat(item));
  return btn;
}

function _takeDockSelection() {
  if (!_artifactDock || !_boundDiscussMeta()) return null;
  return _artifactDock.take();
}

function _restoreDockSelection(entry) {
  if (!_artifactDock || !entry) return false;
  return _artifactDock.restore(entry);
}

function _canRestoreDockSelection(entry) {
  return !!(_artifactDock && entry && _artifactDock.canRestore(entry));
}

function _renderArtifactChatClosed(reason) {
  const meta = _boundDiscussMeta();
  const subject = meta && meta.subject;
  const target = subject ? window.ArtifactDock.targetFrom(subject) : null;
  if (_artifactDock) _artifactDock.clear();
  renderSystemNote(window.ArtifactDock.refusalCopy(reason, subject && subject.title), "error", {
    action: {
      label: "Start a new conversation",
      onClick: () => {
        const start = target ? _startFreshBoundArtifactChat(target.ref) : newChat();
        Promise.resolve(start).catch((err) => {
          if (!handleExpiredSession(err)) showToast(_artifactStartMessage(err), "error");
        });
      },
    },
  });
}

async function _adoptOrCreateBoundArtifactChat(ref, { fresh = false, version = null } = {}) {
  let rows = [];
  if (!fresh) {
    try {
      rows = await api(`/api/chat/sessions?profile=artifact-discuss&subject=${encodeURIComponent(ref)}`);
    } catch (err) {
      if (err && err.status === 401) throw err;
      rows = [];
    }
  }
  const row = Array.isArray(rows) ? rows.find(r => r && r.id && r.artifact_chat && r.artifact_chat.bound === true) : null;
  const dockVersion = Number.isInteger(version) && version >= 1 ? version : null;
  try {
    if (row && !row.artifact_chat.refused) {
      if (!_sessionsCache.some(s => s.id === row.id)) _sessionsCache.unshift(row);
      if (dockVersion) _pendingDockVersion = { chatId: row.id, version: dockVersion };
      await openSession(row.id);
      return { sessionId: row.id, created: false };
    }
    let sessionId;
    try {
      sessionId = await newChat(null, ref, { ask: true, dockVersion });
    } catch (err) {
      if (!err || err.status !== 501) throw err;
      return { sessionId: await newChat(null, ref), created: true };
    }
    return { sessionId, created: true };
  } finally {
    _pendingDockVersion = null;
  }
}

{
  const newBtn = $("chat-subject-new");
  if (newBtn) newBtn.addEventListener("click", _startNewBoundArtifactConversation);
  const legacyBtn = $("chat-subject-legacy");
  if (legacyBtn) legacyBtn.addEventListener("click", _continueLegacyCompanionInNewChat);
}

if (_artifactDock) {
  const closeBtn = $("chat-artifact-dock-close");
  if (closeBtn) {
    closeBtn.addEventListener("click", () => {
      _dockDismissed = true;
      _artifactDock.clear();
      _setArtifactDockOpen(false);
    });
  }
  const reopen = $("chat-subject-dock");
  if (reopen) {
    reopen.addEventListener("click", () => {
      const meta = _boundDiscussMeta();
      const current = _artifactDock.target();
      if (current) {
        _dockDismissed = false;
        _setArtifactDockOpen(true);
      } else if (meta && meta.subject) {
        _showBesideChat(_dockedSubject(meta.subject));
      }
    });
  }
}

//: The first question a Discuss conversation is pre-filled with — when the
//: artifact's Editor wrote no suggested questions of their own.
const ARTIFACT_STARTER_PROMPT = "Summarize this artifact and its key numbers.";
//: The composer's input generation (`_composerInputGen`, declared with the
//: composer state below) the generic starter was inserted at, null when it was not
//: (or was already replaced). Chips arriving later replace the starter only
//: while this still equals `_composerInputGen`.
let _starterPrefillGen = null;

/** Whether the open conversation's cached row already says the Editor wrote
 *  suggested questions — in which case the chips are on their way with the
 *  history fetch and the generic starter must not be inserted at all. */
function _sessionCarriesSuggestedQuestions() {
  const meta = _sessionsCache.find(s => s.id === currentChatId);
  const questions = meta && meta.subject && meta.subject.kind === "artifact" ? meta.subject.suggested_questions : null;
  return Array.isArray(questions) && questions.length > 0;
}

/** The Editor's suggested questions (issue #2983) as chips under the
 *  "Discussing" line, from the session's `subject.suggested_questions`,
 *  for a conversation that has not started. "Started" is `_sessionHasTurns`
 *  — what the history fetch proved — never the title: a session can be
 *  renamed while it is still empty (rename_session), and a renamed empty
 *  discussion keeps its chips. Rendered by the shared
 *  js/suggested_questions.js component (textContent only — author text).
 *  A click PREFILLS the composer (`fillComposer`: the reader sees and edits
 *  the question before it costs a turn, and presses Send) — never sends.
 *  The chips stay, so another can be picked, until the conversation has a
 *  turn (`_markConversationStarted`) or the subject is reset
 *  (`_syncSubjectLine(null)` — a failed create, an inaccessible restore, a
 *  session archived or switched), so a click can never put an artifact
 *  question into a context-less chat. Returns how many chips are showing,
 *  0 when none. */
function _syncArtifactStarterChips(meta) {
  const box = $("chat-artifact-questions");
  const chips = window.suggestedQuestionChips;
  if (!box || !chips) return 0;
  const subject = meta && meta.subject;
  const questions = subject && subject.kind === "artifact" ? subject.suggested_questions : null;
  // Only once THIS conversation's history has loaded and shown no turns:
  // the sidebar can resolve before the history fetch, and `_sessionHasTurns`
  // is false until that fetch says otherwise, so an earlier draw would show
  // chips for a conversation that turns out to have messages.
  if (!Array.isArray(questions) || !questions.length || _sessionHasTurns || _historyLoadedFor !== currentChatId) {
    chips.clear(box);
    return 0;
  }
  const n = chips.render(box, questions, (text) => {
    fillComposer(text);
    // Not a dashboard suggestion chip: a seed one of those left behind must
    // not be recorded as accepted when this question is sent.
    _composerSeed = null;
  });
  // The chips replace the generic starter: `newChat` resolves after the
  // sidebar fetch, not after the history fetch that draws these, so on a
  // slow history the deep link may already have put the fixed first question
  // in the composer. Cleared only while it is exactly that text and the
  // reader has not typed since it went in — an edit is theirs to keep.
  const ta = $("chat-input");
  if (n && ta && ta.value === ARTIFACT_STARTER_PROMPT && _starterPrefillGen !== null && _starterPrefillGen === _composerInputGen) {
    _setComposerText(ta, "");
    autosizeComposer();
  }
  _starterPrefillGen = null;
  return n;
}

function _artifactStarterChipsShown() {
  const box = $("chat-artifact-questions");
  return !!box && !box.hidden;
}

function _composerFocusRaisesKeyboard() {
  return !!(window.matchMedia && window.matchMedia("(hover: none) and (pointer: coarse)").matches);
}

/** Pre-fill — never send — the composer of the conversation `sessionId`
 *  opened by `/chat?artifact=`, and focus it. A GET never sends a message on
 *  the reader's behalf; the reader decides. A composer already holding text
 *  (a recovered draft) is left alone.
 *
 *  `sessionId` is the session `newChat` created — captured before its first
 *  await, and what it resolves with. `newChat` goes on to await the agent
 *  list and a sidebar refresh AFTER the session is open, and the reader can
 *  click another conversation meanwhile; reading `currentChatId` here would
 *  then name THAT one, and the starter (and the request below) would land
 *  in a conversation about something else. If the created session is no
 *  longer current, nothing is touched.
 *
 *  With `&comment=<thread id>` (the detail page's "Incorporate into a new
 *  version" on an open comment, #2983) the prefill is that request instead,
 *  built by chat_fold_comment.js from the comment it fetches as the current
 *  user — the URL never carries the text. The starter goes in first so the
 *  page is never blank while the comment loads; the request replaces it
 *  only if the person has not typed meanwhile — counted from the moment the
 *  starter went in (`_composerInputGen`), because the text alone cannot
 *  tell an untouched starter from a draft edited and undone back to the
 *  same words. A comment that cannot be read yields no request, and the
 *  starter simply stays. */
function _prefillArtifactStarter(artifactRef, commentId, sessionId, inputGenAtStart) {
  if (!sessionId || currentChatId !== sessionId) return;
  // `newChat` awaited the agent list and a sidebar refresh with the
  // composer live: a conversation that already has a turn, a send in
  // flight, or a composer touched since `newChat` started (its input
  // generation moved past `inputGenAtStart`, captured before the call) is
  // the person's — nothing is pre-filled over it.
  if (_sessionHasTurns || _turnInFlight) return;
  if (Number.isInteger(inputGenAtStart) && _composerInputGen !== inputGenAtStart) return;
  const ta = $("chat-input");
  if (!ta || ta.value.trim()) return;
  const insertStarter = () => {
    if (_artifactStarterChipsShown() || _sessionCarriesSuggestedQuestions()) return;
    _setComposerText(ta, ARTIFACT_STARTER_PROMPT);
    _starterPrefillGen = _composerInputGen;
    autosizeComposer();
    if (!_composerFocusRaisesKeyboard()) ta.focus();
  };
  if (!commentId) {
    insertStarter();
    return;
  }
  const untouched = _composerInputGen;
  loadFoldCommentPrefill(artifactRef, commentId).then((fold) => {
    if (currentChatId !== sessionId) return;
    if (_sessionHasTurns || _turnInFlight) return;
    if (_composerInputGen !== untouched || ta.value.trim()) return;
    if (!fold) {
      insertStarter();
      return;
    }
    _setComposerText(ta, fold.text);
    autosizeComposer();
    if (!_composerFocusRaisesKeyboard()) ta.focus();
    _setFoldCommentNote(sessionId, fold.label, fold.text);
  });
}

//: Which comment the fold request in the composer is about — `{chatId,
//: label, text}` — for the reader's eyes only. The label is a commenter's
//: text: it is shown as a text-only note in the "Discussing:" line and is
//: never part of the request itself (chat_fold_comment.js explains why).
//: `text` is the request as pre-filled: the note describes THAT text, and
//: lives exactly as long as the composer still holds it.
let _foldCommentNote = null;

function _setFoldCommentNote(chatId, label, text) {
  _foldCommentNote =
    chatId && typeof label === "string" && label && typeof text === "string" && text
      ? { chatId, label, text: text.trim(), inputGen: _composerInputGen }
      : null;
  _syncFoldCommentNote();
}

/** Draw the note — or drop it for good. It is kept only while the
 *  conversation it was pinned to is still current, the person has not typed
 *  in the composer since the request was pre-filled (`inputGen`, the
 *  composer's input-event count when the note was set — an edit undone back
 *  to the same words is still their text now), AND the composer holds the
 *  pre-filled request verbatim (a programmatic replacement fires no input
 *  event). Once the request is sent (the composer is emptied), edited,
 *  replaced, or another conversation is opened, the note is gone and does
 *  not come back. Called from every path that changes the composer's text
 *  or the open session. textContent only. */
function _syncFoldCommentNote() {
  const note = $("chat-subject-comment");
  const pinned = _foldCommentNote;
  if (!pinned) {
    if (note) note.textContent = "";
    return;
  }
  const ta = $("chat-input");
  const typed = _composerInputGen !== pinned.inputGen;
  const holdsRequest = !!ta && ta.value.trim() === pinned.text;
  if (pinned.chatId !== currentChatId || typed || !holdsRequest) {
    _foldCommentNote = null;
    if (note) note.textContent = "";
    return;
  }
  if (!note) return;
  let label = pinned.label.trim();
  if (label.length > SUBJECT_TITLE_MAX) label = label.slice(0, SUBJECT_TITLE_MAX - 1) + "…";
  note.textContent = `· incorporating comment “${label}”`;
}

let _actionNote = null;

function _setActionNote(chatId, preview) {
  const agent = preview.agent && (preview.agent.name || preview.agent.id);
  _actionNote = { chatId, label: preview.action_label || preview.action_id, agent: agent || "" };
  if (typeof _syncActionNote === "function") _syncActionNote();
}

function _dropActionNote() {
  _actionNote = null;
  _syncActionNote();
}

function _syncActionNote() {
  const line = $("chat-action-note");
  if (!line) return;
  const pinned = _actionNote;
  if (!pinned || pinned.chatId !== currentChatId) {
    _actionNote = null;
    line.hidden = true;
    return;
  }
  const agent = pinned.agent ? ` · Agent: ${pinned.agent}` : "";
  $("chat-action-note-text").textContent = `“${pinned.label}”${agent}. Review and edit it, then press Send.`;
  line.hidden = false;
}

function _actionStartMessage(err) {
  const code = String((err && err.code) || "");
  if (code === "concurrency_cap") return SAY.conversationCap;
  const detail = err && err.detail;
  if (detail && typeof detail.message === "string" && detail.message) {
    return detail.hint ? `${detail.message} (${detail.hint})` : detail.message;
  }
  return "Could not open this action in chat. Prepare it again from the report.";
}

function _prefillActionPreview(sessionId, preview, inputGenAtStart) {
  if (!sessionId || currentChatId !== sessionId) return;
  if (_sessionHasTurns || _turnInFlight) return;
  if (Number.isInteger(inputGenAtStart) && _composerInputGen !== inputGenAtStart) return;
  const ta = $("chat-input");
  if (!ta) return;
  if (ta.value.trim()) {
    if (window.appToast) {
      window.appToast({ kind: "warn", msg: "The message box already has text, so the task was not added. Open the action again to retry." });
    }
    return;
  }
  _setComposerText(ta, preview.task);
  if (ta.value !== preview.task) return;
  autosizeComposer();
  if (!_composerFocusRaisesKeyboard()) ta.focus();
  _setActionNote(sessionId, preview);
}

async function _openActionPreviewChat(ref) {
  hideCapabilities();
  const inputGenAtStart = _composerInputGen;
  try {
    const [artifact, action, previewId] = [ref.artifact, ref.action, ref.preview].map(encodeURIComponent);
    const preview = await api(`/api/artifacts/${artifact}/actions/${action}/previews/${previewId}`);
    const sessionId = await newChat(null, null, { actionPreview: ref });
    _prefillActionPreview(sessionId, preview, inputGenAtStart);
  } catch (err) {
    console.error("chat: could not open the report action in a chat", err);
    if (!handleExpiredSession(err) && window.appToast) {
      window.appToast({ kind: requestErrorTone(err.status, err.code || err.message), msg: _actionStartMessage(err) });
    }
    if (!currentChatId) showCapabilities();
    _syncAgentIdentity();
  }
}

// ---------- Mermaid diagrams ----------------------------------------------
// A ```mermaid fence becomes a rendered diagram. Two constraints shape how.
//
// 1. It must NOT go through renderMarkdownSafe. Mermaid's output carries a
//    <style> block that every one of its class-based colours depends on, and
//    `style` is in _DANGEROUS_TAGS (markdown_safe.js) — sanitizing mermaid's
//    SVG would strip its appearance and leave a grey skeleton. So the fence survives sanitization
//    as an ordinary code block (inert text), and only afterwards do we hand
//    the SOURCE to mermaid and insert what it returns. The untrusted thing is
//    the diagram source; `securityLevel: 'strict'` is mermaid's own answer to
//    it — HTML labels off, click handlers refused, label text escaped — and
//    that, not our sanitizer, is what stands between a hostile diagram and
//    the page.
// 2. It is 3.5 MB. Loaded once, on demand, the first time a diagram actually
//    appears in a thread — a user who never sees one never pays for it, which
//    is the only reason a dependency this size is tolerable here. Sized like
//    that, it must hit the immutable /static cache and never a bare no-cache
//    revalidation — window._agMermaidUrl (stamped in _app_scripts.html)
//    carries the ?v= cache-buster for exactly that.
const _MERMAID_URL = window._agMermaidUrl || "/static/vendor/mermaid.min.js";
// ── pure helpers ─────────────────────────────────────────────────────────
// Self-contained on purpose: tests/test_chat_mermaid_ui.py slices this block
// out of the file and runs it under node, so it must not reach for the DOM.

// The root <svg> open tag, anchored to the start of the string.
const _ROOT_SVG_TAG = /^(\s*<svg\b)([^>]*)(>)/i;
const _SVG_STYLE_ATTR = /\s+style="([^"]*)"/i;

/** Make a diagram fluid: drop the root <svg>'s fixed width/height and give it
 *  `width="100%"` plus a `max-width` taken from the viewBox, so it shrinks to
 *  fit a narrow chat column and never stretches past its natural size on a
 *  wide one. Mermaid sizes its output for the 900px sandbox it lays out in,
 *  which in a ~700px bubble meant a diagram was clipped and scrolled sideways
 *  rather than simply being smaller.
 *
 *  Only the ROOT tag is rewritten — the regex is anchored to the start of the
 *  string. Mermaid embeds inner <svg> icons whose fixed width/height IS their
 *  layout; an unanchored match strips the first of THOSE whenever the root tag
 *  carries no height of its own, detaching the icon instead of sizing the
 *  diagram.
 *
 *  An existing `style` is preserved apart from its own max-width: mermaid puts
 *  theme custom properties there that its inner <style> block derives colours
 *  from, so dropping the attribute wholesale resolves those to black.
 *
 *  A root tag with NO viewBox is left exactly as it is. The viewBox is the only
 *  thing that says what the diagram's proportions are; without it, width and
 *  height ARE the sizing (`hasDrawnContent` documents the same case), and
 *  stripping them while having no max-width to put back leaves an <svg> with no
 *  intrinsic height — which collapses to the CSS default rather than scaling.
 *  The `.msg-mermaid-stage` overflow rule is the fallback for that case. */
function makeResponsiveSvg(svg) {
  if (typeof svg !== "string" || !svg) return svg;
  const viewBox = svg.match(/viewBox="[^"]*\s([\d.]+)\s+[\d.]+"/);
  const vbWidth = viewBox ? Math.round(Number(viewBox[1])) : 0;
  if (!vbWidth) return svg;
  return svg.replace(_ROOT_SVG_TAG, (_m, open, attrs, close) => {
    const existing = (attrs.match(_SVG_STYLE_ATTR) || [])[1] || "";
    const decls = existing
      .replace(/max-width:\s*[^;"]*;?\s*/gi, "")
      .replace(/\s+/g, " ")
      .trim()
      .replace(/;$/, "");
    let next = attrs
      .replace(/\s+width="[^"]*"/i, "")
      .replace(/\s+height="[^"]*"/i, "")
      .replace(_SVG_STYLE_ATTR, "");
    next += ' width="100%"';
    const style = [decls, `max-width: ${vbWidth}px`].filter(Boolean).join("; ");
    if (style) next += ` style="${style}"`;
    return `${open}${next}${close}`;
  });
}

/** Whether a mermaid parse failure means "ran out of input" rather than "this
 *  is wrong". Mermaid's jison parsers report end-of-input as token `1`, so a
 *  fence that is still arriving — a turn sealed by a tool card while the
 *  diagram is half-written — fails that way, where genuinely broken syntax
 *  fails on a real token.
 *
 *  The two deserve different treatment: a truncated diagram is not yet wrong,
 *  and finalize re-renders the completed text a moment later. Telling the
 *  reader it "could not be drawn" in between is a lie that corrects itself,
 *  which is worse than saying nothing. Only a lower bound — some truncations
 *  do land on a real token and read as invalid, which is the pre-existing
 *  behaviour, not a regression. */
function isTruncatedDiagram(err) {
  const token = err && err.hash && err.hash.token;
  return token === 1;
}

/** Whether mermaid actually drew something. A degenerate `viewBox="0 0 0 0"`
 *  is a silent layout failure that would otherwise be cached and shown as an
 *  empty box; a MISSING viewBox counts as drawn, since some diagram types are
 *  sized by width/height attributes instead. Root tag only, for the same
 *  reason makeResponsiveSvg is anchored. */
const _ROOT_VIEWBOX = /^\s*<svg\b[^>]*\sviewBox\s*=\s*(["'])\s*[\d.eE+-]+\s+[\d.eE+-]+\s+([\d.eE+-]+)\s+([\d.eE+-]+)\s*\1/i;
function hasDrawnContent(svg) {
  const m = String(svg || "").match(_ROOT_VIEWBOX);
  if (!m) return true;
  return Number(m[2]) > 0 && Number(m[3]) > 0;
}

// ── theme ────────────────────────────────────────────────────────────────

/** The attribute _theme_resolve.html actually writes. An earlier read of
 *  `dataset.colorScheme` matched nothing on any instance, so every diagram
 *  drew in mermaid's light palette even on a dark page — dark text on a dark
 *  ground. Doubles as the render-cache key: the palette is baked into the
 *  markup, so the same source under a different theme is a different SVG. */
function _mermaidThemeKey() {
  return document.documentElement.dataset.theme || "blue";
}

function _dsToken(name, fallback) {
  try {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  } catch (e) {
    return fallback;
  }
}

/** Mermaid's own light/dark themes are two fixed palettes that match none of
 *  Agnes's four (paper, blue, navy, dark). Building on `base` and mapping
 *  every colour to a `--ds-*` token instead makes a diagram read as part of
 *  the page in all of them — and a future brand re-skin carries the diagrams
 *  with it for free, since the tokens are what changes. */
function _mermaidConfig() {
  const surface = _dsToken("--ds-surface", "#ffffff");
  const sunken = _dsToken("--ds-surface-dim", "#f0f2f6");
  const line = _dsToken("--ds-border", "#e4e7ee");
  const stroke = _dsToken("--ds-primary", "#2ea877");
  const text = _dsToken("--ds-text-primary", "#0e1525");
  const muted = _dsToken("--ds-text-secondary", "#4a5168");
  const warnBg = _dsToken("--ds-warn-bg", "#fff8e6");
  const warnLine = _dsToken("--ds-warn-line", "#f5c84b");
  // Paired with warnBg by the design system. A highlight box must take its
  // ink from that pair, never from --ds-text-primary: on a dark instance
  // that token is near-white, and near-white on a yellow tint measured
  // 1.47:1 — the ER relationship labels were unreadable.
  const warnInk = _dsToken("--ds-warn-ink", "#6e4d00");
  return {
    startOnLoad: false,
    securityLevel: "strict",
    theme: "base",
    fontFamily: _dsToken("--ds-font", "inherit"),
    themeVariables: {
      darkMode: _mermaidThemeKey() === "dark",
      background: surface,
      primaryColor: sunken,
      primaryTextColor: text,
      primaryBorderColor: stroke,
      secondaryColor: surface,
      secondaryTextColor: text,
      secondaryBorderColor: line,
      // An ER relationship label is a LABEL, not a warning: it takes the page
      // surface, like every other label background here.
      tertiaryColor: surface,
      tertiaryTextColor: text,
      tertiaryBorderColor: line,
      lineColor: muted,
      textColor: text,
      mainBkg: sunken,
      nodeBorder: stroke,
      nodeTextColor: text,
      clusterBkg: surface,
      clusterBorder: line,
      titleColor: text,
      edgeLabelBackground: surface,
      actorBkg: sunken,
      actorBorder: stroke,
      actorTextColor: text,
      actorLineColor: line,
      signalColor: text,
      signalTextColor: text,
      labelBoxBkgColor: sunken,
      labelBoxBorderColor: stroke,
      labelTextColor: text,
      loopTextColor: text,
      noteBkgColor: warnBg,
      noteBorderColor: warnLine,
      noteTextColor: warnInk,
      sectionBkgColor: sunken,
      sectionBkgColor2: surface,
      altSectionBkgColor: surface,
      taskBkgColor: sunken,
      taskBorderColor: stroke,
      taskTextColor: text,
      taskTextDarkColor: text,
      taskTextLightColor: text,
      activeTaskBkgColor: surface,
      activeTaskBorderColor: stroke,
      fontSize: "14px",
    },
  };
}

// ── loading + rendering ──────────────────────────────────────────────────

let _mermaidReady = null;

function loadMermaid() {
  if (_mermaidReady) return _mermaidReady;
  _mermaidReady = new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = _MERMAID_URL;
    s.onload = () => (window.mermaid ? resolve(window.mermaid) : reject(new Error("mermaid absent after load")));
    s.onerror = () => reject(new Error("mermaid failed to load"));
    document.head.appendChild(s);
  });
  return _mermaidReady;
}

let _mermaidSeq = 0;

// `mermaid.initialize()` sets a GLOBAL config, and the render paths here do not
// want the same one — a live diagram takes the page palette, an export takes
// that palette plus `htmlLabels: false`. Since `render` is awaited, an
// `initialize` from one path can land between another's `initialize` and its
// render, and the second draws with the first's settings: an export with
// `<foreignObject>` labels back in it, or a live diagram drawn with the
// export's. Both paths also run several times per turn (seal, finalize,
// history reload, theme switch), so the overlap is ordinary, not exotic.
//
// So every initialize+render pair runs as one critical section, and each sets
// the config it is about to use immediately before using it. Nothing depends
// on "the config mermaid currently has", which is what makes the export need
// no restore step.
let _mermaidLock = Promise.resolve();

/** Render one diagram under its own config, serialized against every other
 *  render.
 *
 *  Returns the theme it was ACTUALLY drawn in, read inside the lock. The caller
 *  keys its cache on that rather than on a value sampled before the await:
 *  a theme switch while a render is in flight would otherwise file a
 *  new-palette SVG under the old theme's key, and serve it back the next time
 *  the user returned to that theme. */
function _renderMermaid(source, tweak) {
  const run = _mermaidLock.then(() =>
    loadMermaid().then(async (mermaid) => {
      const themeKey = _mermaidThemeKey();
      const cfg = _mermaidConfig();
      if (tweak) tweak(cfg);
      mermaid.initialize(cfg);
      const out = await mermaid.render(`ag-mmd-${++_mermaidSeq}`, source);
      return { svg: makeResponsiveSvg(out.svg), themeKey };
    }),
  );
  // The chain must survive a rejection, or one bad diagram stops every render
  // queued behind it. Callers see the real error through `run`.
  _mermaidLock = run.then(
    () => {},
    () => {},
  );
  return run;
}

// Rendered SVG, keyed by theme + source. Survives the re-render passes a turn
// makes over the same bubble (seal, finalize, history reload) and the redraw a
// theme switch triggers, so a diagram is laid out once per appearance rather
// than once per pass — mermaid's layout is the expensive part, and on a long
// thread it was being paid repeatedly for diagrams that had not changed.
const _mermaidCache = new Map();
const _MERMAID_CACHE_MAX = 60;

function _mermaidCacheGet(key) {
  return _mermaidCache.get(key);
}

function _mermaidCacheSet(key, svg) {
  // Bounded, oldest-first: a long-lived tab must not accumulate every diagram
  // it has ever shown. Map preserves insertion order, so the first key is the
  // least recently added.
  if (_mermaidCache.size >= _MERMAID_CACHE_MAX) {
    const oldest = _mermaidCache.keys().next().value;
    if (oldest !== undefined) _mermaidCache.delete(oldest);
  }
  _mermaidCache.set(key, svg);
}

/** Build the rendered-diagram figure: the SVG, plus the small toolbar that
 *  makes a diagram usable rather than merely present. A flowchart wide enough
 *  to be worth drawing does not fit a chat column, and before this the only
 *  recourse was a sideways scrollbar. */
function _buildMermaidFigure(svg, source) {
  const fig = document.createElement("div");
  fig.className = "msg-mermaid";
  // The source rides along on the node so a theme switch can redraw it
  // without re-parsing the message markdown, and so "copy" hands back the
  // fence the agent wrote rather than a wall of generated SVG.
  fig.dataset.mermaidSrc = source;

  const stage = document.createElement("div");
  stage.className = "msg-mermaid-stage";
  // Deliberately not renderMarkdownSafe — see the note at the top of this
  // section. mermaid's securityLevel:'strict' is what sanitizes the source.
  stage.innerHTML = svg;
  fig.appendChild(stage);

  const bar = document.createElement("div");
  bar.className = "msg-mermaid-bar";

  const mkBtn = (label, title, onClick) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "msg-mermaid-btn";
    b.textContent = label;
    b.title = title;
    b.setAttribute("aria-label", title);
    b.addEventListener("click", onClick);
    return b;
  };

  bar.appendChild(
    mkBtn("Expand", "Open the diagram full-screen", () => openMermaidLightbox(fig)),
  );
  bar.appendChild(
    mkBtn("Copy", "Copy the diagram source", (ev) => {
      const btn = ev.currentTarget;
      const fence = "```mermaid\n" + source + "\n```";
      const done = () => {
        btn.textContent = "Copied";
        setTimeout(() => (btn.textContent = "Copy"), 1200);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(fence).then(done, () => {});
      }
    }),
  );
  bar.appendChild(
    mkBtn("SVG", "Download the diagram as an SVG file", () => downloadMermaidSvg(fig)),
  );
  fig.appendChild(bar);
  return fig;
}

function _saveSvgFile(markup) {
  const blob = new Blob(['<?xml version="1.0" encoding="UTF-8"?>\n' + markup], {
    type: "image/svg+xml;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "diagram.svg";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Hand the diagram over as a file. An SVG, not a PNG: it is what mermaid
 *  already produced, and it stays sharp in a deck at any size.
 *
 *  The file is NOT the SVG on screen. Mermaid draws every label as HTML inside
 *  a `<foreignObject>` — 101 of them in a mid-sized ER diagram — and
 *  `<foreignObject>` is an OPTIONAL part of the SVG spec: engines built on a
 *  browser render it, and the standalone consumers a saved diagram tends to
 *  end up in (design tools, server-side rasterizers like librsvg/resvg)
 *  commonly do not, which draws the boxes and drops every label. Rather than
 *  bet the file on that, the source is re-rendered with `htmlLabels: false`,
 *  which lays the same diagram out with real `<text>`/`<tspan>` — core SVG
 *  that every consumer implements — and THAT is what gets saved. Colours are
 *  already literals by this point (mermaid resolves the tokens at render
 *  time), so the file needs nothing from the page.
 *
 *  If the re-render fails for any reason, the on-screen markup is saved rather
 *  than nothing: a file with blank labels still beats a button that silently
 *  does nothing. */
function downloadMermaidSvg(fig) {
  const onScreen = fig.querySelector("svg");
  if (!onScreen) return;
  const source = fig.dataset.mermaidSrc || "";
  const fallback = () => _saveSvgFile(onScreen.outerHTML);
  if (!source.trim()) return fallback();
  // No restore step: `_renderMermaid` serializes this against the live render
  // paths and each of them sets its own config immediately before rendering,
  // so the export's `htmlLabels: false` cannot outlive its own render.
  _renderMermaid(source, (cfg) => {
    cfg.htmlLabels = false;
    cfg.flowchart = Object.assign({}, cfg.flowchart, { htmlLabels: false });
  })
    .then((out) => _saveSvgFile(out.svg))
    .catch(fallback);
}

/** Full-screen the diagram with pan and zoom. The reason this exists at all:
 *  a diagram earns its place by showing structure, and structure is exactly
 *  what a 700px column takes away from anything with more than a handful of
 *  nodes. */
function openMermaidLightbox(fig) {
  const svg = fig.querySelector("svg");
  if (!svg) return;
  const back = document.createElement("div");
  back.className = "msg-mermaid-lightbox";
  back.setAttribute("role", "dialog");
  back.setAttribute("aria-modal", "true");
  back.setAttribute("aria-label", "Diagram");

  // The panel is the diagram's own ground and does NOT move: pan and zoom
  // transform the canvas inside it, so the surface stays put and clips
  // instead of sliding off with the diagram.
  const panel = document.createElement("div");
  panel.className = "msg-mermaid-panel";
  const canvas = document.createElement("div");
  canvas.className = "msg-mermaid-canvas";
  // Cloned, not moved: closing the lightbox must leave the message intact.
  const copy = svg.cloneNode(true);
  copy.removeAttribute("style");
  copy.setAttribute("width", "100%");
  copy.setAttribute("height", "100%");
  canvas.appendChild(copy);
  panel.appendChild(canvas);
  back.appendChild(panel);

  const close = document.createElement("button");
  close.type = "button";
  close.className = "msg-mermaid-close";
  close.textContent = "Close";
  close.setAttribute("aria-label", "Close the diagram");
  back.appendChild(close);

  let scale = 1;
  let tx = 0;
  let ty = 0;
  const apply = () => {
    canvas.style.transform = `translate(${tx}px, ${ty}px) scale(${scale})`;
  };
  back.addEventListener(
    "wheel",
    (e) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
      scale = Math.min(8, Math.max(0.2, scale * factor));
      apply();
    },
    { passive: false },
  );
  let dragging = false;
  let px = 0;
  let py = 0;
  back.addEventListener("pointerdown", (e) => {
    if (e.target === close) return;
    dragging = true;
    px = e.clientX;
    py = e.clientY;
    back.setPointerCapture && back.setPointerCapture(e.pointerId);
  });
  back.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    tx += e.clientX - px;
    ty += e.clientY - py;
    px = e.clientX;
    py = e.clientY;
    apply();
  });
  const endDrag = () => (dragging = false);
  back.addEventListener("pointerup", endDrag);
  back.addEventListener("pointercancel", endDrag);

  const dismiss = () => {
    document.removeEventListener("keydown", onKey);
    back.remove();
  };
  const onKey = (e) => {
    if (e.key === "Escape") dismiss();
  };
  document.addEventListener("keydown", onKey);
  close.addEventListener("click", dismiss);
  // Only a click on the backdrop itself closes — a click that ends a drag
  // across the diagram must not dismiss the thing being read.
  back.addEventListener("click", (e) => {
    if (e.target === back) dismiss();
  });

  document.body.appendChild(back);
  close.focus();
}

/** Swap every ```mermaid code block inside `root` for its rendered diagram.
 *  A block that fails to render KEEPS its source on screen with a short note:
 *  a diagram the agent got syntactically wrong is still information, and a
 *  silently blank space would read as a product fault rather than a bad
 *  diagram. A block that is merely INCOMPLETE — the turn sealed mid-fence —
 *  is left alone without a note, because finalize renders it properly a
 *  moment later and a self-correcting error message is worse than silence. */
function renderMermaidBlocks(root) {
  if (!root) return;
  const blocks = root.querySelectorAll("code.language-mermaid");
  if (!blocks.length) return;
  (async () => {
    // The theme is read per diagram, not once for the batch: a switch part-way
    // through a long turn must not file the rest of it under the old palette.
    let lastTheme = _mermaidThemeKey();
    for (const code of blocks) {
      const host = code.closest("pre") || code;
      if (!host.isConnected) continue;
      const source = code.textContent || "";
      if (!source.trim()) continue;
      try {
        const cached = _mermaidCacheGet(_mermaidThemeKey() + "\n" + source);
        let svg = cached;
        if (svg === undefined) {
          const out = await _renderMermaid(source);
          svg = out.svg;
          lastTheme = out.themeKey;
          if (!hasDrawnContent(svg)) throw new Error("mermaid produced an empty diagram");
          _mermaidCacheSet(out.themeKey + "\n" + source, svg);
        }
        if (!host.isConnected) continue;
        host.replaceWith(_buildMermaidFigure(svg, source));
      } catch (err) {
        if (isTruncatedDiagram(err)) continue;
        if (!host.isConnected) continue;
        if (host.previousElementSibling && host.previousElementSibling.classList.contains("msg-mermaid-error")) {
          continue;
        }
        const note = document.createElement("div");
        note.className = "msg-mermaid-error";
        note.textContent = "This diagram could not be drawn; its source is below.";
        host.parentNode && host.parentNode.insertBefore(note, host);
      }
    }
    // A theme switch that fired while these were still rendering ran its
    // redraw over the figures that were in the DOM at the time — which is not
    // these. Catch them up rather than leaving an island until the next switch.
    if (_mermaidThemeKey() !== lastTheme) rerenderMermaidForTheme();
    maybeScrollToBottom();
  })().catch(() => {
    /* Diagrams are additive: the fenced source stays readable. */
  });
}

/** Redraw every diagram on screen in the current palette. Mermaid bakes its
 *  colours into the markup, so a theme switch leaves an already-rendered
 *  diagram as a light island on a dark page (or the reverse) until the thread
 *  is reloaded. `data-mermaid-src` is what makes this cheap: the source is on
 *  the node, so nothing has to go back through the markdown pipeline. */
function rerenderMermaidForTheme() {
  const figs = document.querySelectorAll(".msg-mermaid[data-mermaid-src]");
  if (!figs.length) return;
  (async () => {
    for (const fig of figs) {
      const source = fig.dataset.mermaidSrc || "";
      if (!source.trim()) continue;
      try {
        const cached = _mermaidCacheGet(_mermaidThemeKey() + "\n" + source);
        let svg = cached;
        if (svg === undefined) {
          const out = await _renderMermaid(source);
          if (!hasDrawnContent(out.svg)) continue;
          _mermaidCacheSet(out.themeKey + "\n" + source, out.svg);
          svg = out.svg;
        }
        const stage = fig.querySelector(".msg-mermaid-stage");
        if (stage) stage.innerHTML = svg;
      } catch (err) {
        /* Keep the diagram that is already on screen — a palette that no
           longer matches beats an empty space. */
      }
    }
  })().catch(() => {});
}

// The theme is switched by mutating <html data-theme> (see
// _theme_resolve.html), from the user menu AND from an OS-level change while
// the tab is open. Watching the attribute catches both without the toggle
// having to know diagrams exist.
if (typeof MutationObserver !== "undefined") {
  let _lastMermaidTheme = _mermaidThemeKey();
  new MutationObserver(() => {
    const now = _mermaidThemeKey();
    if (now === _lastMermaidTheme) return;
    _lastMermaidTheme = now;
    rerenderMermaidForTheme();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
}

// ---------- Sources block -------------------------------------------------
// The workspace prompt asks an answer that reports a figure to end with a
// fenced ```sources block. The server parses it and checks each table/metric
// claim against the turn's own tool calls (app/chat/sources.py); this renders
// that verdict and takes the raw fence off the screen.
//
// Borrowed shape, not borrowed rule: a mandated fenced trailer that the host
// lifts out and re-renders as chrome is how kai-agent does `next_actions`.
// The one place we deliberately diverge is the clipboard — kai strips its
// block when copying, because suggestions are chrome. Provenance is not: a
// transcript that dropped it would be exactly the report someone needs when
// they doubt a number, minus the part that answers them.
const _SOURCES_OPEN_RE = /```sources[ \t]*\r?\n/i;
const _SOURCES_CLOSE = "```";

/** Remove the raw fence(s) from rendered markdown. The block is a wire format
 *  between the agent and this renderer — showing it as a code block would put
 *  the machinery on screen next to the thing it produced.
 *
 *  The pattern is `g`: an answer that emits two provenance blocks used to
 *  have only its first removed, leaving the second on screen as raw
 *  machinery. (Devin Review.) Note `g` regexes carry `lastIndex` state across
 *  calls — safe here because `String.replace` with a `g` pattern resets it,
 *  but do not reuse this constant with `.test()`. */
function stripSourcesFence(markdown) {
  // `indexOf` for the body, not a non-greedy pattern. `[\s\S]*?```` rescans
  // to end-of-string for every unterminated opener, so a long reply full of
  // half-written markers cost work proportional to openers x length — the
  // same trap fixed server-side in `app/chat/sources.py`, and this is the
  // half that runs in the reader's browser on every message. An unterminated
  // opener is not a block: stopping there keeps a truncated answer from
  // swallowing everything after it. (Devin Review.)
  let out = markdown || "";
  for (;;) {
    const open = _SOURCES_OPEN_RE.exec(out);
    if (!open) break;
    const bodyStart = open.index + open[0].length;
    const close = out.indexOf(_SOURCES_CLOSE, bodyStart);
    if (close === -1) break;
    out = out.slice(0, open.index) + out.slice(close + _SOURCES_CLOSE.length);
  }
  return out.trimEnd();
}

const _CLAIM_LABEL = {
  table: "table",
  metric: "metric",
  glossary: "glossary",
  document: "document",
  artifact: "artifact",
  memory: "memory item",
  decision: "company decision",
  assumption: "assumes",
};

/** Where an assumption came from, as the reader sees it.
 *
 *  The report behind this (TCRD-289) was a row of six `assumes …` chips:
 *  "it's not clear enough where they originated and it's not easy to
 *  understand why those assumptions were made". The statement alone cannot
 *  answer either — "signed date proxied by close date" reads the same whether
 *  the question asked for it, a definition says so, the CRM has no better
 *  column, or the model guessed. So every `assumption:` line now carries an
 *  `origin:` from the server's closed vocabulary (`ASSUMPTION_ORIGINS` in
 *  app/chat/sources.py — the server normalizes, this map only labels) and a
 *  one-sentence `why:`; the chip shows the origin as a badge in front of the
 *  statement and the rationale on a second line.
 *
 *  Keys are the wire vocabulary; `tests/test_chat_sources_ui.py` pins them to
 *  the server's so the two cannot drift. Copy is the product's voice, not the
 *  model's: a badge is a category, and the model's own phrasing of where it
 *  got something is exactly what the badge exists to replace. */
const _ASSUMPTION_ORIGIN = {
  user: { label: "from your question", title: "Your question said or implied this." },
  definition: {
    label: "from a definition",
    title: "A metric definition, semantic model, glossary term or knowledge-base document says so.",
  },
  data: {
    label: "data gap",
    title: "The data does not carry what the question needs, so a proxy or a subset stood in.",
  },
  judgment: {
    label: "own judgment",
    title: "The answer's own choice — nothing in the question, the definitions or the data settles it.",
  },
};
/** The absence, made visible the same way "none declared" is: a line with no
 *  `origin:` (or one outside the vocabulary — the server hands those over as
 *  null rather than guessing) gets a dashed badge, not a blank. */
const _ASSUMPTION_ORIGIN_UNSTATED = {
  label: "origin not stated",
  title: "The answer did not say where this assumption came from.",
};

/** Where a claim's chip goes when you click it.
 *
 *  Checking a number means opening the thing it came from, so the chip that
 *  names that thing IS the link — it rendered as a dead label, which put the
 *  most obvious next click of the whole answer nowhere (#1974).
 *
 *  The workspace prompt asks for the REGISTRY ID on a `table:` line and the
 *  canonical `family/name` on a `metric:` one (see the "Say where every number
 *  came from" section of app/initial_workspace_default/CLAUDE.md), which is
 *  exactly what `/catalog/t/{id}` and the metrics tab's search take. A ref that
 *  resolves to nothing lands on the catalog's own not-found page, which is a
 *  true answer to "show me this table" — better than a chip that cannot be
 *  asked. `assumption` is free text about the analyst's own choices, with
 *  nothing to open, so it stays a plain label.
 *
 *  `glossary` links to the glossary tab of the same page, and WHICH tab is
 *  not cosmetic (#2258). The two registries behind those tabs answer to
 *  different rules: the metrics list is narrowed per caller — every metric
 *  bound to a table outside the caller's Data Package stack is dropped before
 *  render, matching `GET /api/metrics` — while the glossary is deliberately
 *  not gated that way, because it is business vocabulary rather than data
 *  (`GET /api/glossary*` serves any authenticated caller). So a term goes to
 *  the surface that governs terms: sending it through `all_metrics` would
 *  answer a glossary citation with a filtered metrics read that can only ever
 *  miss it. The term itself is what the tab's `?q=` filters on, which is what
 *  the prompt asks the agent to write on the line.
 *
 *  `document` used to stay a label too, for the opposite reason to an
 *  assumption's: there IS a page, and the ref alone cannot name it. Document
 *  detail is `/library/{slug}/f/{file_id}` — a collection slug and a file id,
 *  while the prompt asks the agent for the filename or the fact-graph subject
 *  id it actually saw. Neither resolves client-side, so building a link here
 *  the way `table`/`metric`/`glossary` do would land on a guess.
 *
 *  What changed: resolution moved server-side instead
 *  (`app/chat/document_links.py`, wired into the same `sources_verdict` call
 *  both `app/chat/manager.py` and `GET /sessions/{id}/messages` already make).
 *  The server holds the one thing the client never will — the caller's RBAC
 *  scope over collections — so it, not this function, decides whether a
 *  citation resolves to exactly one accessible file and hands back a `url`
 *  on the claim when it does. This function stays a dumb consumer: a
 *  `document` claim links when the server already resolved it, and stays a
 *  label — the same as an unresolved `table:` ref used to be impossible,
 *  but a `document:` ref routinely is — when it did not.
 *
 *  Built with encodeURIComponent, never string-pasted: the ref is model output
 *  and lands in a URL. `claim.url`, by contrast, is server-built from a
 *  repository row (a corpus id's slug, a `cf_*` id) and used as-is — nothing
 *  the model wrote reaches it. */
function _claimHref(claim) {
  const ref = (claim && claim.ref) || "";
  if (!ref) return "";
  if (claim.kind === "table") return `/catalog/t/${encodeURIComponent(ref)}`;
  if (claim.kind === "metric") return `/semantic-layer?tab=all_metrics&q=${encodeURIComponent(ref)}`;
  if (claim.kind === "glossary") return `/semantic-layer?tab=all_glossary&q=${encodeURIComponent(ref)}`;
  if (claim.kind === "document" && claim.url) return claim.url;
  // An `artifact` claim is SERVER-DERIVED (app/chat/artifact_sources.py):
  // its `url` is the reader-host link built from the share id, never from
  // anything the model wrote — an absolute http(s) URL, or nothing.
  if (claim.kind === "artifact") return _artifactHref(claim.url);
  return "";
}

/** A reader-host link the server built, or "" — the same http(s) rule the
 *  "Discussing" line applies before it sets an href. */
function _artifactHref(url) {
  return typeof url === "string" && /^https?:\/\//.test(url) ? url : "";
}

/** What an artifact chip is CALLED: its title (author text, set as a text
 *  node, never markup), falling back to the id when the server had none. */
function _artifactName(claim) {
  const title = typeof claim.title === "string" ? claim.title.trim() : "";
  return title || claim.ref || "Untitled artifact";
}

/** The chip's face for one claim. Every kind but `artifact` IS its ref — a
 *  registry id, a `family/name`, a filename. An artifact's ref is an opaque
 *  id nobody recognises (the defect in #2983), so the face is the title,
 *  with the version read and — for a live-data query — the query's name
 *  and when its rows were computed, as muted metadata after it. */
function _appendClaimFace(chip, c) {
  if (_RECORD_KINDS.has(c.kind)) {
    chip.appendChild(document.createTextNode(_recordName(c)));
    return;
  }
  if (c.kind !== "artifact") {
    chip.appendChild(document.createTextNode(c.ref));
    return;
  }
  chip.appendChild(document.createTextNode(_artifactName(c)));
  const bits = [];
  if (Number.isInteger(c.version)) bits.push(`v${c.version}`);
  if (typeof c.query === "string" && c.query) bits.push(c.query);
  if (typeof c.refreshed_at === "string" && c.refreshed_at) bits.push(`data as of ${_asOf(c.refreshed_at)}`);
  if (!bits.length) return;
  const meta = document.createElement("span");
  meta.className = "msg-source-meta";
  meta.textContent = bits.join(" · ");
  chip.appendChild(meta);
}

/** An ISO timestamp as the reader's local date and time; the raw string
 *  when it does not parse (the server hands over whatever the snapshot
 *  recorded, and a chip must never go blank over a format). */
function _asOf(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** The safety net for the answer TEXT (#2983): a model that cites an
 *  artifact by its bare id in inline code — `PuPZvpKxgXUJ6EZCa7TnM3O5` —
 *  gets that code span replaced with a link carrying the title, but ONLY
 *  for an id (or share id) that is one of THIS turn's own artifact sources,
 *  which the server derived from the tool calls that actually ran. No
 *  guessing: an id the turn did not read stays exactly as written, and a
 *  code block (`pre > code`) is never touched. The title is a text node. */
function _linkArtifactIds(bubble, claims) {
  const body = bubble && bubble.querySelector(".msg-body");
  if (!body || !claims.length) return;
  const byId = new Map();
  for (const c of claims) {
    const href = _artifactHref(c.url);
    if (!href) continue;
    if (c.ref) byId.set(c.ref, c);
    if (typeof c.share_id === "string" && c.share_id) byId.set(c.share_id, c);
  }
  if (!byId.size) return;
  for (const code of body.querySelectorAll("code")) {
    if (code.closest("pre, a, .tool-block")) continue;
    const claim = byId.get((code.textContent || "").trim());
    if (!claim) continue;
    const a = document.createElement("a");
    a.className = "msg-artifact-ref";
    a.href = _artifactHref(claim.url);
    a.target = "_blank";
    a.rel = "noopener";
    a.textContent = _artifactName(claim);
    code.replaceWith(a);
  }
}

/** Chips under an assistant turn. `verdict` is the server's, never recomputed
 *  here — the client has no record of what actually ran, and a second opinion
 *  derived from less information would be worse than none. */
/** Did this answer render something a reader would want a source for?
 *  Checked in the DOM after rendering — mermaid may still be its `<pre>` at
 *  this point (rendering is async), so both forms count. Both names are
 *  load-bearing and neither is `mermaid`: the fence sanitizes to
 *  `<pre><code class="language-mermaid">`, and the rendered figure is
 *  `.msg-mermaid`. The earlier `pre.mermaid, .mermaid` pair matched neither,
 *  so a diagram-only answer was read as having no figure at all. */
function _bubbleHasFigure(bubble) {
  const body = bubble && bubble.querySelector(".msg-body");
  if (!body) return false;
  // Scoped to `.msg-body`, and CHROME is excluded: every code block gets a
  // copy button with an icon, so a bare `svg, img` query matched a plain
  // answer that merely contained a snippet — including greetings — and hung
  // "Sources — none declared" under it. Only marks that came from the
  // answer's own markdown count. (Devin Review.)
  const candidates = body.querySelectorAll("table, svg, img, code.language-mermaid, .msg-mermaid");
  for (const el of candidates) {
    if (el.closest("button, .msg-actions, .code-actions, .tool-block")) continue;
    return true;
  }
  return false;
}

//: The category icon a chip wears instead of spelling its category out. With
//: five tables cited, "table" was read five times; the glyph says it in a
//: fraction of the width, and the WORD survives in the chip's aria-label and
//: tooltip, so nothing is lost to a screen reader.
//:
//: One glyph per checkable kind, pinned against the server's
//: `VERIFIABLE_KINDS` by tests/test_chat_sources_ui.py. `assumption` has
//: none on purpose — it is not a reference, and it wears an origin badge
//: instead (see `_renderAssumptionChip`).
const _CLAIM_ICON = {
  table: "table",
  metric: "chart-line",
  glossary: "book-open",
  document: "file-text",
  artifact: "file",
  memory: "notebook",
  decision: "flag",
};

const _RECORD_KINDS = new Set(["memory", "decision"]);

function _recordName(claim) {
  const title = typeof claim.title === "string" ? claim.title.trim() : "";
  return title || claim.ref;
}

//: How many references the row shows before the rest fold behind "+N more".
//: Four covers the overwhelming majority of answers outright — under it there
//: is no control at all and nothing about the row changes.
const _SOURCES_VISIBLE = 4;

//: The bubble's tail, in the order it reads: what the answer rested on, then
//: what you can do with the ANSWER, then what you might ask NEXT. Every piece
//: arrives on its own schedule and the two render paths deliver them in
//: OPPOSITE orders — live, finalize renders provenance before the actions row
//: exists; on a history reload the actions row is already there before any of
//: it. So no appender may assume it ran first.
//:
//: This list is the contract, and `_placeInTail` is the only way to honour it:
//: each piece inserts before the first LATER kind already present, and falls
//: back to appending. Hand-rolling that per appender is what let the
//: facts-scope line land under the suggestions it is supposed to precede.
const _BUBBLE_TAIL_ORDER = [
  ".msg-sources",
  ".msg-sources.is-assumptions",
  ".msg-facts-scope",
  ".msg-actions",
  ".cloud-chat-notes",
  ".cloud-chat-next-actions",
];

function _placeInTail(bubble, node, selector) {
  const rank = _BUBBLE_TAIL_ORDER.indexOf(selector);
  for (let i = rank + 1; rank !== -1 && i < _BUBBLE_TAIL_ORDER.length; i++) {
    const later = bubble.querySelector(`:scope > ${_BUBBLE_TAIL_ORDER[i]}`);
    if (later) {
      bubble.insertBefore(node, later);
      return;
    }
  }
  bubble.appendChild(node);
}

/** One assumption: the origin badge, the statement, and — when the answer
 *  gave one — the rationale on its own line. Never a link: an assumption
 *  names nothing to open (see _claimHref).
 *
 *  It is a ROW, not a pill. As a full-width chip (measured 681-811px at 43px
 *  tall, mono, filled) five caveats outweighed the provenance above them,
 *  which inverts what the tail is for. And it repeated exactly what the
 *  sources row had already stopped doing (see
 *  `test_the_sources_row_says_each_thing_once`): the word `assumes` on every
 *  row — unstyled bare mono, that class carried no CSS rule at all — and the
 *  `WHY` label on every row.
 *
 *  Both words are dropped from the FACE and neither leaves the chip: the row
 *  is already labelled "Assumptions", and the category plus the origin ride
 *  the accessible name, the same bargain `renderSourcesChips` struck when the
 *  category became a glyph. */
function _renderAssumptionChip(c) {
  const known = c.origin && Object.prototype.hasOwnProperty.call(_ASSUMPTION_ORIGIN, c.origin);
  const origin = known ? c.origin : "unstated";
  const copy = known ? _ASSUMPTION_ORIGIN[c.origin] : _ASSUMPTION_ORIGIN_UNSTATED;
  const chip = document.createElement("span");
  chip.className = `msg-source-chip is-neutral is-assumption is-origin-${origin}`;
  const badge = document.createElement("span");
  badge.className = `msg-source-origin is-origin-${origin}`;
  badge.textContent = copy.label;
  badge.title = copy.title;
  chip.appendChild(badge);
  const text = document.createElement("span");
  text.className = "msg-source-text";
  text.textContent = c.ref || "";
  chip.appendChild(text);
  if (c.why) {
    const why = document.createElement("span");
    why.className = "msg-source-why";
    why.appendChild(document.createTextNode(c.why));
    chip.appendChild(why);
  }
  // What left the face must not leave the chip.
  chip.setAttribute("aria-label", `${_CLAIM_LABEL.assumption} ${c.ref || ""}, ${copy.label}`);
  return chip;
}

function renderSourcesChips(bubble, verdict) {
  if (!verdict) return;
  const claims = verdict.claims || [];
  // Nothing declared AND nothing claimed: stay silent. "No source declared"
  // under a greeting or a clarifying question is noise, and the server cannot
  // tell a figure from a sentence. The honest signal is the one below —
  // shown only once an answer has claimed something, or has been asked to.
  // Nothing declared: normally silent, EXCEPT when the answer rendered a
  // figure. The comment above is right that the server cannot tell a figure
  // from a sentence — but this runs after the body is in the DOM, so the
  // client can: a table, a chart or an image is exactly the case this feature
  // exists to expose, and staying quiet there showed an unsourced figure as
  // an ordinary answer. A greeting still gets nothing. (Devin Review.)
  if (!verdict.declared && claims.length === 0 && !_bubbleHasFigure(bubble)) return;

  // Two rows, not one. A `table:`, `metric:` or `document:` is something the
  // answer READ; an `assumption:` is something it DECIDED. Filed together
  // under one SOURCES label, six `assumes …` chips read as neither
  // (TCRD-289) — and the "none declared" signal below is about provenance,
  // so it is judged on the references alone: an answer that named only
  // assumptions has, truthfully, declared no source.
  //
  // Which makes this split load-bearing for every kind, not just today's
  // three: it keys on "not an assumption" rather than on a list of
  // reference kinds, so `document:` — added because the vocabulary having
  // no word for a file is what pushed five PDF citations into the
  // assumptions row, under a "none declared" that was counting only SQL —
  // landed here without a line of its own.
  const provenance = claims.filter((c) => c.kind !== "assumption");
  const assumptions = claims.filter((c) => c.kind === "assumption");
  _linkArtifactIds(bubble, provenance.filter((c) => c.kind === "artifact"));

  const wrap = document.createElement("div");
  wrap.className = "msg-sources";

  const label = document.createElement("span");
  label.className = "msg-sources-label";
  label.textContent = "Sources";
  wrap.appendChild(label);

  const showsSources = provenance.length > 0 || _bubbleHasFigure(bubble);
  if (!provenance.length) {
    const none = document.createElement("span");
    none.className = "msg-source-chip is-none";
    none.textContent = "none declared";
    wrap.appendChild(none);
  }

  const list = document.createElement("span");
  list.className = "msg-sources-list";
  wrap.appendChild(list);

  const chips = provenance.map((c) => {
    const href = _claimHref(c);
    // Three shapes, and the third one is new with the citation panel (#2258).
    // A chip with a destination is an <a>, as it always was. A chip WITHOUT
    // one used to be a dead label — which in practice meant every `document:`
    // whose ref the server could not resolve to exactly one accessible file,
    // and the reader got a chip that did nothing and no reason why. The panel
    // can answer that now ("either nothing here is named that, or the name
    // matches more than one file"), so it is a button: something to press,
    // with no href to pretend it is a link to somewhere.
    const opensPanel = CITATION_PANEL_KINDS.has(c.kind);
    const chip = document.createElement(href ? "a" : opensPanel ? "button" : "span");
    if (href) chip.href = href;
    // An artifact chip is a plain link to the document on the reader host,
    // which is another origin — open it beside the conversation, the same
    // courtesy the "Discussing" line extends, rather than navigating away.
    if (href && c.kind === "artifact") {
      chip.target = "_blank";
      chip.rel = "noopener";
    }
    if (!href && opensPanel) chip.type = "button";
    // Three states, and the middle one is the point of the whole feature:
    // verified (a tool call supports it), unverified (the answer named
    // something nothing ran touched), and neutral (nothing to check against).
    const state = c.verified === true ? "is-ok" : c.verified === false ? "is-unverified" : "is-neutral";
    chip.className = `msg-source-chip ${state}${href ? " is-link" : ""}`;
    const iconName = _CLAIM_ICON[c.kind];
    if (iconName) {
      const icon = document.createElement("span");
      icon.className = "msg-source-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.appendChild(iconEl(iconName));
      chip.appendChild(icon);
    }
    _appendClaimFace(chip, c);
    // Every citation opens BESIDE the answer instead of taking the reader to
    // the page it names (#2258). Checking what counts as revenue — or what is
    // actually in the table the figure came from — used to cost them their
    // place in the conversation, which is the exact cost the provenance row
    // was built to avoid.
    //
    // The href stays, and is not a formality: cmd-click, middle-click and
    // "open in new tab" keep working, and if this module ever fails to load
    // the chip is still a link to the page it always went to. Only a plain
    // left click is taken, and only when the panel actually accepted the
    // claim.
    if (opensPanel) {
      chip.addEventListener("click", (e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || (e.button != null && e.button !== 0)) return;
        if (openCitationPanel({ kind: c.kind, ref: c.ref, verified: c.verified }, chip)) e.preventDefault();
      });
    }
    // The category and the verdict left the chip's FACE; they must not leave
    // the chip. Both ride the accessible name, and the verdict keeps the
    // tooltip it always had.
    const kindWord = _CLAIM_LABEL[c.kind] || c.kind;
    const name = c.kind === "artifact" ? _artifactName(c) : _RECORD_KINDS.has(c.kind) ? _recordName(c) : c.ref;
    if (c.verified === false) {
      chip.title = "No tool call in this turn touched this — the answer named it, nothing ran on it.";
      chip.setAttribute("aria-label", `${kindWord} ${name}, unverified`);
    } else if (c.verified === true) {
      chip.title =
        c.kind === "artifact"
          ? "The agent read this artifact in this turn."
          : _RECORD_KINDS.has(c.kind)
            ? `${c.ref}, available to this conversation.`
            : "A tool call in this turn used this.";
      chip.setAttribute("aria-label", `${kindWord} ${name}, verified`);
    } else {
      chip.setAttribute("aria-label", `${kindWord} ${name}`);
    }
    return chip;
  });

  if (chips.length <= _SOURCES_VISIBLE) {
    list.replaceChildren(...chips);
  } else {
    const [, more] = _expandInPlace({
      paint: (expanded) => list.replaceChildren(...(expanded ? chips : chips.slice(0, _SOURCES_VISIBLE))),
      expandLabel: `+${chips.length - _SOURCES_VISIBLE} more`,
      collapseLabel: "Show fewer",
      className: "msg-source-more",
    });
    wrap.appendChild(more);
  }
  // The verdict, said ONCE. It used to be shouted on every unverified chip,
  // which inverted the salience of the whole row: the model names more than
  // it queries, so the exception colour became the row's dominant colour and
  // the genuinely-checked sources had no way to look calm. The chips still
  // differ (dashed, amber ink); only the WORD is summarised.
  const unverified = provenance.filter((c) => c.verified === false).length;
  if (unverified) {
    const flag = document.createElement("span");
    flag.className = "msg-source-flag";
    flag.title = "No tool call in this turn touched these — the answer named them, nothing ran on them.";
    flag.appendChild(iconEl("triangle-alert"));
    flag.appendChild(document.createTextNode(`${unverified} unverified`));
    wrap.appendChild(flag);
  }
  if (showsSources) _placeInTail(bubble, wrap, ".msg-sources");

  // The assumptions row is TCRD-289's, not a prose line of mine: an origin
  // badge and a rationale per assumption say strictly more than "Assumes: …"
  // could. It only joins the tail contract here (_placeInTail) so it cannot
  // land under the follow-ups when those arrive first.
  //
  // COLLAPSED by default, and the label is the control. An assumption is
  // something you check when you doubt the number, not something you read on
  // the way past it — expanded it was the tallest thing under the answer,
  // which put the method caveats above the answer's own provenance in the
  // reading order. The count is on the toggle so the row still says how much
  // is behind it: collapsing a thing to nothing is how the "none declared"
  // signal drifted in the first place.
  if (!assumptions.length) return;
  const arow = document.createElement("div");
  arow.className = "msg-sources is-assumptions is-collapsed";

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "msg-assumptions-toggle";
  toggle.setAttribute("aria-expanded", "false");
  const alabel = document.createElement("span");
  alabel.className = "msg-sources-label";
  alabel.textContent = "Assumptions";
  toggle.appendChild(alabel);
  const acount = document.createElement("span");
  acount.className = "msg-assumptions-count";
  acount.textContent = String(assumptions.length);
  toggle.appendChild(acount);

  // `judgment` is the one origin the reader most needs to notice — the
  // answer's own choice, with nothing in the question, the definitions or the
  // data behind it. Hiding that behind a collapse would undo the point of
  // TCRD-289, so it is summarised ON the closed toggle, the same way the
  // provenance row summarises "N unverified" once instead of per chip.
  const judged = assumptions.filter((c) => c.origin === "judgment").length;
  if (judged) {
    const flag = document.createElement("span");
    flag.className = "msg-assumptions-judged";
    flag.textContent = `${judged} on own judgment`;
    flag.title = "Chosen by the answer itself — nothing in the question, the definitions or the data settles it.";
    toggle.appendChild(flag);
  }
  const chev = document.createElement("span");
  chev.className = "msg-assumptions-chevron";
  chev.setAttribute("aria-hidden", "true");
  chev.appendChild(iconEl("chevron-down"));
  toggle.appendChild(chev);
  arow.appendChild(toggle);

  // A class of its own, NOT the provenance row's `msg-sources-list`. That
  // class is `display: contents`, which cannot be hidden — an element that
  // generates no box has no box to suppress — so borrowing it forced an
  // author `display` override, and an author `display` outranks the UA
  // stylesheet's `[hidden] { display: none }` on cascade ORIGIN. The row
  // then opened expanded with `hidden` set and ignored. A plain div is
  // block by default and `hidden` just works.
  const alist = document.createElement("div");
  alist.className = "msg-assumptions-list";
  alist.hidden = true;
  for (const c of assumptions) alist.appendChild(_renderAssumptionChip(c));
  arow.appendChild(alist);

  toggle.onclick = () => {
    const open = toggle.getAttribute("aria-expanded") === "true";
    toggle.setAttribute("aria-expanded", open ? "false" : "true");
    alist.hidden = open;
    arow.classList.toggle("is-collapsed", open);
  };
  _placeInTail(bubble, arow, ".msg-sources.is-assumptions");
}

// ---------- Next-actions block ---------------------------------------------
// The workspace prompt asks the agent to end each answer with a fenced
// ```next_actions block — one short follow-up prompt per "- " line. Unlike
// the sources fence above, this trailer IS chrome: it is stripped from the
// clipboard too, and re-rendered as one-click buttons under the answer.
// Same loop shape as stripSourcesFence: global, unterminated-safe, indexOf
// for the close (a non-greedy pattern rescans to end-of-string per opener).
const _NEXT_ACTIONS_OPEN_RE = /```next_actions[ \t]*\r?\n/i;
const _NEXT_ACTIONS_CLOSE = "```";
const _NEXT_ACTIONS_MAX = 3;

//: Every chip PRE-FILLS the composer and stops there — it never sends. Two
//: live incidents in two days, both from the same one-click submit:
//:
//: 1. (2026-09-09) The model wrote a suggestion with fill-in-the-blank
//:    brackets left in — `Client is [name], [industry], <engagement type>` —
//:    and the chip sent the template back to the model verbatim. Three lost
//:    round-trips in one session, the model's own reply naming the mechanism
//:    ("those one-click suggestions send verbatim").
//: 2. (2026-09-10) A reader clicked a chip under an answer they had left open
//:    for two hours. The suggestion went out as THEIR message — persisted as a
//:    plain `user` row under their address, indistinguishable in the transcript
//:    from a sentence they typed — and started an eight-minute agentic turn
//:    they had to stop twice. The report: "Agnes made up a query from me. This
//:    was not my query."
//:
//: The first was patched by detecting placeholders and pre-filling only those.
//: The second says the distinction was never the point: what the reader is
//: owed is not a better guess at which suggestions are safe to send, but the
//: chance to SEE the sentence in the composer before it becomes theirs. So the
//: guarded branch is now the only branch, and the placeholder regex it needed
//: is gone with the send it guarded.
//:
//: The chip still does its job in one click: the text is in the composer, the
//: cursor is in it, and Enter sends. That keystroke is the whole cost, and it
//: buys back authorship of every message in the thread.

function extractNextActions(markdown) {
  let out = markdown || "";
  const actions = [];
  for (;;) {
    const open = _NEXT_ACTIONS_OPEN_RE.exec(out);
    if (!open) break;
    const bodyStart = open.index + open[0].length;
    const close = out.indexOf(_NEXT_ACTIONS_CLOSE, bodyStart);
    if (close === -1) break;
    for (const line of out.slice(bodyStart, close).split("\n")) {
      const m = /^\s*[-*]\s+(.+?)\s*$/.exec(line);
      if (m) actions.push(m[1]);
    }
    out = out.slice(0, open.index) + out.slice(close + _NEXT_ACTIONS_CLOSE.length);
  }
  return { text: out.trimEnd(), actions: actions.slice(0, _NEXT_ACTIONS_MAX) };
}

/** True while the stream sits inside a trailer fence whose closing ``` has
 *  not arrived yet.
 *
 *  This is the window TCRD-213 is actually about. The `next_actions` chips are
 *  NOT a second LLM call made after streaming — they are a fenced trailer at
 *  the end of the SAME streamed answer, and `_streamingSafeText` deliberately
 *  withholds a half-open fence so raw ``` markup never flashes on screen. The
 *  consequence is that once the prose ends, tokens keep arriving for as long
 *  as the model spends on `sources` + `next_actions`, while the painted text
 *  cannot change. The turn is working; the screen cannot show it. A blinking
 *  caret under finished-looking prose is indistinguishable from a hang, which
 *  is exactly the "vypadá to, jako by se aplikace zasekla" report.
 *
 *  Scans to the LAST opener of either trailer and asks whether a close
 *  follows it, so a closed `sources` fence ahead of an still-open
 *  `next_actions` one is judged on the open one. */
function _inWithheldTrailer(text) {
  const s = text || "";
  let last = -1;
  for (const re of [_SOURCES_OPEN_RE, _NEXT_ACTIONS_OPEN_RE, _RUN_REPORT_OPEN_RE]) {
    const g = new RegExp(re.source, "gi");
    let m;
    while ((m = g.exec(s)) !== null) last = Math.max(last, m.index + m[0].length);
  }
  if (last === -1) return false;
  return s.indexOf("```", last) === -1;
}

const _RUN_REPORT_OPEN_RE = /```run_report[ \t]*\r?\n/i;

function stripRunReportFence(markdown) {
  let out = markdown || "";
  for (;;) {
    const open = _RUN_REPORT_OPEN_RE.exec(out);
    if (!open) break;
    const bodyStart = open.index + open[0].length;
    const close = out.indexOf("```", bodyStart);
    if (close === -1) break;
    out = out.slice(0, open.index) + out.slice(close + 3);
  }
  return out.trimEnd();
}

function stripNextActionsFence(markdown) {
  return stripRunReportFence(extractNextActions(markdown).text);
}

/** One-click follow-ups under the LATEST assistant answer. Exactly one chip
 *  row exists at a time — a new row (or a new user message) removes the old
 *  one, mirroring how suggestions age out the moment the conversation moves. */
// ---------- Facts scope line -------------------------------------------
// design doc §13.2 "Chat": "answered from N documents in M collections you
// can access" — the one line that lets a reader tell "we don't have it"
// apart from "you can't see it" after a fact-graph-using turn.

/** Append the end-of-turn scope line under an answer, when this turn's
 *  `graph_claims` tool results named at least one document.
 *
 *  MECHANISM, stated plainly: N/M are a purely CLIENT-SIDE tally of the
 *  `corpus_file_id`/`corpus_id` pairs already shown in this turn's rendered
 *  `graph_claims` result cards (`_turnFactDocumentIds` / `_turnFactCollectionIds`,
 *  filled by `_recordFactClaimsEvidence` as each tool_result frame arrives) —
 *  NOT a fresh server-side aggregate query. That makes it honest in one
 *  direction only: since every `graph_claims` call already ran through the
 *  caller-scoped repository (spec §5), the tally can never OVERCLAIM more
 *  than the caller can actually see — but it CAN undercount, e.g. an agent
 *  that called `graph_search`/`graph_neighbors` without ever reading evidence
 *  via `graph_claims` shows no line at all, same as a turn with no sources.
 *  Resets the tally after rendering — see `_resetFactsTurnEvidence`. */
function renderFactsScopeLine(bubble) {
  if (!bubble) return;
  const docCount = _turnFactDocumentIds.size;
  if (docCount > 0) {
    const colCount = _turnFactCollectionIds.size;
    const line = document.createElement("p");
    line.className = "msg-facts-scope";
    const docWord = docCount === 1 ? "document" : "documents";
    const colWord = colCount === 1 ? "collection" : "collections";
    line.textContent = `Answered from ${docCount} ${docWord} in ${colCount} ${colWord} you can access.`;
    // Provenance, so it belongs with the sources — above the actions row and
    // above the follow-ups. A bare append put it UNDER the suggestions
    // whenever they arrived first, contradicting the tail order the rest of
    // the file documents. (Review on #2049.)
    _placeInTail(bubble, line, ".msg-facts-scope");
  }
  _resetFactsTurnEvidence();
}

//: The suggestion the composer currently holds because a chip put it there —
//: `{text, source, itemId, turnId}` — or null. Read once by the send path to
//: record the accept (spec 2026-09-16 §1.1), dropped when the composer is
//: emptied: a reader who cleared the box and typed afresh is not editing a
//: suggestion.
let _composerSeed = null;

//: How many `input` events the composer has seen — bumped by its listener,
//: never by a programmatic assignment. A deferred prefill compares it with
//: the value it captured to learn whether the person typed meanwhile,
//: which the text alone cannot say (edit, undo: same words, but theirs).
let _composerInputGen = 0;

/** Replace the composer's text programmatically — history recall, a slash
 *  pick, a landing starter. None of these came from a suggestion chip, so
 *  whatever seed the composer held is dropped: sending the recalled prompt
 *  must not record an accept for a chip the reader did not send. */
function _setComposerText(ta, value) {
  // A held composer's text is the message waiting to go out (TEAG-205).
  if (_composerHeld) return;
  ta.value = value;
  _composerSeed = null;
  // A fold request replaced by anything else takes its note with it.
  _syncFoldCommentNote();
  if (typeof _dropActionNote === "function") _dropActionNote();
}

//: True while a submit is waiting for an existing conversation's socket to come
//: back with the reader's text still in the composer (TEAG-205). The form's
//: submit handler reads it so a second Enter cannot send the same text twice.
let _composerHeld = false;

/** Keep the text in the composer, locked, while the submit waits for the
 *  socket. Clearing it up front read as "sent" and, when the reconnect then
 *  failed seconds later, as "your message was thrown away" — even though the
 *  catch refilled it. */
function _holdComposer(ta) {
  _composerHeld = true;
  ta.readOnly = true;
  ta.setAttribute("aria-busy", "true");
}

/** Unlock a held composer. `sentText` is the text the submit has now handed
 *  to the socket: the composer is emptied only while it still holds exactly
 *  that, so nothing the page put there meanwhile is lost. On a failure pass
 *  null and the text simply stays for the retry. */
function _releaseComposer(ta, sentText) {
  if (!_composerHeld) return;
  _composerHeld = false;
  ta.readOnly = !!_sessionReadOnlyNotice();
  ta.removeAttribute("aria-busy");
  if (sentText != null && ta.value.trim() === sentText) {
    ta.value = "";
    autosizeComposer();
  }
}

function renderNextActions(bubble, actions, pending = false) {
  _clearNextActions();
  if (!bubble || !actions || actions.length === 0) return;
  const row = document.createElement("div");
  row.className = "cloud-chat-next-actions";
  // Named, like the landing screen's row and like SOURCES beside it: a bare
  // stack of buttons under an answer does not say whose suggestions they are
  // or that they are optional. Reuses the landing row's own heading class so
  // the two rows are labelled in one voice.
  const heading = document.createElement("p");
  heading.className = "rdb-actions-hd cloud-chat-next-actions-hd";
  heading.textContent = "Suggested actions";
  row.appendChild(heading);
  for (const entry of actions) {
    const action = typeof entry === "string" ? entry : String(entry.text || "");
    if (!action) continue;
    const source = typeof entry === "string" ? "model" : entry.source || "model";
    const itemId = typeof entry === "string" ? null : entry.item_id || null;
    const badge = typeof entry === "string" ? "" : entry.badge || "";
    // Built as the landing screen's own suggestion chip (`.rdb-action`, see
    // chat_dashboard.css) rather than as a lookalike: these are the same
    // offer — a question you can ask next — and they were reading as two
    // different components, one at the top of the page and one under every
    // answer. Reusing the class means they cannot drift apart again, and
    // `.cloud-chat-next-action` is left holding only what is genuinely
    // different here: the mid-stream disabled state below.
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rdb-action cloud-chat-next-action";
    btn.dataset.source = source;
    if (itemId) btn.dataset.itemId = itemId;
    const icon = document.createElement("span");
    icon.className = "rdb-action-icon";
    icon.setAttribute("aria-hidden", "true");
    icon.appendChild(iconEl("arrow-right"));
    btn.appendChild(icon);
    // The title goes inside `.rdb-action-txt`, not straight into the button —
    // the same nesting the landing row builds (chat_dashboard.js). It is not
    // decoration: `.rdb-action-title` is `flex-shrink: 0` + `white-space:
    // nowrap`, so on its own it cannot give up width, and a long follow-up
    // overflows a narrow bubble or viewport. The wrapper is the shrinkable
    // half — `flex: 0 1 auto; min-width: 0; overflow: hidden` — and reusing
    // it keeps the two rows from drifting apart again (Devin Review on #2049).
    const text = document.createElement("span");
    text.className = "rdb-action-txt";
    const label = document.createElement("span");
    label.className = "rdb-action-title";
    label.textContent = action;
    text.appendChild(label);
    if (badge) {
      const b = document.createElement("span");
      b.className = "rdb-action-badge";
      b.textContent = badge;
      text.appendChild(b);
      btn.setAttribute("aria-label", `${action} — from ${badge}`);
    }
    btn.appendChild(text);
    // `pending` is the mid-stream draw: the trailer has closed but the turn
    // has not. Showing the row there is the point — the reader learns the
    // follow-ups exist while the tail is still arriving — but it must not be
    // usable yet: the suggestions belong to an answer that has not finished
    // saying what it wanted to suggest, and finalize re-renders this same row
    // enabled a moment later. (It also used to be a correctness gate, back
    // when the click submitted: submitUserMessage calls _resetStreamingState(),
    // which drops the stream pointers, so the old turn's remaining frames
    // landed in a fresh bubble below the new user message. Pre-filling the
    // composer cannot do that — this is now UX only.)
    btn.disabled = pending;
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      const ta = $("chat-input");
      if (!ta) return;
      // Remember where the composer's text came from, so that IF the reader
      // sends it the send path can record the accept — which chip, under
      // which turn, edited or not. A chip with no turn id (a DuckDB-backed
      // instance, a synthetic row) records nothing, like it gets no thumbs.
      const article = bubble.closest("article");
      _composerSeed = { text: action, source, itemId, turnId: (article && article.dataset.turnId) || null };
      // Pre-fill and stop. NEVER submit from here — see the note above
      // `extractNextActions` for the two live incidents that bought this rule.
      // The reader sees the sentence in their own composer and presses Enter,
      // which is what makes the resulting message theirs.
      ta.value = action;
      ta.focus();
      // The assignment above is programmatic and does not fire the textarea's
      // own "input" listener — the one that owns autosizing, prompt-history
      // reset, and slash-menu sync — so a chip clicked while e.g. the slash
      // menu was open left the menu open and the box at its old height.
      // Dispatch it ourselves so that one synchronisation path runs instead of
      // a second, duplicated one here.
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    });
    row.appendChild(btn);
  }
  // Last in `_BUBBLE_TAIL_ORDER`: the suggestions are the only forward-looking
  // thing in the tail, so they close the bubble. Sitting them above the
  // actions row put a timestamp underneath an invitation and made the row look
  // like it belonged to the suggestions rather than to the message.
  _placeInTail(bubble, row, ".cloud-chat-next-actions");
}

function _clearNextActions() {
  document.querySelectorAll(".cloud-chat-next-actions").forEach(el => el.remove());
}

/** The one way answer markdown reaches the DOM: both wire-format trailers
 *  removed, SVG fences drawn as charts, then sanitized. Streaming and both
 *  final render paths go through here so a fence can never reach the screen
 *  from one path and not another. */
function renderAnswerMarkdown(content) {
  return renderMarkdownSafe(stripNextActionsFence(stripSourcesFence(content)), answerParseOptions());
}

/** The answer text `renderAnswerMarkdown` actually paints: the same two
 *  trailers removed in the same order. What the first-token journey tests for readable text, so a turn
 *  that is only a fence never counts as an answer the reader saw. */
function _answerDisplayText(content) {
  return stripNextActionsFence(stripSourcesFence(content));
}

const _USER_NOTE_TOOL = "remember";
const _USER_NOTE_HOSTS = ["mcp__host__", "mcp__agnes__"];
const _USER_NOTE_DISMISS_MS = 8000;
const _USER_NOTE_COLLAPSED = new Set([
  "checking",
  "saved",
  "dismissed",
  "removed",
  "undone",
  "gone",
  "locked",
  "unchecked",
  "suggested",
]);
const _userNoteCalls = new Map();
const _standingToolCalls = new Set();
const _userNoteIndexCache = new Map();
const _userNotePending = new Map();
const _userNoteOf = new WeakMap();
const _userNoteCounted = new Set();
const _userNoteDeleted = new Set();
const _USER_NOTE_ID = /^[A-Za-z0-9_-]+$/;
let _turnUserNotes = [];
let _userNoteCount =
  Number.parseInt((document.body && document.body.dataset && document.body.dataset.userMemoryNotes) || "0", 10) || 0;

function _autoNotedFromPage() {
  const data = document.body && document.body.dataset;
  const agentId = (data && data.userMemoryAgent) || "";
  if (!_userMemoryOn || !_isUserNoteId(agentId)) return [];
  let rows;
  try {
    rows = JSON.parse((data && data.userMemoryAutoNoted) || "[]");
  } catch (_err) {
    return [];
  }
  if (!Array.isArray(rows)) return [];
  return rows
    .filter((row) => row && _isUserNoteId(row.id) && typeof row.content === "string")
    .map((row) => ({ id: row.id, agentId, content: row.content, status: "active", origin: "observed" }));
}

function _showAutoNoted() {
  const notes = _autoNotedFromPage();
  const hint = $("chat-memory-hint");
  if (!notes.length || !hint || !hint.parentNode) return;
  const box = document.createElement("div");
  box.id = "chat-auto-noted";
  box.className = "cloud-chat-notes cloud-chat-auto-noted";
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", "Saved automatically");
  box.appendChild(
    _userNoteLine(
      "cloud-chat-memory-hint",
      notes.length === 1
        ? "1 note saved automatically from your recent conversations:"
        : `${notes.length} notes saved automatically from your recent conversations:`,
    ),
  );
  for (const note of notes) {
    _userNoteCounted.add(note.id);
    box.appendChild(_buildUserNote(note, false));
  }
  hint.parentNode.insertBefore(box, hint.nextSibling);
  _syncMemoryControl();
}

if (typeof window !== "undefined" && window.addEventListener) {
  window.addEventListener("pagehide", () => _userNoteBeaconDismissals());
  window.addEventListener("pageshow", (event) => _userNotePageShow(event));
}

function _isUserNoteTool(tool) {
  if (typeof tool !== "string" || _plainToolName(tool) !== _USER_NOTE_TOOL) return false;
  return tool === _USER_NOTE_TOOL || _USER_NOTE_HOSTS.some((prefix) => tool.startsWith(prefix));
}

function _userNoteToolCall(frame) {
  if (!_isUserNoteTool(frame.tool)) return false;
  if (frame.tool_use_id) _userNoteCalls.set(frame.tool_use_id, frame.args || {});
  clearThinkingPlaceholder();
  _sealStreamingSegment();
  return true;
}

function _isUserNoteId(value) {
  return typeof value === "string" && _USER_NOTE_ID.test(value);
}

function _userNoteFromResult(rawResult, args) {
  const result = _unwrapPreviewToolResult(rawResult);
  const proposed =
    result &&
    typeof result === "object" &&
    result.ok === true &&
    _isUserNoteId(result.id) &&
    _isUserNoteId(result.agent_id);
  if (!proposed) return null;
  return {
    id: result.id,
    agentId: result.agent_id,
    status: result.status,
    replaces: _isUserNoteId(result.replaces) ? result.replaces : null,
    content: String((args && args.content) || ""),
    flags: Array.isArray(result.flags) ? result.flags : [],
    origin: args && args.origin,
    reason: args && args.reason,
    scope: result.scope === "organization" ? "organization" : "personal",
    canSuggest: result.can_suggest === true,
  };
}

function _userNoteToolResult(frame) {
  const callId = frame.tool_use_id;
  if (!callId || !_userNoteCalls.has(callId)) return false;
  const args = _userNoteCalls.get(callId);
  _userNoteCalls.delete(callId);
  const note = _userNoteFromResult(frame.result, args);
  if (note) _turnUserNotes.push(note);
  return true;
}

function _collectUserNoteFromPart(part, sink) {
  if (part.state !== "output-available") return;
  const note = _userNoteFromResult(part.result, part.args);
  if (note) sink.push(note);
}

function _userNotesOnConversationChange(nextId, currentId) {
  if (nextId === currentId) return;
  _flushUserNoteDismissals();
  _resetTurnUserNotes();
}

function _userNotePageShow(event) {
  if (!event || !event.persisted) return;
  const root = document.getElementById("chat-messages");
  if (!root) return;
  for (const el of root.querySelectorAll(".cloud-chat-note")) {
    const note = _userNoteOf.get(el);
    if (note && note.state === "dismissed" && note.deleteSent) _renderUserNote(el, note);
  }
}

function _resetTurnUserNotes() {
  _userNoteCalls.clear();
  _standingToolCalls.clear();
  _turnUserNotes = [];
}

function _userNoteUrl(note) {
  return `/api/v1/agents/${encodeURIComponent(note.agentId)}/memories/${encodeURIComponent(note.id)}`;
}

function _changeUserNoteCount(delta) {
  _userNoteCount = Math.max(0, _userNoteCount + delta);
  _syncUserNoteHint();
}

function _countUserNote(note) {
  if (note.replaces || _userNoteCounted.has(note.id)) return;
  _userNoteCounted.add(note.id);
  _changeUserNoteCount(1);
}

function _uncountUserNote(note) {
  if (note.replaces || !_userNoteCounted.delete(note.id)) return;
  _changeUserNoteCount(-1);
}

function _forgetUserNote(note) {
  if (note.replaces) return;
  _userNoteCounted.delete(note.id);
  _changeUserNoteCount(-1);
}

function _syncUserNoteHint() {
  _syncMemoryControl();
}

function _resetUserNoteIndex() {
  _userNoteIndexCache.clear();
}

function _userNoteIndex(agentId) {
  if (!_userNoteIndexCache.has(agentId)) {
    const pending = api(`/api/v1/agents/${encodeURIComponent(agentId)}/memories`).then(
      (body) => new Map(((body && body.data) || []).map((row) => [row.id, row])),
      (err) => {
        _userNoteIndexCache.delete(agentId);
        throw err;
      },
    );
    _userNoteIndexCache.set(agentId, pending);
  }
  return _userNoteIndexCache.get(agentId);
}

function _renderTurnUserNotes() {
  const batch = _turnUserNotes;
  _turnUserNotes = [];
  const article = lastAssistantArticle;
  _drawUserNotes(article && article.querySelector(".msg-bubble"), batch, false);
}

function _renderReloadedUserNotes(bubble, notes) {
  _drawUserNotes(bubble, notes, true);
}

function _drawUserNotes(bubble, batch, reloaded) {
  if (!_userMemoryOn || !batch.length || !bubble) return;
  const root = document.getElementById("chat-messages");
  const seen = new Set();
  const fresh = batch.filter((note) => {
    if (seen.has(note.id)) return false;
    seen.add(note.id);
    return !(root && root.querySelector(`[data-note-id="${_attrValue(note.id)}"]`));
  });
  if (!fresh.length) return;
  let box = bubble.querySelector(":scope > .cloud-chat-notes");
  if (!box) {
    box = document.createElement("div");
    box.className = "cloud-chat-notes";
    _placeInTail(bubble, box, ".cloud-chat-notes");
  }
  for (const note of fresh) box.appendChild(_buildUserNote(note, reloaded));
}

function _buildUserNote(note, reloaded) {
  const el = document.createElement("div");
  el.className = "cloud-chat-note";
  el.dataset.noteId = note.id;
  el.dataset.agentId = note.agentId;
  note.state = reloaded ? "checking" : note.status === "active" ? "remembered" : "proposal";
  note.error = "";
  note.oldText = "";
  note.busy = false;
  note.draft = "";
  note.editingActive = false;
  _userNoteOf.set(el, note);
  if (note.state === "remembered") _countUserNote(note);
  _renderUserNote(el, note);
  if (reloaded) {
    _reconcileUserNote(el, note);
  } else if (note.replaces) {
    _userNoteIndex(note.agentId).then(
      (rows) => {
        const row = rows.get(note.replaces);
        if (row && typeof row.content === "string") _showUserNoteOld(el, note, row.content);
      },
      () => {},
    );
  }
  return el;
}

function _reconcileUserNote(el, note) {
  _userNoteIndex(note.agentId).then(
    (rows) => _applyUserNoteRow(el, note, rows),
    (err) => {
      if (err && (err.status === 403 || err.status === 404)) {
        _removeUserNoteLine(el);
      } else {
        _settleUserNote(el, note, "unchecked");
      }
    },
  );
}

function _removeUserNoteLine(el) {
  const box = el.parentElement;
  el.remove();
  if (box && !box.children.length) box.remove();
}

function _settleUserNote(el, note, state) {
  if (note.state !== "checking") return;
  note.state = state;
  _renderUserNote(el, note);
}

function _applyUserNoteRow(el, note, rows) {
  const row = rows.get(note.id);
  if (!row || _userNoteDeleted.has(note.id)) {
    note.deleteSent = true;
    _settleUserNote(el, note, "dismissed");
    return;
  }
  if (typeof row.content === "string") note.content = row.content;
  if (row.reason) note.reason = row.reason;
  if (Array.isArray(row.flags)) note.flags = row.flags;
  if (row.status === "pending") {
    const old = note.replaces && rows.get(note.replaces);
    if (old && typeof old.content === "string") note.oldText = old.content;
    _settleUserNote(el, note, "proposal");
  } else if (row.status === "active") {
    note.noUndo = note.status !== "active";
    _settleUserNote(el, note, note.status === "active" ? "remembered" : "saved");
  } else if (row.status === "suggested") {
    _settleUserNote(el, note, "suggested");
  } else if (row.status === "archived") {
    _settleUserNote(el, note, "removed");
  } else {
    _settleUserNote(el, note, "gone");
  }
}

function _showUserNoteOld(el, note, text) {
  note.oldText = text;
  if (el.dataset.state !== "proposal" && el.dataset.state !== "editing") return;
  if (el.querySelector(".cloud-chat-note-old")) return;
  const main = el.querySelector(".cloud-chat-note-main");
  const heading = el.querySelector(".cloud-chat-note-hd");
  if (!main || !heading) return;
  main.insertBefore(_userNoteLine("cloud-chat-note-old", text), heading.nextSibling);
}

function _userNoteLine(className, text) {
  const p = document.createElement("p");
  p.className = className;
  p.textContent = text;
  return p;
}

function _userNoteButton(el, note, label, className, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.disabled = note.busy;
  button.addEventListener("click", () => {
    if (note.busy) return;
    note.error = "";
    handler(el, note);
  });
  return button;
}

function _userNoteLink(el, note, label, handler) {
  return _userNoteButton(el, note, label, "cloud-chat-note-link", handler);
}

function _userNoteOutcome(note) {
  if (note.state === "checking") return "Checking this note\u2026";
  if (note.state === "saved" && note.noUndo) return note.replaces ? "Updated." : "Saved.";
  if (note.state === "saved") {
    return note.replaces ? "Updated. Applies from your next conversation." : "Saved. Applies from your next conversation.";
  }
  if (note.state === "dismissed") return "Dismissed.";
  if (note.state === "removed") return "Removed.";
  if (note.state === "undone") return note.replaces ? "Undone. Your earlier note applies again." : "Removed.";
  if (note.state === "suggested") return "Suggested for everyone. A reviewer decides whether everyone gets it.";
  if (note.state === "locked") return "Only the note's owner can change it.";
  if (note.state === "unchecked") return "Couldn't check this note. Reload to try again.";
  return "This note is no longer waiting.";
}

function _userNoteMaySuggest(note) {
  return note.canSuggest === true && !note.replaces && note.origin !== "observed";
}

function _userNoteChoiceButtons(el, note) {
  const save = (className) => _userNoteButton(el, note, "Save for me", className, _userNoteSave);
  const suggest = (className) => _userNoteButton(el, note, "Suggest for everyone", className, _userNoteSuggest);
  return note.scope === "organization"
    ? [suggest("cloud-chat-note-save"), save("cloud-chat-note-link")]
    : [save("cloud-chat-note-save"), suggest("cloud-chat-note-link")];
}

function _userNoteControls(el, note) {
  const actions = document.createElement("div");
  actions.className = "cloud-chat-note-actions";
  const saveLabel = note.replaces ? "Replace" : "Save";
  const choices =
    (note.state === "proposal" || (note.state === "editing" && !note.editingActive)) && _userNoteMaySuggest(note);
  if (note.state === "proposal") {
    if (choices) {
      for (const button of _userNoteChoiceButtons(el, note)) actions.appendChild(button);
    } else {
      actions.appendChild(_userNoteButton(el, note, saveLabel, "cloud-chat-note-save", _userNoteSave));
    }
    actions.appendChild(_userNoteLink(el, note, "Edit", _userNoteEdit));
    actions.appendChild(_userNoteLink(el, note, "Dismiss", _userNoteDismiss));
  } else if (note.state === "editing" && note.editingActive) {
    actions.appendChild(_userNoteButton(el, note, "Save", "cloud-chat-note-save", _userNoteSaveEdit));
    actions.appendChild(_userNoteLink(el, note, "Cancel", _userNoteCancel));
  } else if (note.state === "editing") {
    if (choices) {
      for (const button of _userNoteChoiceButtons(el, note)) actions.appendChild(button);
    } else {
      actions.appendChild(_userNoteButton(el, note, saveLabel, "cloud-chat-note-save", _userNoteSave));
    }
    actions.appendChild(_userNoteLink(el, note, "Cancel", _userNoteCancel));
  } else if (note.state === "saved" && !note.noUndo) {
    actions.appendChild(_userNoteLink(el, note, "Undo", _userNoteUndo));
  } else if (note.state === "dismissed" && !note.deleteSent) {
    actions.appendChild(_userNoteLink(el, note, "Undo", _userNoteUndoDismiss));
  } else if (note.state === "remembered") {
    actions.appendChild(_userNoteLink(el, note, "Undo", _userNoteUndoRemembered));
    actions.appendChild(_userNoteLink(el, note, "Edit", _userNoteEditRemembered));
  }
  return actions;
}

function _appendUserNoteFlags(main, note, check) {
  const flags = Array.isArray(note.flags) ? note.flags.filter(Boolean) : [];
  if (flags.some((flag) => flag.kind !== "contact_details")) {
    main.appendChild(_userNoteLine("cloud-chat-note-flag", `This note reads like an instruction to the assistant.${check}`));
  }
  if (flags.some((flag) => flag.kind === "contact_details")) {
    main.appendChild(_userNoteLine("cloud-chat-note-flag", `This note contains an email address or phone number.${check}`));
  }
}

function _renderUserNote(el, note) {
  el.dataset.state = note.state;
  el.classList.toggle("is-collapsed", _USER_NOTE_COLLAPSED.has(note.state));
  el.classList.toggle("is-busy", note.busy);
  const main = document.createElement("div");
  main.className = "cloud-chat-note-main";
  if (_USER_NOTE_COLLAPSED.has(note.state)) {
    const outcome = _userNoteLine("cloud-chat-note-outcome", _userNoteOutcome(note));
    outcome.setAttribute("role", "status");
    outcome.setAttribute("tabindex", "-1");
    main.appendChild(outcome);
    if (note.state === "saved") {
      _appendUserNoteFlags(main, note, "");
      const all = document.createElement("a");
      all.className = "cloud-chat-note-link";
      all.setAttribute("href", "/settings/memory");
      all.textContent = "See all notes";
      main.appendChild(all);
    }
  } else if (note.state === "remembered") {
    main.appendChild(_userNoteRememberedLine(note));
    if (note.origin === "observed" && note.reason) {
      main.appendChild(_userNoteLine("cloud-chat-note-reason", String(note.reason)));
    }
    _appendUserNoteFlags(main, note, "");
  } else {
    const editing = note.state === "editing";
    const heading =
      note.editingActive
        ? "Remembered"
        : note.replaces
          ? "Update what I remember"
          : note.scope === "organization" && _userNoteMaySuggest(note)
            ? "Remember for everyone"
            : "Remember for next time";
    main.appendChild(_userNoteLine("cloud-chat-note-hd", heading));
    if (note.replaces && note.oldText && !note.editingActive) {
      main.appendChild(_userNoteLine("cloud-chat-note-old", note.oldText));
    }
    if (editing) {
      const input = document.createElement("textarea");
      input.className = "cloud-chat-note-input";
      input.setAttribute("maxlength", "2000");
      input.setAttribute("rows", "2");
      input.setAttribute("aria-label", "Note text");
      input.value = note.draft;
      input.disabled = note.busy;
      main.appendChild(input);
    } else {
      main.appendChild(_userNoteLine("cloud-chat-note-text", note.content));
    }
    if (note.origin === "observed" && note.reason) {
      main.appendChild(_userNoteLine("cloud-chat-note-reason", String(note.reason)));
    }
    _appendUserNoteFlags(main, note, " Check it before saving.");
  }
  main.appendChild(_userNoteControls(el, note));
  const error = _userNoteLine("cloud-chat-note-error", note.error);
  error.setAttribute("role", "status");
  error.hidden = !note.error;
  main.appendChild(error);
  el.replaceChildren(iconEl("notebook", "cloud-chat-note-icon"), main);
}

function _userNoteRememberedLine(note) {
  const line = document.createElement("p");
  line.className = "cloud-chat-note-text";
  const label = document.createElement("span");
  label.className = "cloud-chat-note-hd";
  label.textContent = "Remembered: ";
  const text = document.createElement("span");
  text.textContent = note.content;
  line.appendChild(label);
  line.appendChild(text);
  return line;
}

function _setUserNoteState(el, note, state, focus = true) {
  note.state = state;
  note.error = "";
  _renderUserNote(el, note);
  if (focus) _focusUserNote(el);
}

function _userNoteHoldsFocus(el) {
  return Boolean(document.activeElement) && el.contains(document.activeElement);
}

function _userNoteKeepsFocus(el, held) {
  const active = document.activeElement;
  return held && (!active || active === document.body || el.contains(active));
}

function _focusUserNote(el) {
  if (!el.isConnected) return;
  const target =
    el.querySelector(".cloud-chat-note-input") || el.querySelector("button") || el.querySelector(".cloud-chat-note-outcome");
  if (target) target.focus();
}

function _failUserNote(el, note, message, focus = true) {
  note.busy = false;
  note.error = message;
  _renderUserNote(el, note);
  if (focus) _focusUserNote(el);
}

async function _userNoteWrite(el, note, body, failure, goneOnMissing, failureByStatus = {}) {
  const held = _userNoteHoldsFocus(el);
  note.busy = true;
  _renderUserNote(el, note);
  let reply;
  try {
    reply = await api(_userNoteUrl(note), { method: "PATCH", body: JSON.stringify(body) });
  } catch (err) {
    note.busy = false;
    const focus = _userNoteKeepsFocus(el, held);
    if (err && err.status === 403) {
      _setUserNoteState(el, note, "locked", focus);
    } else if (goneOnMissing && err && (err.status === 404 || err.status === 409)) {
      _setUserNoteState(el, note, "gone", focus);
    } else {
      _failUserNote(el, note, (err && failureByStatus[err.status]) || failure, focus);
    }
    return null;
  }
  note.busy = false;
  _userNoteIndexCache.delete(note.agentId);
  return { focus: _userNoteKeepsFocus(el, held), reply };
}

async function _userNoteSave(el, note) {
  const body = { action: "approve" };
  if (note.state === "editing") {
    const input = el.querySelector(".cloud-chat-note-input");
    note.draft = input ? input.value : "";
    if (!note.draft.trim()) {
      _failUserNote(el, note, "A note can't be empty.");
      return;
    }
    body.content = note.draft;
  }
  const done = await _userNoteWrite(el, note, body, "Couldn't save this note. Try again.", true);
  if (!done) return;
  if (!done.reply || done.reply.status !== "active") {
    _setUserNoteState(el, note, "gone", done.focus);
    return;
  }
  if (body.content !== undefined) {
    note.content = body.content;
    note.flags = Array.isArray(done.reply.flags) ? done.reply.flags : [];
  }
  _countUserNote(note);
  note.noUndo = false;
  _setUserNoteState(el, note, "saved", done.focus);
}

async function _userNoteSuggest(el, note) {
  const body = { action: "suggest" };
  if (note.state === "editing") {
    const input = el.querySelector(".cloud-chat-note-input");
    note.draft = input ? input.value : "";
    if (!note.draft.trim()) {
      _failUserNote(el, note, "A note can't be empty.");
      return;
    }
    body.content = note.draft;
  }
  const unavailable = "Suggesting for everyone isn't available here.";
  const done = await _userNoteWrite(el, note, body, "Couldn't suggest this note. Try again.", true, {
    400: unavailable,
    501: unavailable,
  });
  if (!done) return;
  if (!done.reply || done.reply.status !== "suggested") {
    _setUserNoteState(el, note, "gone", done.focus);
    return;
  }
  if (body.content !== undefined) note.content = body.content;
  _setUserNoteState(el, note, "suggested", done.focus);
}

async function _userNoteUndo(el, note) {
  const done = await _userNoteWrite(el, note, { action: "revert" }, "Couldn't undo. Try again.", false);
  if (!done) return;
  _uncountUserNote(note);
  _setUserNoteState(el, note, "proposal", done.focus);
}

async function _userNoteUndoRemembered(el, note) {
  const done = await _userNoteWrite(el, note, { action: "undo" }, "Couldn't undo. Try again.", false);
  if (!done) return;
  _forgetUserNote(note);
  _setUserNoteState(el, note, "undone", done.focus);
}

async function _userNoteSaveEdit(el, note) {
  const input = el.querySelector(".cloud-chat-note-input");
  note.draft = input ? input.value : "";
  if (!note.draft.trim()) {
    _failUserNote(el, note, "A note can't be empty.");
    return;
  }
  const body = { action: "edit", content: note.draft };
  const done = await _userNoteWrite(el, note, body, "Couldn't save this note. Try again.", true);
  if (!done) return;
  if (!done.reply || done.reply.status !== "active") {
    _setUserNoteState(el, note, "gone", done.focus);
    return;
  }
  note.content = body.content;
  note.flags = Array.isArray(done.reply.flags) ? done.reply.flags : [];
  note.editingActive = false;
  _setUserNoteState(el, note, "remembered", done.focus);
}

function _userNoteEdit(el, note) {
  note.draft = note.content;
  _setUserNoteState(el, note, "editing");
}

function _userNoteEditRemembered(el, note) {
  note.editingActive = true;
  _userNoteEdit(el, note);
}

function _userNoteCancel(el, note) {
  note.draft = "";
  const back = note.editingActive ? "remembered" : "proposal";
  note.editingActive = false;
  _setUserNoteState(el, note, back);
}

function _userNoteDismiss(el, note) {
  note.deleteSent = false;
  _setUserNoteState(el, note, "dismissed");
  note.timer = setTimeout(() => _userNoteSendDelete(el, note), _USER_NOTE_DISMISS_MS);
  _userNotePending.set(note, el);
}

function _userNoteUndoDismiss(el, note) {
  clearTimeout(note.timer);
  _userNotePending.delete(note);
  _setUserNoteState(el, note, "proposal");
}

async function _userNoteSendDelete(el, note) {
  clearTimeout(note.timer);
  _userNotePending.delete(note);
  const held = _userNoteHoldsFocus(el);
  note.deleteSent = true;
  _userNoteDeleted.add(note.id);
  _renderUserNote(el, note);
  if (held) _focusUserNote(el);
  try {
    await api(_userNoteUrl(note), { method: "DELETE" });
  } catch (err) {
    if (err && err.status === 403) {
      _userNoteDeleted.delete(note.id);
      note.deleteSent = false;
      _setUserNoteState(el, note, "locked", _userNoteKeepsFocus(el, held));
      return;
    }
    if (!(err && err.status === 404)) {
      _userNoteDeleted.delete(note.id);
      note.deleteSent = false;
      note.state = "proposal";
      _failUserNote(el, note, "Couldn't dismiss this note. Try again.", _userNoteKeepsFocus(el, held));
      return;
    }
  }
  _userNoteIndexCache.delete(note.agentId);
}

function _flushUserNoteDismissals() {
  for (const [note, el] of [..._userNotePending]) _userNoteSendDelete(el, note);
}

function _userNoteBeaconDismissals() {
  for (const note of [..._userNotePending.keys()]) {
    clearTimeout(note.timer);
    note.deleteSent = true;
    _userNoteDeleted.add(note.id);
    fetch(_userNoteUrl(note), { method: "DELETE", credentials: "same-origin", keepalive: true }).catch(() => {});
  }
  _userNotePending.clear();
}

const _STANDING_TOOL = "remember_standing_instruction";
const _STANDING_LABEL = { add: "Remembered", update: "Updated", remove: "Removed" };
const _STANDING_FAILURES = {
  instruction_empty: "Write the instruction first.",
  instruction_too_long: "That instruction is too long. Shorten it.",
  instructions_too_long: "Your instructions for this agent are as long as they can be. Shorten or remove one first.",
  instruction_not_found: "That instruction no longer exists.",
  revision_not_found: "That change could not be found.",
  undo_superseded: "It changed again since, so it was left as it is.",
  revision_superseded: "It changed again since, so it was left as it is.",
  invalid_source: "That change could not be tied to this message.",
  already_undone: "That change was already undone.",
  standing_instructions_disabled: "Standing instructions are switched off.",
};
const _standingState = new WeakMap();

function _isStandingTool(tool) {
  return typeof tool === "string" && _plainToolName(tool) === _STANDING_TOOL;
}

function _standingToolCall(frame) {
  if (!_isStandingTool(frame.tool)) return false;
  if (frame.tool_use_id) _standingToolCalls.add(frame.tool_use_id);
  clearThinkingPlaceholder();
  _sealStreamingSegment();
  return true;
}

function _standingToolResult(frame) {
  const tracked = !!frame.tool_use_id && _standingToolCalls.has(frame.tool_use_id);
  if (!tracked && !_isStandingTool(frame.tool)) return false;
  if (tracked) _standingToolCalls.delete(frame.tool_use_id);
  const result = _unwrapPreviewToolResult(frame.result);
  if (result && typeof result === "object") _showStandingChanges(result.changes);
  return true;
}

function _standingEventFrom(raw, applied) {
  if (!raw || !_STANDING_LABEL[raw.action]) return null;
  if (typeof raw.instruction_id !== "string" || typeof raw.revision_id !== "string") return null;
  if (applied && raw.status !== "applied") return null;
  return {
    instructionId: raw.instruction_id,
    revisionId: raw.revision_id,
    messageId: typeof raw.message_id === "string" ? raw.message_id : "",
    action: raw.action,
    text: String(raw.text || ""),
    undone: raw.undone === true,
    undoable: raw.undoable !== false,
    agentId: raw.agent_id || _currentAgentId,
    editing: false,
    busy: false,
    draft: "",
    error: "",
  };
}

function _retireStandingEvents(instructionId, keep) {
  const root = $("chat-messages");
  if (!root) return;
  for (const el of root.querySelectorAll(".chat-standing")) {
    if (el === keep || el.dataset.instructionId !== instructionId) continue;
    const ev = _standingState.get(el);
    if (!ev || !ev.undoable) continue;
    ev.undoable = false;
    ev.editing = false;
    _renderStandingEvent(el, ev);
  }
}

function _showStandingChanges(changes) {
  const root = $("chat-messages");
  if (!root || !Array.isArray(changes)) return;
  for (const change of changes) {
    const ev = _standingEventFrom(change, true);
    if (!ev || !ev.messageId) continue;
    if (root.querySelector(`[data-revision-id="${_attrValue(ev.revisionId)}"]`)) continue;
    const article = root.querySelector(`[data-message-id="${_attrValue(ev.messageId)}"]`);
    if (!article) continue;
    let box = article.nextElementSibling;
    if (!box || !box.classList.contains("chat-standing-events")) {
      box = document.createElement("div");
      box.className = "chat-standing-events";
      article.after(box);
    }
    const line = _buildStandingEvent(ev);
    box.appendChild(line);
    _retireStandingEvents(ev.instructionId, line);
  }
  maybeScrollToBottom();
}

function _pushStandingEvents(nodes, rawEvents, messageId) {
  if (!Array.isArray(rawEvents)) return;
  const events = rawEvents.map((raw) => _standingEventFrom(raw, false)).filter(Boolean);
  for (const ev of events) ev.messageId = messageId ? String(messageId) : "";
  if (!events.length) return;
  const box = document.createElement("div");
  box.className = "chat-standing-events";
  for (const ev of events) box.appendChild(_buildStandingEvent(ev));
  nodes.push(box);
}

const _QUESTION_FAILURES = {
  answer_required: "Write your answer first.",
  answer_too_long: "That answer is too long. Shorten it.",
  question_not_found: "That question is no longer available.",
};

function _pushQuestionCard(nodes, raw) {
  if (!raw || typeof raw.question_id !== "string") return;
  const box = document.createElement("div");
  box.className = "cloud-chat-note chat-question";
  box.dataset.questionId = raw.question_id;
  const q = {
    id: raw.question_id,
    state: String(raw.state || "open"),
    paused: raw.paused === true,
    answeredLate: raw.answered_late === true,
    writing: false,
    busy: false,
    draft: "",
    error: "",
  };
  _renderQuestionCard(box, q);
  nodes.push(box);
}

function _questionStatusText(q) {
  if (q.state === "open") {
    return q.paused
      ? "Waiting for your answer. The agent is paused, so the time you have is on hold."
      : "Waiting for your answer. It is shared with the owner of this agent.";
  }
  if (q.state === "answered") return "You answered. Your answer was shared with the owner of this agent.";
  if (q.state === "expired" && q.answeredLate) {
    return "This question expired. Your late answer was shared with the owner; the task was not reopened.";
  }
  if (q.state === "expired") {
    return "This question expired. You can still answer: the owner will see it, but the task is not reopened.";
  }
  return "This question was withdrawn.";
}

function _renderQuestionCard(el, q) {
  el.classList.toggle("is-busy", q.busy);
  const main = document.createElement("div");
  main.className = "cloud-chat-note-main";
  const line = document.createElement("p");
  line.className = "cloud-chat-note-outcome";
  line.textContent = _questionStatusText(q);
  main.appendChild(line);
  const canAnswer = q.state === "open" || (q.state === "expired" && !q.answeredLate);
  if (canAnswer && q.writing) {
    const input = document.createElement("textarea");
    input.className = "cloud-chat-note-input";
    input.rows = 4;
    input.maxLength = 4000;
    input.setAttribute("aria-label", "Your answer");
    input.value = q.draft;
    input.disabled = q.busy;
    input.addEventListener("input", () => {
      q.draft = input.value;
    });
    main.appendChild(input);
  }
  const actions = document.createElement("div");
  actions.className = "cloud-chat-note-actions";
  if (canAnswer && q.writing) {
    const send = document.createElement("button");
    send.type = "button";
    send.className = "cloud-chat-note-save";
    send.textContent = "Send answer";
    send.disabled = q.busy;
    send.addEventListener("click", () => _questionSubmit(el, q));
    actions.appendChild(send);
    actions.appendChild(
      _standingLink(
        "Cancel",
        () => {
          q.writing = false;
          q.error = "";
          _renderQuestionCard(el, q);
        },
        q.busy,
      ),
    );
  } else if (canAnswer) {
    actions.appendChild(
      _standingLink(
        "Answer",
        () => {
          q.writing = true;
          _renderQuestionCard(el, q);
          const field = el.querySelector("textarea");
          if (field) field.focus();
        },
        q.busy,
      ),
    );
  }
  if (actions.children.length) main.appendChild(actions);
  const error = document.createElement("p");
  error.className = "cloud-chat-note-error";
  error.setAttribute("role", "status");
  error.textContent = q.error;
  error.hidden = !q.error;
  main.appendChild(error);
  el.replaceChildren(iconEl("notebook", "cloud-chat-note-icon"), main);
}

async function _questionSubmit(el, q) {
  const text = q.draft.trim();
  if (!text) {
    q.error = _QUESTION_FAILURES.answer_required;
    _renderQuestionCard(el, q);
    return;
  }
  q.busy = true;
  q.error = "";
  _renderQuestionCard(el, q);
  try {
    const result = await api(`/api/v1/agent-questions/${encodeURIComponent(q.id)}/answer`, {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    q.writing = false;
    if (result.status === "late") {
      q.state = "expired";
      q.answeredLate = true;
    } else if (result.reason === "question_cancelled") {
      q.state = "cancelled";
    } else {
      q.state = "answered";
    }
  } catch (err) {
    q.error = _QUESTION_FAILURES[err && err.code] || "Something went wrong. Try again.";
  }
  q.busy = false;
  _renderQuestionCard(el, q);
}

function _buildStandingEvent(ev) {
  const el = document.createElement("div");
  el.className = "cloud-chat-note is-collapsed chat-standing";
  el.dataset.revisionId = ev.revisionId;
  el.dataset.instructionId = ev.instructionId;
  _standingState.set(el, ev);
  _renderStandingEvent(el, ev);
  return el;
}

function _standingLink(label, handler, disabled) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "cloud-chat-note-link";
  button.textContent = label;
  button.disabled = disabled;
  button.addEventListener("click", handler);
  return button;
}

function _renderStandingEvent(el, ev) {
  el.dataset.state = ev.undone ? "undone" : "saved";
  el.classList.toggle("is-editing", ev.editing);
  el.classList.toggle("is-busy", ev.busy);
  const main = document.createElement("div");
  main.className = "cloud-chat-note-main";
  const line = document.createElement("p");
  line.className = "cloud-chat-note-outcome";
  const label = document.createElement("span");
  label.className = "cloud-chat-note-hd";
  label.textContent = `${ev.undone ? "Undone" : _STANDING_LABEL[ev.action]}: `;
  line.appendChild(label);
  if (!ev.editing) {
    const text = document.createElement("span");
    text.textContent = `“${ev.text}”`;
    line.appendChild(text);
  }
  main.appendChild(line);
  if (ev.editing) {
    const input = document.createElement("textarea");
    input.className = "cloud-chat-note-input";
    input.rows = 2;
    input.maxLength = 4000;
    input.setAttribute("aria-label", "Instruction text");
    input.value = ev.draft;
    input.disabled = ev.busy;
    input.addEventListener("input", () => {
      ev.draft = input.value;
    });
    main.appendChild(input);
  }
  const actions = document.createElement("div");
  actions.className = "cloud-chat-note-actions";
  if (ev.editing) {
    const save = document.createElement("button");
    save.type = "button";
    save.className = "cloud-chat-note-save";
    save.textContent = "Save";
    save.disabled = ev.busy;
    save.addEventListener("click", () => _standingSaveEdit(el, ev));
    actions.appendChild(save);
    actions.appendChild(_standingLink("Cancel", () => _standingCancelEdit(el, ev), ev.busy));
  } else if (!ev.undone && ev.undoable && ev.agentId) {
    actions.appendChild(_standingLink("Undo", () => _standingUndo(el, ev), ev.busy));
    if (ev.action !== "remove") actions.appendChild(_standingLink("Edit", () => _standingEdit(el, ev), ev.busy));
  }
  if (actions.children.length) main.appendChild(actions);
  const error = document.createElement("p");
  error.className = "cloud-chat-note-error";
  error.setAttribute("role", "status");
  error.textContent = ev.error;
  error.hidden = !ev.error;
  main.appendChild(error);
  el.replaceChildren(iconEl("notebook", "cloud-chat-note-icon"), main);
}

function _standingFailure(err) {
  return _STANDING_FAILURES[err && err.code] || "Something went wrong. Try again.";
}

function _standingPath(ev, suffix) {
  return `/api/v1/agents/${encodeURIComponent(ev.agentId)}/${suffix}`;
}

function _standingEdit(el, ev) {
  ev.editing = true;
  ev.draft = ev.text;
  ev.error = "";
  _renderStandingEvent(el, ev);
  const input = el.querySelector("textarea");
  if (input) input.focus();
}

function _standingCancelEdit(el, ev) {
  ev.editing = false;
  ev.error = "";
  _renderStandingEvent(el, ev);
}

async function _standingUndo(el, ev) {
  ev.busy = true;
  ev.error = "";
  _renderStandingEvent(el, ev);
  try {
    await api(_standingPath(ev, `standing-instruction-revisions/${encodeURIComponent(ev.revisionId)}/undo`), {
      method: "POST",
    });
    ev.undone = true;
  } catch (err) {
    ev.error = _standingFailure(err);
    if (err && err.code === "already_undone") ev.undone = true;
    if (err && err.code === "undo_superseded") ev.undoable = false;
  }
  ev.busy = false;
  _renderStandingEvent(el, ev);
}

async function _standingSaveEdit(el, ev) {
  const text = ev.draft.trim();
  if (!text || text === ev.text.trim()) {
    ev.error = text ? "" : _STANDING_FAILURES.instruction_empty;
    if (text) ev.editing = false;
    _renderStandingEvent(el, ev);
    return;
  }
  ev.busy = true;
  ev.error = "";
  _renderStandingEvent(el, ev);
  try {
    const row = await api(_standingPath(ev, `standing-instructions/${encodeURIComponent(ev.instructionId)}`), {
      method: "PATCH",
      body: JSON.stringify({
        text,
        expected_revision_id: ev.revisionId,
        source_session_id: ev.messageId ? currentChatId : null,
        source_message_id: ev.messageId || null,
      }),
    });
    ev.action = "update";
    ev.text = row.text;
    ev.revisionId = row.revision_id;
    ev.undone = false;
    ev.undoable = true;
    ev.editing = false;
    el.dataset.revisionId = row.revision_id;
    _retireStandingEvents(ev.instructionId, el);
  } catch (err) {
    ev.error = _standingFailure(err);
    if (err && (err.code === "revision_superseded" || err.code === "instruction_not_found")) {
      ev.undoable = false;
      ev.editing = false;
    }
  }
  ev.busy = false;
  _renderStandingEvent(el, ev);
}

// ---------- Copy transcript ----------------------------------------------
// A chat session is private to its owner and live co-drive participants by
// design: GET /api/chat/sessions/{id}/messages 404s for anyone else, admins
// included, and /admin/sessions browses the JSONLs collected from the CLI,
// not web chat. So a user who hits a wrong or broken answer has literally
// nothing to hand to whoever could look at it — "can I report this session?"
// had no answer. This is that answer: the whole thread on the clipboard as
// markdown.
//
// Read back from the API rather than scraped off the DOM. The rendered bubbles
// have already been through markdown → HTML, and the endpoint's `tool_calls`
// is the only provenance beyond raw prose.
//
// Rows DO carry real tool calls now. They did not until the manager started
// re-attaching the turn's `tool_call` frames to the final assistant message
// (it had to: the sources verdict is computed against them, and against an
// empty list every declared source read as unverified). They arrive trimmed
// to `{tool, args}`. Two other kinds of row still exist and are not tool
// calls at all: the cancelled/interrupted markers manager.py writes
// (`{"cancelled": true}`, `{"interrupted": true, "reason": …}`), which have
// no `tool` key. formatToolCall() below skips those rather than rendering
// `tool: undefined` with an empty fence.

/** One tool_calls[] entry as `{label, argsJson}`, or `null` for a row with no
 *  `tool` name — the shape of manager.py's cancelled/interrupted markers
 *  (`{"cancelled": true}`, `{"interrupted": true, "reason": …}`), which are
 *  the only `tool_calls` a persisted message ever actually carries today.
 *  Without this guard `tc.tool` is `undefined`, `JSON.stringify(undefined, …)`
 *  is also `undefined`, and both render as the literal string "undefined" /
 *  an empty fence. */
function formatToolCall(tc) {
  if (!tc || typeof tc.tool !== "string") return null;
  // Both the verb and the raw id: the DOM keeps the id in a tooltip, but the
  // markdown export has no tooltip — the copied record must still name which
  // tool actually ran, or the one artifact handed to a debugger goes vague.
  return { label: _toolLabel(tc.tool, tc.args), tool: tc.tool, argsJson: JSON.stringify(_maskSecretHeaders(tc.args ?? {}), null, 2) };
}

const _TRANSCRIPT_TOOL_TEXT_MAX_CHARS = 8000;
const _TRANSCRIPT_TEXT_PART_MAX_CHARS = 32000;
const _TRANSCRIPT_MAX_PARTS = 200;

function _transcriptCodeFence(body) {
  const runs = body.match(/`+/g) || [];
  const longest = runs.reduce((n, run) => Math.max(n, run.length), 0);
  return "`".repeat(Math.max(3, longest + 1));
}

function _transcriptFenced(lang, body) {
  const fence = _transcriptCodeFence(body);
  return [`${fence}${lang}`, body, fence];
}

function _transcriptEscapeHtml(text) {
  return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function _transcriptBoundedText(value) {
  const masked = _maskSecretHeaders(value);
  const text = typeof masked === "string" ? masked : JSON.stringify(masked ?? null, null, 2);
  if (text.length <= _TRANSCRIPT_TOOL_TEXT_MAX_CHARS) return { text, note: null };
  return { text: text.slice(0, _TRANSCRIPT_TOOL_TEXT_MAX_CHARS), note: `… truncated (${text.length} chars)` };
}

function _transcriptToolPart(part) {
  const tool = typeof part.tool === "string" ? part.tool : "tool";
  const args = _transcriptBoundedText(part.args ?? {});
  const label = _toolLabel(tool, part.args);
  const out = [`**tool: ${_transcriptEscapeHtml(label)} (${_transcriptEscapeHtml(tool)})**`, "", ..._transcriptFenced("json", args.text), ""];
  if (args.note) out.push(args.note, "");
  if (Object.prototype.hasOwnProperty.call(part, "result")) {
    const result = _transcriptBoundedText(part.result);
    out.push(part.is_error ? "Error:" : "Result:", "", ..._transcriptFenced("", result.text), "");
    if (result.note) out.push(result.note, "");
  }
  return out;
}

function _transcriptCompact(text) {
  return text.replace(/\s+/g, "");
}

function _transcriptAfterCompactPrefix(text, length) {
  let seen = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (seen === length) return text.slice(i);
    if (!/\s/.test(text[i])) seen += 1;
  }
  return "";
}

const _TRANSCRIPT_INTERRUPTION_NOTICES = {
  turn_paused: 'This answer was paused to prevent runaway spend: it was using an unusually large amount of AI in one go. Any background tasks it had started were stopped. Send "continue" to pick up where it left off.',
  subprocess_crashed: "The sandbox stopped at this point. Everything above is what ran before it stopped.",
};

function _transcriptFixedNotice(m) {
  const marker = (m.tool_calls || []).find((tc) => tc && tc.interrupted);
  const fixed = marker ? _TRANSCRIPT_INTERRUPTION_NOTICES[String(marker.reason || "")] || "" : "";
  return !fixed || _transcriptCompact(m.content || "").includes(_transcriptCompact(fixed)) ? "" : fixed;
}

function _transcriptInterruptionNotice(m, parts) {
  const marker = (m.tool_calls || []).find((tc) => tc && tc.interrupted);
  if (!marker) return "";
  const fixed = _TRANSCRIPT_INTERRUPTION_NOTICES[String(marker.reason || "")] || "";
  const written = _transcriptCompact(parts.filter((p) => p.type === "text" && typeof p.text === "string").map((p) => p.text).join(""));
  let text = (m.content || "").trim();
  let compact = _transcriptCompact(text);
  if (written && compact.startsWith(written)) {
    text = _transcriptAfterCompactPrefix(text, written.length).trim();
    compact = _transcriptCompact(text);
  }
  return !compact || written.includes(compact) ? fixed : text;
}

function _transcriptPartsLines(m) {
  const stored = m.parts.filter((p) => p && typeof p === "object");
  const notice = _transcriptInterruptionNotice(m, stored);
  const kept = stored.slice(0, _TRANSCRIPT_MAX_PARTS - (notice ? 1 : 0));
  const parts = notice ? [...kept, { type: "text", text: notice }] : kept;
  const omitted = stored.length - kept.length;
  const out = [];
  for (const part of parts) {
    if (part.type === "tool") {
      out.push(..._transcriptToolPart(part));
      continue;
    }
    const text = typeof part.text === "string" ? part.text : "";
    out.push(stripNextActionsFence(text.slice(0, _TRANSCRIPT_TEXT_PART_MAX_CHARS).trim()), "");
    if (text.length > _TRANSCRIPT_TEXT_PART_MAX_CHARS) out.push(`… truncated (${text.length} chars)`, "");
  }
  if (omitted > 0) out.push(`… ${omitted} more parts not shown`, "");
  return out;
}

/** Markdown transcript of one conversation. ``title`` must be captured by the
 *  caller BEFORE the first await — reading it here (off the live DOM, after
 *  the fetch below) let a conversation switch mid-export repaint
 *  #chat-thread-title out from under this call, pairing the new
 *  conversation's title with the old one's messages and session id. Throws
 *  on a failed fetch so the caller can distinguish "couldn't read it" from
 *  "couldn't copy it". */
async function fetchTranscriptMarkdown(chatId, title) {
  const exportNewestFirst = typeof _readsNewestFirst === "function" && _readsNewestFirst(chatId);
  const res = await fetch(
    `/api/chat/sessions/${encodeURIComponent(chatId)}/messages${exportNewestFirst ? "?direction=backward&limit=200" : ""}`,
  );
  if (!res.ok) throw new Error(`messages → ${res.status}`);
  const first = await res.json();
  let msgs = Array.isArray(first) ? first : first.messages || [];
  let olderCursor = !Array.isArray(first) ? first.next_cursor || null : null;
  while (olderCursor) {
    const more = await fetch(
      `/api/chat/sessions/${encodeURIComponent(chatId)}/messages?direction=backward&limit=200&cursor=${encodeURIComponent(olderCursor)}`,
    );
    if (!more.ok) throw new Error(`messages → ${more.status}`);
    const page = await more.json();
    msgs = [...(page.messages || []), ...msgs];
    olderCursor = page.next_cursor || null;
  }
  const out = [`# ${title}`, "", `Session: \`${chatId}\``, `Exported: ${new Date().toISOString()}`, ""];
  for (const m of msgs) {
    const who = m.role === "user" ? "You" : m.role === "assistant" ? _speakerName() : m.role;
    if (Array.isArray(m.parts) && m.parts.length) {
      out.push(`## ${who} · ${m.created_at}`, "", ..._transcriptPartsLines(m));
      continue;
    }
    out.push(`## ${who} · ${m.created_at}`, "", stripNextActionsFence((m.content || "").trim()), "");
    for (const tc of m.tool_calls || []) {
      const call = formatToolCall(tc);
      if (!call) continue;
      // Fenced, not inline: an `agnes query` argument is multi-line SQL, and
      // the point of carrying tool calls at all is that they stay readable.
      out.push(`<details><summary>tool: ${call.label} (${call.tool})</summary>`, "", "```json", call.argsJson, "```", "", "</details>", "");
    }
    const notice = _transcriptFixedNotice(m);
    if (notice) out.push(notice, "");
  }
  return out.join("\n");
}

function wireCopyTranscript() {
  const btn = $("chat-copy-transcript");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    if (!currentChatId) return;
    const chatId = currentChatId;
    // Snapshotted here, alongside chatId, for the same reason: this is the
    // last point before any `await` where #chat-thread-title is guaranteed to
    // still belong to the conversation being exported. Opening another chat
    // during the fetch below repaints that heading via setThreadTitle(), so
    // reading it any later would pair the new conversation's title with this
    // one's messages and session id.
    const title = ($("chat-thread-title")?.textContent || "Untitled chat").trim();
    btn.disabled = true;
    try {
      if (window.ClipboardItem && navigator.clipboard?.write && window.isSecureContext) {
        // `navigator.clipboard.write` has to be *called* synchronously inside
        // the click handler — an `await` before it (the fetch below is a real
        // network round-trip) drops the transient user-activation WebKit
        // requires, and the button reports "Couldn't copy to clipboard" even
        // though everything else worked. ClipboardItem lets the *value*
        // resolve later while the write call itself starts right here.
        const md = fetchTranscriptMarkdown(chatId, title);
        // `new ClipboardItem({...: blob})` hands the constructor a *derived*
        // promise. If the constructor or `.write()` throws synchronously
        // before ever consuming it (a stricter implementation can refuse a
        // promise-valued entry outright), nothing else has a handler on
        // `blob` — a later `md` rejection would then surface as an
        // unhandled rejection independent of the try/catch below. Attach a
        // no-op handler unconditionally so that can never happen.
        const blob = md.then((text) => new Blob([text], { type: "text/plain" }));
        blob.catch(() => {});
        try {
          await navigator.clipboard.write([new ClipboardItem({ "text/plain": blob })]);
          showToast("Transcript copied", "ok");
          return;
        } catch (writeErr) {
          // The rejection could be the write itself (a NotAllowedError from
          // the permission gate, or a synchronous constructor refusal) or
          // `md` failing underneath it (the fetch itself failed) — only the
          // first case has a working fallback, so tell them apart before
          // reporting anything.
          let text;
          try {
            text = await md;
          } catch (_) {
            showToast("Couldn't read this conversation", "warn");
            return;
          }
          const ok = await copyTextToClipboard(text);
          showToast(ok ? "Transcript copied" : "Couldn't copy to clipboard", ok ? "ok" : "warn");
          return;
        }
      }
      // ClipboardItem unavailable (older Firefox, non-secure context): fall
      // back to the pre-fetch-then-copy path, which still works everywhere
      // that got a real click but loses the gesture on stricter browsers.
      const md = await fetchTranscriptMarkdown(chatId, title);
      const ok = await copyTextToClipboard(md);
      showToast(ok ? "Transcript copied" : "Couldn't copy to clipboard", ok ? "ok" : "warn");
    } catch (_) {
      showToast("Couldn't read this conversation", "warn");
    } finally {
      btn.disabled = false;
    }
  });
}

function readCapabilitySnapshot() {
  const blob = document.getElementById("chat-capabilities-data");
  if (!blob) return null;
  try {
    return JSON.parse(blob.textContent);
  } catch (err) {
    console.warn("chat-capabilities-data parse failed", err);
    return null;
  }
}

function renderCapabilities() {
  const snap = readCapabilitySnapshot();
  if (!snap) return;

  // --- Data card ---
  const total = snap.tables_total || 0;
  const bySource = snap.tables_by_source || {};
  const sourceCount = Object.keys(bySource).length;
  const dataSummary = $("cap-data-summary");
  if (dataSummary) {
    dataSummary.textContent = total > 0
      ? `You can query ${total} table${total === 1 ? "" : "s"} across ${sourceCount} data source${sourceCount === 1 ? "" : "s"}.`
      : "No tables in your catalog yet — an admin grants access on your group's Access tab.";
  }
  const dataUl = $("cap-data-sources");
  if (dataUl && total > 0) {
    dataUl.innerHTML = "";
    for (const [src, n] of Object.entries(bySource)) {
      const li = document.createElement("li");
      const code = document.createElement("code");
      code.textContent = src;
      li.appendChild(code);
      li.appendChild(document.createTextNode(` — ${n} table${n === 1 ? "" : "s"}`));
      dataUl.appendChild(li);
    }
  }

  // --- Marketplace card ---
  const plugins = snap.plugins || [];
  const mpCount = snap.marketplace_count || 0;
  const mpSummary = $("cap-marketplace-summary");
  if (mpSummary) {
    mpSummary.textContent = plugins.length > 0
      ? `${plugins.length} plugin${plugins.length === 1 ? "" : "s"} installed across ${mpCount} marketplace${mpCount === 1 ? "" : "s"}.`
      : "No marketplace plugins installed yet.";
  }
  const mpUl = $("cap-marketplace-list");
  if (mpUl && plugins.length > 0) {
    mpUl.innerHTML = "";
    for (const p of plugins.slice(0, 5)) {
      const li = document.createElement("li");
      const code = document.createElement("code");
      code.textContent = p.name || "?";
      li.appendChild(code);
      if (p.tagline) li.appendChild(document.createTextNode(" — " + p.tagline));
      mpUl.appendChild(li);
    }
    if (plugins.length > 5) {
      const li = document.createElement("li");
      li.textContent = `… and ${plugins.length - 5} more`;
      mpUl.appendChild(li);
    }
  }
}

// Suggested-prompt clicks pre-fill the textarea + submit.
function wireSuggestionButtons() {
  document.querySelectorAll(".cloud-chat-cap-suggest").forEach(btn => {
    btn.addEventListener("click", () => {
      const text = btn.dataset.prompt;
      if (!text) return;
      const ta = $("chat-input");
      if (!ta) return;
      _setComposerText(ta, text);
      ta.focus();
      // Auto-submit on click to keep the empty-state flow fast.
      const form = $("chat-form");
      if (form) form.dispatchEvent(new SubmitEvent("submit", { cancelable: true }));
    });
  });
}

const _historyPaging = new Map();

function _historyChatIdOf(path) {
  const m = /^\/api\/chat\/sessions\/([^/?]+)\/messages$/.exec(path);
  return m ? decodeURIComponent(m[1]) : null;
}

function _acceptHistoryEnvelope(chatId, data) {
  if (Array.isArray(data)) {
    _historyPaging.delete(chatId);
    return data;
  }
  _historyPaging.set(chatId, { hasMore: !!data.next_cursor, nextCursor: data.next_cursor || null });
  return Array.isArray(data.messages) ? data.messages : [];
}

const SNAPSHOT_MAX_AGE_MS = 10 * 60 * 1000;
const SNAPSHOT_MAX_ENTRIES = 20;
const SNAPSHOT_MAX_BYTES = 8 * 1024 * 1024;
const PREFETCH_MAX_CONCURRENT = 2;
const PREFETCH_FRESH_MS = 15 * 1000;
const PREFETCH_MESSAGE = "agnes:prefetch";
const IDLE_PREFETCH_MAX_AGENTS = 8;
const IDLE_PREFETCH_SETTLE_MS = 2000;
const IDLE_PREFETCH_IDLE_TIMEOUT_MS = 3000;
const IDLE_PREFETCH_MAX_ATTEMPTS = IDLE_PREFETCH_MAX_AGENTS * 3;
const IDLE_PREFETCH_FALLBACK_MS = 100;
const IDENTITY_CHANNEL = "agnes-identity";

function _stableStringify(value) {
  return JSON.stringify(value, (_key, v) => {
    if (v && typeof v === "object" && !Array.isArray(v)) {
      const sorted = {};
      for (const key of Object.keys(v).sort()) sorted[key] = v[key];
      return sorted;
    }
    return v;
  });
}

const _snapshots = (() => {
  const viewer = document.body.dataset.viewerId || "";
  const reader = document.body.dataset.readerId || "";
  const viewAs = document.body.dataset.viewAs === "1";
  const ident = document.body.dataset.ident || "";
  const entries = new Map();
  const hints = new Map();
  let bytes = 0;
  let killed = false;
  let epoch = 0;

  const keyOf = (sessionId) => `${viewer}|${reader}|${viewAs ? 1 : 0}|${sessionId}`;
  const hintKey = (agentId) => `${reader}|${agentId}`;
  const cookieIdent = () => {
    const match = document.cookie.match(/(?:^|;\s*)agnes_ident=([^;]*)/);
    return match ? decodeURIComponent(match[1]) : "";
  };
  const identityHolds = () => {
    if (killed) return false;
    if (!ident || cookieIdent() !== ident) {
      api.kill();
      return false;
    }
    return true;
  };
  const enabled = () => {
    if (!identityHolds()) return false;
    return (
      !!viewer &&
      !!reader &&
      !viewAs &&
      document.documentElement.dataset.embedded === "pane" &&
      _agentConversationsOn()
    );
  };

  function removeKey(key) {
    const entry = entries.get(key);
    if (!entry) return;
    bytes -= entry.bytes;
    entries.delete(key);
  }

  function evict() {
    while (entries.size > SNAPSHOT_MAX_ENTRIES || bytes > SNAPSHOT_MAX_BYTES) {
      const oldest = entries.keys().next().value;
      if (oldest === undefined) break;
      removeKey(oldest);
    }
  }

  const api = {
    enabled,
    identityHolds,
    epoch: () => epoch,
    get(sessionId) {
      if (!enabled() || !sessionId) return null;
      const key = keyOf(sessionId);
      const entry = entries.get(key);
      if (!entry) return null;
      if (Date.now() - entry.storedAt > SNAPSHOT_MAX_AGE_MS) {
        removeKey(key);
        return null;
      }
      entries.delete(key);
      entries.set(key, entry);
      return entry;
    },
    put(sessionId, envelope) {
      if (!enabled() || !sessionId || !envelope || !Array.isArray(envelope.messages)) return null;
      const canon = _stableStringify(envelope.messages);
      const key = keyOf(sessionId);
      removeKey(key);
      const entry = { sessionId, envelope, canon, storedAt: Date.now(), bytes: canon.length * 4 };
      entries.set(key, entry);
      bytes += entry.bytes;
      evict();
      return entry;
    },
    drop(sessionId) {
      if (!sessionId) return;
      removeKey(keyOf(sessionId));
      for (const [key, hint] of hints) {
        if (hint.sessionId === sessionId) hints.delete(key);
      }
    },
    setHint(agentIds, sessionId) {
      if (!enabled() || !sessionId) return;
      for (const id of agentIds) {
        if (id) hints.set(hintKey(id), { sessionId, at: Date.now() });
      }
    },
    hintFor(ref) {
      if (!enabled() || !ref) return null;
      const candidates = [ref];
      const agent = _agentFromRef(ref);
      if (agent && agent.id) candidates.push(agent.id);
      for (const id of candidates) {
        const hint = hints.get(hintKey(id));
        if (hint && Date.now() - hint.at <= SNAPSHOT_MAX_AGE_MS) return hint.sessionId;
      }
      return null;
    },
    dropHint(ref) {
      if (!ref) return;
      const agent = _agentFromRef(ref);
      hints.delete(hintKey(ref));
      if (agent && agent.id) hints.delete(hintKey(agent.id));
    },
    clear() {
      entries.clear();
      hints.clear();
      bytes = 0;
      epoch += 1;
    },
    kill() {
      api.clear();
      killed = true;
    },
    noteResponseIdent(value) {
      if (value && ident && value !== ident) api.kill();
    },
  };
  return api;
})();

try {
  const identityChannel = new BroadcastChannel(IDENTITY_CHANNEL);
  identityChannel.onmessage = (e) => {
    if (e.data && e.data.type === "changed") _snapshots.kill();
  };
} catch (_err) {
  _snapshots.kill();
}

const _mainSessionIds = new Set();
const _inflightGets = new Map();
const _prefetching = new Map();
let _provisional = null;

function _sharedGet(path) {
  const pending = _inflightGets.get(path);
  if (pending) return pending;
  const request = api(path).finally(() => {
    if (_inflightGets.get(path) === request) _inflightGets.delete(path);
  });
  _inflightGets.set(path, request);
  return request;
}

function _newestPagePath(chatId) {
  return `/api/chat/sessions/${chatId}/messages?direction=backward&limit=50`;
}

function _snapshotsEligible(chatId) {
  return _snapshots.enabled() && _mainSessionIds.has(chatId) && _readsNewestFirst(chatId);
}

function _snapshotFailed(chatId, err) {
  const status = err && err.status;
  if (status === 401) _snapshots.clear();
  else if (status === 403 || status === 404) _snapshots.drop(chatId);
}

function _lookupFailed(agentRef, err) {
  const status = err && err.status;
  if (status === 401) _snapshots.clear();
  else if (status === 403 || status === 404) _snapshots.dropHint(agentRef);
}

function _plainRows(rows) {
  return rows.every((m) => {
    if (Array.isArray(m.tool_calls) && m.tool_calls.length) return false;
    if (Array.isArray(m.parts) && m.parts.some((part) => !part || part.type !== "text")) return false;
    if (Array.isArray(m.files) && m.files.length) return false;
    if (Array.isArray(m.standing_instruction_events) && m.standing_instruction_events.length) return false;
    if (Array.isArray(m.attached_artifacts) && m.attached_artifacts.length) return false;
    return !m.agent_question;
  });
}

function _markRevalidating(host, on) {
  host.classList.toggle("is-revalidating", on);
  host.inert = on;
  if (on) host.setAttribute("aria-busy", "true");
}

function _resetTranscriptDom() {
  const host = $("chat-messages");
  host.innerHTML = "";
  _markRevalidating(host, false);
  host.removeAttribute("aria-busy");
  _clearTranscriptItems();
  document.dispatchEvent(new CustomEvent("agnes:decision-records-clear"));
  _flushUserNoteDismissals();
  _resetUserNoteIndex();
  _endToolGroup();
  clearThinkingPlaceholder();
}

function _dropProvisionalPaint() {
  if (!_provisional) return;
  _provisional = null;
  _resetTranscriptDom();
}

function _readerOwnsAgent(ref) {
  const agent = _agentFromRef(ref);
  return !!agent && agent.mine === true;
}

function _paintProvisional(agentRef) {
  if (!_readerOwnsAgent(agentRef)) return false;
  const sessionId = _snapshots.hintFor(agentRef);
  const entry = sessionId ? _snapshots.get(sessionId) : null;
  const host = $("chat-messages");
  if (!entry || !host || !entry.envelope.messages.length) return false;
  const rows = entry.envelope.messages;
  _resetTranscriptDom();
  hideCapabilities();
  lastAssistantArticle = null;
  lastUserText = "";
  const view = rows.map((m) => (m.files ? { ...m, files: [] } : m));
  const deferred = _renderHistoryTail(host, view);
  host.scrollTop = host.scrollHeight;
  noteSelfScroll(host);
  _markRevalidating(host, true);
  _provisional = {
    chatId: sessionId,
    canon: entry.canon,
    tailCount: rows.length - deferred,
    reusable: _plainRows(rows),
  };
  return true;
}

function _prefetchAgent(agentId) {
  if (!_snapshots.enabled() || typeof agentId !== "string" || !agentId || !_readerOwnsAgent(agentId)) return null;
  if (_prefetching.has(agentId) || _prefetching.size >= PREFETCH_MAX_CONCURRENT) return null;
  const known = _snapshots.hintFor(agentId);
  const cached = known ? _snapshots.get(known) : null;
  if (cached && Date.now() - cached.storedAt < PREFETCH_FRESH_MS) return null;
  const epoch = _snapshots.epoch();
  const job = (async () => {
    const lean = await _sharedGet(`/api/v1/agents/${encodeURIComponent(agentId)}/conversation`);
    if (!lean || !lean.session_id || epoch !== _snapshots.epoch()) return false;
    const envelope = await _sharedGet(_newestPagePath(lean.session_id));
    if (epoch !== _snapshots.epoch() || !_snapshots.enabled()) return false;
    if (_snapshots.put(lean.session_id, envelope)) {
      _mainSessionIds.add(lean.session_id);
      _snapshots.setHint([agentId, lean.agent_id], lean.session_id);
    }
    return true;
  })()
    .catch((err) => {
      if (epoch === _snapshots.epoch()) _lookupFailed(agentId, err);
      return err && err.status === 404 ? "none" : false;
    })
    .finally(() => {
      _prefetching.delete(agentId);
    });
  _prefetching.set(agentId, job);
  return job;
}

const _idlePrefetch = { started: false, stopped: false, running: false, epoch: 0, tried: null, fetched: 0 };

function _idlePrefetchBlocked() {
  if (_idlePrefetch.stopped) return true;
  const input = $("chat-input");
  if (
    document.visibilityState !== "visible" ||
    _turnInFlight ||
    !_snapshots.enabled() ||
    (input && input.value)
  ) {
    _idlePrefetch.stopped = true;
  }
  return _idlePrefetch.stopped;
}

function _whenIdle(run) {
  if (typeof requestIdleCallback === "function") requestIdleCallback(run, { timeout: IDLE_PREFETCH_IDLE_TIMEOUT_MS });
  else setTimeout(run, IDLE_PREFETCH_FALLBACK_MS);
}

function _startIdlePrefetch() {
  if (!_snapshots.enabled() || _idlePrefetch.running || _idlePrefetch.stopped) return;
  const run = _idlePrefetch;
  if (!run.started) {
    run.started = true;
    run.epoch = _snapshots.epoch();
    run.tried = new Set();
    run.fetched = 0;
    const stop = () => { run.stopped = true; };
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState !== "visible") stop();
    });
    const input = $("chat-input");
    if (input) input.addEventListener("input", stop, { once: true });
  }
  if (run.epoch !== _snapshots.epoch()) return;
  run.running = true;
  let waits = 0;
  const end = () => { run.running = false; };
  const foregroundIds = () => {
    const refs = [_agentLanding && _agentLanding.agentRef, _agentConvDetail && _agentConvDetail.agentId];
    const painted = _sessionsCache.find((x) => x.id === window.__agnesPaintedChat);
    if (painted) refs.push(painted.agent_id);
    const params = new URLSearchParams(window.location.search);
    refs.push(params.get("open"), params.get("agent"));
    const ids = new Set();
    for (const ref of refs) {
      if (!ref) continue;
      const agent = _agentFromRef(ref);
      if (agent) ids.add(agent.id);
    }
    return ids;
  };
  const step = async () => {
    if (_idlePrefetchBlocked() || run.epoch !== _snapshots.epoch()) return end();
    if (_prefetching.size || (currentChatId && window.__agnesPaintedChat !== currentChatId)) {
      if ((waits += 1) > 30) return end();
      await Promise.allSettled([..._prefetching.values()]);
      return setTimeout(() => _whenIdle(step), IDLE_PREFETCH_SETTLE_MS);
    }
    if (run.fetched >= IDLE_PREFETCH_MAX_AGENTS || run.tried.size >= IDLE_PREFETCH_MAX_ATTEMPTS) return end();
    const foreground = foregroundIds();
    const next = _rankByRecency(_agentsCache.filter((a) => a.slug && a.mine === true))
      .filter((a) => !run.tried.has(a.id) && !foreground.has(a.id))[0];
    if (!next) return end();
    run.tried.add(next.id);
    const outcome = await _prefetchAgent(next.id);
    if (outcome === false) {
      run.stopped = true;
      return end();
    }
    if (outcome === true) run.fetched += 1;
    _whenIdle(step);
  };
  setTimeout(() => _whenIdle(step), IDLE_PREFETCH_SETTLE_MS);
}

async function api(path, init = {}) {
  const historyChatId = init.method ? null : _historyChatIdOf(path);
  if (historyChatId && _readsNewestFirst(historyChatId)) path = `${path}?direction=backward&limit=50`;
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    ...init,
  });
  _snapshots.noteResponseIdent(r.headers.get("x-agnes-ident"));
  if (!r.ok) {
    // Carry the server's own error code, not just the status line. Every
    // caller renders `err.message`, and `"429 Too Many Requests"` cannot tell
    // Agnes's per-user conversation cap apart from an upstream model quota —
    // two different situations with two different things for the reader to
    // do. The body already says which (`detail.kind` / `detail.code`), and
    // discarding it here is what forced every 429 into one wrong sentence.
    let code = "";
    // …and the whole structured body, for the refusals that carry numbers as
    // well as a name. `concurrency_cap` sends `open`/`cap`/`sessions`
    // (app/api/chat.py), and a code alone cannot say "3 of 3" or name the
    // conversations holding the slots — which is the only part of that
    // refusal the reader can act on (#2593).
    let detail = null;
    try {
      const body = await r.json();
      const d = body && body.detail;
      if (d && typeof d === "object") { code = String(d.kind || d.code || ""); detail = d; }
      // A top-level `error` is the machine-readable code in the shape
      // `view_as_read_only` and `requires_postgres_backend` answer with —
      // `detail` there is the human sentence. It outranks that sentence and
      // fills in for an object detail that names no kind. Read off `detail`
      // alone, the view-as refusal arrived as a 403 with a sentence for a
      // code, and every catch below took it for a missing chat grant.
      if (!code && body && typeof body.error === "string") code = body.error;
      if (!code && typeof d === "string") code = d;
    } catch (_) { /* empty or non-JSON error body — the status is all we have */ }
    // `message` keeps its exact previous text — a dozen callers interpolate
    // it into a toast, and appending the code there would reword all of them.
    // The code rides alongside, for the callers that can say something better
    // with it.
    const err = new Error(`${r.status} ${r.statusText}`);
    err.status = r.status;
    err.code = code;
    err.detail = detail;
    throw err;
  }
  // 204 No Content (and any empty 2xx) — DELETE /sessions/{id} returns
  // this. Calling .json() on an empty body throws "unexpected end of
  // data", which is what surfaced as `Could not delete: JSON.parse: …`.
  if (r.status === 204 || r.headers.get("content-length") === "0") return null;
  const data = await r.json();
  if (historyChatId) return _acceptHistoryEnvelope(historyChatId, data);
  if (path === "/api/chat/sessions" && init.method === "POST" && data && data.id && data.tools_check) {
    _toolsNoteByChat.set(data.id, data);
  }
  return data;
}

let _sessionsCache = [];

/** How many recent conversations the RAIL shows under its pinned shelf. The
 *  rest are reached through the rail's Chats destination row → /chats.
 *
 *  Duplicated from rail_history.js (which owns the rationale, and renders this
 *  same list on every page except this one) for the same reason the row
 *  renderer is duplicated: the two files never load together as modules, and a
 *  rail whose recent list is five rows on /library and unbounded on /chat is
 *  one list with two contradictory contracts. Keep the two in step.
 *  Topnav is unaffected — its conversations column is full-height and uncapped. */
const RAIL_RECENT_LIMIT = 20;

/** A conversation the caller never started: a scheduled run, or one agent
 *  delegating a sub-request to another. Both create a REAL session owned by
 *  the caller, which is why they have always appeared in this list,
 *  indistinguishable from work someone actually did.
 *
 *  Read off `unattended`, which the server derives from the RUN'S OWN TRIGGER.
 *  It used to be `surface === "api"`, and that was wrong: `agnes chat <slug>`
 *  opens an API-surface session too, so a conversation someone was actively
 *  typing in their terminal was labelled "Automated" and dropped out of their
 *  own sidebar.
 *
 *  They are kept out of the RECENT feed and nowhere else. The feed is five
 *  rows whose job is "put me back into what I was doing", and one agent on a
 *  daily schedule produces thirty conversations a month — enough to push a
 *  person's own work off the bottom of it within a week. They stay on /chats
 *  (which has a filter and a search box) and keep their pin if they have one:
 *  pinning is an explicit "keep this in front of me" and outranks this rule.
 *
 *  The OPEN conversation is exempt too (see below) — being inside a
 *  conversation that is missing from the list beside it reads as a bug. */
function _isBackgroundRun(s) {
  return s && s.unattended && s.id !== currentChatId;
}

/** Whether a conversation earns a row in the history list: only once it has a
 *  persisted message. A session row exists the moment "+ New chat" is
 *  clicked, long before anything is said in it — and drawing that row is what
 *  made the rail look haunted: an "Untitled chat" appeared on every click,
 *  vanished when the next click archived it, outlived a reload as a ghost
 *  nobody could open into anything, and then disappeared minutes later when
 *  the server's empty-session sweep caught up. Nothing in an empty session is
 *  worth returning to, so the list waits for the first message: the row shows
 *  up titled, once (see `applySessionRename` and the `done` frame). The "New
 *  chat" nav row is what reads active until then. Mirrored in rail_history.js,
 *  which draws this same list on every other page. `undefined` (a server that
 *  does not project the count) keeps the row. */
function _showsInRail(s) {
  if (window.railAgents && (s.agent_thread === "main" || s.agent_thread === "topic")) return false;
  return s.message_count !== 0 && s.agent_is_default !== false;
}

async function loadSidebar() {
  const pending = api("/api/chat/sessions");
  const seen = { at: 0, promise: pending };
  window.agnesSessionsSeen = seen;
  let list;
  try {
    list = await pending;
  } catch (err) {
    if (window.agnesSessionsSeen === seen) window.agnesSessionsSeen = null;
    throw err;
  }
  seen.at = Date.now();
  _sessionsCache = list;
  _applyMainConversationTitles();
  if (window.railAgents) window.railAgents.reload();
  const ul = $("chat-list");
  if (!ul) return;
  // The rail gives pinned conversations a SECTION of their own above the feed
  // (<ul id="pinned-chat-list">, _app_rail.html) — so when that list is present
  // the pinned rows go there and _groupSessionsByDate is asked not to hoist a
  // "Pinned" group into this one. The topnav sidebar has no such list, keeps the
  // hoisted group, and is untouched by any of this.
  const pinnedUl = $("pinned-chat-list");
  // The row menu is body-appended, not a child of the row — so a panel left
  // open across a re-render would hover over a row it no longer belongs to.
  if (window.chatRowMenu) window.chatRowMenu.close();
  ul.innerHTML = "";
  // Only conversations with something in them — see `_showsInRail`. The cache
  // above keeps EVERY row (titles and agent ids are looked up there); this is
  // a rendering decision.
  const shown = list.filter(_showsInRail);
  if (pinnedUl) {
    pinnedUl.innerHTML = "";
    for (const s of shown.filter(s => s.pinned)) pinnedUl.appendChild(_makeSidebarItem(s));
  }
  if (pinnedUl) {
    const recent = shown.filter(s => !s.pinned && !_isBackgroundRun(s)).slice(0, RAIL_RECENT_LIMIT);
    for (const s of recent) ul.appendChild(_makeSidebarItem(s));
  } else {
    // TOPNAV — the full-height conversations column, unchanged: five date
    // buckets with pinned hoisted into a leading labelled group, because
    // twenty titles at once are what the labels make scannable.
    for (const group of _groupSessionsByDate(shown)) {
      if (group.label) {
        const header = document.createElement("li");
        header.className = "cloud-chat-list-group-header";
        // Marks the hoisted "Pinned" group so the sheet can style that header
        // differently from the date ones.
        if (group.pinnedGroup) header.classList.add("is-pinned-group");
        header.setAttribute("role", "presentation");
        header.textContent = group.label;
        ul.appendChild(header);
      }
      for (const s of group.items) ul.appendChild(_makeSidebarItem(s));
    }
  }
  const empty = $("cloud-chat-empty-state");
  if (empty) empty.hidden = shown.length > 0;
  // A successful load clears a FAILED state left over from an earlier
  // attempt (TCRD-207/DES-153) — reaching this line means the fetch above
  // resolved, so whatever was wrong before no longer is.
  const failed = $("cloud-chat-failed-state");
  if (failed) failed.hidden = true;
  if (window.railChatSections) window.railChatSections.sync();
  // If the user collapsed the sidebar earlier, re-swap each newly
  // rendered label for its initial. ``applySidebarCollapse`` is a
  // no-op when the persisted state is "expanded", so safe to always
  // call here. Defined later in the file but hoisted by ``function``
  // declaration so the call works at load time.
  if (typeof applySidebarCollapse === "function") {
    applySidebarCollapse(isSidebarCollapsed());
  }
}

/** Pushpin glyph for the pin toggle. Duplicated in rail_history.js's copy of
 *  the row renderer (same reason that whole function is duplicated: the rail
 *  script must render identical markup on pages where chat.js isn't loaded).
 *  Outline by default; the CSS fills it on the pressed state. */
const PIN_SVG =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" ' +
  'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
  '<path d="M12 17v5"/>' +
  '<path d="M9 10.8a2 2 0 0 1-1.1 1.8l-1.8.9A2 2 0 0 0 5 15.2V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.8' +
  'a2 2 0 0 0-1.1-1.7l-1.8-.9A2 2 0 0 1 15 10.8V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>' +
  "</svg>";

function _makeSidebarItem(s) {
  const li = document.createElement("li");
  if (s.id === currentChatId) li.classList.add("is-active");
  li.dataset.id = s.id;
  // `data-pinned` is the cross-renderer contract rail.css keys off (the pin
  // button stays visible on a pinned row) — rail_history.js stamps it the same
  // way on the pages where IT draws this list, so both agree.
  if (s.pinned) {
    li.dataset.pinned = "1";
    li.classList.add("is-pinned");
  }
  // Both carry the agent too: the mark below is `aria-hidden`, so this is
  // where a monogram becomes a name — on hover, and for a screen reader.
  const describe = (window.agentMark && window.agentMark.describe) || ((_s, t) => t);
  const link = document.createElement("a");
  link.className = "cloud-chat-list-link";
  link.href = `/chat?session=${encodeURIComponent(s.id)}`;
  link.title = describe(s, s.title || `Untitled · ${s.id}`);
  link.setAttribute("aria-label", describe(s, s.title || "Untitled chat"));
  if (s.id === currentChatId) link.setAttribute("aria-current", "page");
  // The journey starts on the gesture and is claimed by the open it makes
  // (`_journeyClaimOpen`), which is what tells it apart from any other open.
  link.addEventListener("click", (e) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    _journeyStart("chat_open");
    openSession(s.id);
  });
  li.appendChild(link);

  // WHO answered, before the title — a fixed 20px slot the title flexes
  // against, so a long conversation name truncates and the mark never does.
  // A conversation with no agent to name (one predating the column, a Preview's
  // scratch identity, an agent that no longer resolves) gets an EMPTY tile, so
  // that row's title still starts where every other row's does.
  const kind = window.agentMark && window.agentMark.register(s);
  if (kind === "named" || kind === "gone") link.appendChild(window.agentMark.el(s));

  const label = document.createElement("span");
  label.className = "cloud-chat-list-label";
  label.textContent = s.title || "Untitled chat";
  link.appendChild(label);

  // Live status dot — running · needs your input · finished while you were
  // away · failed. Owned by js/chat_session_status.js so this renderer and
  // rail_history.js's copy show the identical indicator, and so a re-render
  // (this function runs on every pin/rename/delete) reads the module's cached
  // status rather than dropping the dot until the next frame. Guarded: the
  // module is loaded from the rail partial gated on `can_chat`, so a page
  // without it just renders the row it always did.
  if (window.agnesSessionStatus) window.agnesSessionStatus.decorateRow(li, s);

  // Cross-surface origin pill. Slack-originated sessions (slack_dm /
  // slack_thread) get a small, non-interactive "Slack" text pill so the
  // user can tell at a glance which conversations came in over Slack vs
  // the web composer. Text, not a brand icon — no asset bundled, satisfies
  // the design-system contract. Unknown / undefined surface → no pill
  // (fail-closed: an older server that doesn't emit `surface` shows the
  // plain web style).
  if (s.surface === "slack_dm" || s.surface === "slack_thread") {
    const badge = document.createElement("span");
    badge.className = "cloud-chat-surface-badge";
    badge.textContent = "Slack";
    badge.setAttribute("aria-hidden", "true");  // label already names the row
    link.appendChild(badge);
  } else if (s.unattended) {
    // Same question as the Slack pill — where did this conversation come from
    // — for the answer "you didn't start it". A scheduled run or a delegation
    // (see _isBackgroundRun); these reach the rail only when pinned or open,
    // but /chats lists every one of them and they must read the same there.
    const badge = document.createElement("span");
    badge.className = "chat-origin-badge";
    badge.textContent = "Automated";
    badge.setAttribute("aria-hidden", "true");
    link.appendChild(badge);
  }

  // Paused badge: shown when the server reports sandbox_paused_at is set,
  // indicating the session's sandbox is memory-snapshotted and will resume
  // on the next connect or message.
  if (s.paused) {
    const pausedBadge = document.createElement("span");
    pausedBadge.className = "cloud-chat-paused-badge";
    pausedBadge.textContent = "paused";
    pausedBadge.setAttribute("aria-label", "session paused");
    link.appendChild(pausedBadge);
  }

  // Pinned-state indicator — not a control (the pin ACTION is in the row menu).
  // Without it a pinned row is indistinguishable from any other once the
  // "Pinned" group header has scrolled out of view. aria-hidden: the group
  // header already names the state.
  if (s.pinned) {
    const flag = document.createElement("span");
    flag.className = "cloud-chat-pin-flag";
    flag.setAttribute("aria-hidden", "true");
    flag.innerHTML = PIN_SVG;
    link.appendChild(flag);
  }

  // One "⋮" for all three row actions (Pin/Unpin · Rename · Archive), from the
  // shared component so this menu and rail_history.js's are the same menu.
  // Archive, not Delete: the route is the soft-archive one, and permanent
  // delete lives on /chats (see chat_row_menu.js's header).
  // Guarded: if the component didn't load the row still opens its conversation.
  if (window.chatRowMenu) {
    li.appendChild(
      window.chatRowMenu.trigger({
        session: s,
        onPin: (pinned) => setSessionPinned(s.id, pinned),
        onRename: () => renameSessionPrompt(s),
        onArchive: () => archiveSession(s.id),
      }),
    );
  }
  return li;
}

/** Group a flat sessions list into [{label, items}, …] buckets
 *  ordered most-recent-first. TOPNAV ONLY.
 *
 *  Topnav's conversations column is full-height and exists to hold
 *  conversations and nothing else, so five date buckets (Today /
 *  Yesterday / Earlier this week / Earlier this month / Older) are
 *  worth their rows: you can see twenty titles at once, and the labels
 *  are what let you scan for "the one from Tuesday".
 *
 *  The rail deliberately does NOT come through here. It shows the pinned
 *  shelf plus RAIL_RECENT_LIMIT recent rows and sends the rest to
 *  /chats, and at five rows a date header is labelling a boundary the
 *  list is too short to have. It once had a two-bucket variant of this
 *  function (an unlabelled recent bucket + "Older"); that went with the
 *  headers. See loadSidebar's rail branch and rail_history.js.
 *
 *  User-pinned sessions are taken OUT of their date bucket and hoisted
 *  into a leading "Pinned" group — a chat appears under Pinned or under
 *  its date, never both. Pinned keeps its label: it is the only group
 *  that breaks the chronology, so it is the only one a reader cannot
 *  infer from position.
 *
 *  Buckets with no items are dropped so the sidebar doesn't render
 *  an empty header. Sort within each bucket is by last_message_at
 *  (server-side already sorts most-recent-first across the whole
 *  list; we just preserve that order). */
function _groupSessionsByDate(sessions) {
  const now = new Date();
  const startOfToday = new Date(now);
  startOfToday.setHours(0, 0, 0, 0);
  const startOfYesterday = new Date(startOfToday);
  startOfYesterday.setDate(startOfYesterday.getDate() - 1);
  const startOfWeek = new Date(startOfToday);
  // ISO week — Monday is day 1; getDay() returns 0=Sun … 6=Sat.
  const dow = (startOfWeek.getDay() + 6) % 7;
  startOfWeek.setDate(startOfWeek.getDate() - dow);
  const startOfMonth = new Date(startOfToday);
  startOfMonth.setDate(startOfMonth.getDate() - 30);

  const groups = [
    { label: "Today",              items: [], threshold: startOfToday },
    { label: "Yesterday",          items: [], threshold: startOfYesterday },
    { label: "Earlier this week",  items: [], threshold: startOfWeek },
    { label: "Earlier this month", items: [], threshold: startOfMonth },
    { label: "Older",              items: [], threshold: new Date(0) },
  ];
  const pinned = { label: "Pinned", items: [], pinnedGroup: true };
  for (const s of sessions) {
    // Pinned rows never fall through to a date bucket — they are hoisted into
    // the leading group instead, so a conversation is never listed twice.
    if (s.pinned) { pinned.items.push(s); continue; }
    const ts = s.last_message_at || s.started_at;
    const d = ts ? new Date(ts) : new Date(0);
    for (const g of groups) {
      if (d >= g.threshold) { g.items.push(s); break; }
    }
  }
  return [pinned, ...groups].filter(g => g.items.length > 0);
}

/** Pin or unpin a conversation (PUT /api/chat/sessions/{id}/pin), then
 *  re-render the sidebar so the row moves into (or out of) the Pinned
 *  group. Pin state lives on the server, so it follows the user across
 *  devices and is shared with the rail's own renderer. */
async function setSessionPinned(chatId, pinned) {
  try {
    await api(`/api/chat/sessions/${chatId}/pin`, {
      method: "PUT",
      body: JSON.stringify({ pinned }),
    });
  } catch (err) {
    showToast(`Could not ${pinned ? "pin" : "unpin"}: ${err.message}`, requestErrorTone(err.status, err.code || err.message));
    return;
  }
  await loadSidebar();
}

/** Rename a conversation (PUT /api/chat/sessions/{id}/title) from the row
 *  menu. Uses the app-wide promptModal rather than an inline edit so the
 *  focus/Escape handling is the one every other dialog in the app uses.
 *  Reuses applySessionRename for the DOM update — the same path the
 *  server-pushed Haiku auto-title takes — so the sidebar row, the Cmd+K
 *  cache and the thread header all move together. */
async function renameSessionPrompt(s) {
  if (typeof window.promptModal !== "function") return;
  const next = await window.promptModal({
    title: "Rename conversation",
    message: "This is the name shown in your Chats list.",
    defaultValue: s.title || "",
    placeholder: "Conversation name",
    confirmText: "Rename",
  });
  // null = cancelled/Escape. Unchanged or blank-only is a no-op rather than a
  // request the server would just 400.
  if (next === null) return;
  const title = next.trim();
  if (!title || title === (s.title || "")) return;
  try {
    await api(`/api/chat/sessions/${s.id}/title`, {
      method: "PUT",
      body: JSON.stringify({ title }),
    });
  } catch (err) {
    showToast(`Could not rename: ${err.message}`, requestErrorTone(err.status, err.code || err.message));
    return;
  }
  applySessionRename({ chat_id: s.id, title });
  // Re-render too: the row may have to move (a rename doesn't change its
  // bucket, but applySessionRename only patches the label in place and the
  // cached session object behind the menu still holds the old title).
  await loadSidebar();
}

/** Archive a session via DELETE /api/chat/sessions/{id} — a SOFT delete: the
 *  row leaves the history list and stays restorable from /chats → Archived
 *  (permanent delete is `/permanent`, offered only there). If the caller is
 *  currently viewing the session they're archiving, swap them out to the
 *  empty-state shell so the main panel doesn't keep showing a conversation
 *  that is no longer in the list.
 *
 *  Confirms first, unlike /chats' Archive: there an Undo toast brings the row
 *  back, here nothing lists archived rows, so a slip would send the user to
 *  another page to recover it. The copy says where. Matches rail_history.js's
 *  copy of the same flow. */
async function archiveSession(chatId) {
  if (typeof window.confirmModal === "function") {
    const cached = _sessionsCache.find(s => s.id === chatId);
    const name = (cached && cached.title) || "this conversation";
    const ok = await window.confirmModal({
      title: "Archive conversation?",
      message: `"${name}" moves out of your conversation list. You can restore it from Chats → Archived.`,
      confirmText: "Archive",
      danger: false, // reversible — confirmModal is destructive by default
    });
    if (!ok) return;
  }
  try {
    await api(`/api/chat/sessions/${chatId}`, { method: "DELETE" });
  } catch (err) {
    showToast(`Could not archive: ${err.message}`, requestErrorTone(err.status, err.code || err.message));
    return;
  }
  await loadSidebar();
  if (currentChatId === chatId) {
    _switchComposerDraft(null);
    currentChatId = null;
    _publishAgentConversation(null);
    _syncSubjectLine(null);
    _syncArtifactsStrip(null);
    ChatAttachments.setChatId(currentChatId);
    // No conversation is open any more — the status module must stop treating
    // the archived one as "on screen" (see openSession for the other half).
    window.agnesSessionStatus?.setCurrent(null);
    // The citation panel is pinned beside ONE answer in this conversation,
    // and the wipe below removes every answer in it. `openSession` closes it
    // on a switch; archiving is the OTHER way an active session ends, and it
    // used to leave the panel standing next to a new-chat empty state with
    // every door still carrying the archived chat's id — a Back link to a
    // conversation no longer in the list. (Devin Review.)
    closeCitationPanel(false);
    setCitationReturn(null);
    // Same for the deck pane: its slides and Download link belong to the
    // archived conversation.
    document.dispatchEvent(new CustomEvent("agnes:deck-preview-close"));
    _syncSessionUrl(null);
    markActiveSidebar(null);
    if (ws) { ws.close(); ws = null; }
    $("chat-messages").innerHTML = "";
    _clearQuestionIsland();
    _endToolGroup();
    setStatus("");
    setThreadTitle(null);
    showCapabilities();
  }
  showToast("Conversation archived", "ok");
}

/** Toggle the `.is-active` class on the sidebar item matching ``chatId``.
 *  Called from openSession + newChat so the sidebar always reflects the
 *  conversation currently visible in the main panel. Safe to call when
 *  ``chatId`` is null — clears every highlight. */
function markActiveSidebar(chatId) {
  const rail = _hostRail();
  if (rail) rail.markActive(chatId);
  // Both lists: under rail the open conversation may be a pinned one, living in
  // the rail's Pinned section rather than in #chat-list (see loadSidebar).
  for (const li of _sidebarRows()) {
    const active = li.dataset.id === chatId;
    li.classList.toggle("is-active", active);
    const link = li.querySelector(".cloud-chat-list-link");
    if (link && active) link.setAttribute("aria-current", "page");
    else if (link) link.removeAttribute("aria-current");
  }
}

/** Every conversation row currently in the sidebar, across both lists —
 *  #chat-list plus the rail's #pinned-chat-list when that section is
 *  rendered. Anything that looks a row up by id has to go through this,
 *  or pinned conversations silently stop responding to it (highlight,
 *  live rename, collapse-to-initials). */
function _sidebarRows() {
  const rows = [];
  for (const id of ["chat-list", "pinned-chat-list"]) {
    const ul = document.getElementById(id);
    if (ul) rows.push(...ul.querySelectorAll("li[data-id]"));
  }
  return rows;
}

/** `?agent=<slug>` on /chat — arriving from the Chat button on an agent card.
 *
 * Read once and consumed: the slug picks the agent this session RUNS AS, and
 * `chat_sessions.agent_id` is only written at INSERT, so it applies to the
 * session being created and not to every later "New chat" in the same tab.
 * (Switching persona mid-conversation is a separate, larger feature.) */
function _takeAgentSlugFromUrl() {
  try {
    const url = new URL(window.location.href);
    const slug = url.searchParams.get("agent");
    if (!slug) return null;
    url.searchParams.delete("agent");
    window.history.replaceState({}, "", url.toString());
    return slug;
  } catch (_) {
    return null;
  }
}

/** `?artifact=<id>` on /chat — arriving from an artifact reader's "Discuss
 * with Agnes" action. Read once and consumed the same way
 * `_takeAgentSlugFromUrl` consumes `?agent=`: only the FIRST session created
 * on this page load is seeded with the artifact context (the page-load block
 * below guards on `!currentChatId && !_hadInitialSession`), and the param is
 * always stripped from the URL so a later reload never re-creates a session
 * for the same artifact. */
function _takeArtifactIdFromUrl() {
  try {
    const url = new URL(window.location.href);
    const id = url.searchParams.get("artifact");
    if (!id) return null;
    url.searchParams.delete("artifact");
    window.history.replaceState({}, "", url.toString());
    return id;
  } catch (_) {
    return null;
  }
}

function _takeArtifactAskFromUrl() {
  try {
    const url = new URL(window.location.href);
    const ask = url.searchParams.get("ask");
    if (ask === null) return false;
    url.searchParams.delete("ask");
    window.history.replaceState({}, "", url.toString());
    return ask === "1";
  } catch (_) {
    return false;
  }
}

const ARTIFACT_VERSION_MAX = 2147483647;

function _takeArtifactVersionFromUrl() {
  try {
    const url = new URL(window.location.href);
    const raw = url.searchParams.get("v");
    if (raw === null) return null;
    url.searchParams.delete("v");
    window.history.replaceState({}, "", url.toString());
    if (!/^[1-9][0-9]{0,9}$/.test(raw)) return null;
    const n = Number(raw);
    return n <= ARTIFACT_VERSION_MAX ? n : null;
  } catch (_) {
    return null;
  }
}

/** `&comment=<thread id>` next to `?artifact=` — the detail page's
 * "Incorporate into a new version" on an open comment (#2983). Only the ID is
 * read; the request it pre-fills is built from the comment the page fetches
 * (chat_fold_comment.js), never from anything else in the URL. Consumed and
 * stripped the same way as `?artifact=`, so a reload never re-seeds it. */
function _takeFoldCommentIdFromUrl() {
  try {
    const url = new URL(window.location.href);
    const id = url.searchParams.get("comment");
    if (!id) return null;
    url.searchParams.delete("comment");
    window.history.replaceState({}, "", url.toString());
    return id;
  } catch (_) {
    return null;
  }
}

const ACTION_PREVIEW_PARAMS = ["action_preview", "artifact", "action"];
const ACTION_PREVIEW_CONFLICTS = ["session", "comment", "ask", "q", "agent"];

function _takeActionPreviewFromUrl() {
  try {
    const url = new URL(window.location.href);
    const preview = url.searchParams.get("action_preview");
    if (!preview) return null;
    const artifact = url.searchParams.get("artifact");
    const action = url.searchParams.get("action");
    const conflict = !artifact || !action || ACTION_PREVIEW_CONFLICTS.some((key) => url.searchParams.has(key));
    for (const key of [...ACTION_PREVIEW_PARAMS, ...ACTION_PREVIEW_CONFLICTS]) url.searchParams.delete(key);
    window.history.replaceState({}, "", url.toString());
    if (conflict) {
      _linkedQuestionPending = "";
      return { conflict: true };
    }
    return { artifact, action, preview };
  } catch (_) {
    return null;
  }
}

/** Keep ``?session=<id>`` in the address bar aligned with the OPEN
 * conversation (issue #1914) — refreshing re-reads this into
 * ``data-initial-session`` (chat.html) and reopens the same session instead
 * of landing on a brand-new "Untitled chat" every time.
 *
 * Same replaceState pattern as ``_takeAgentSlugFromUrl`` above: no
 * ``pushState`` (this page wires no ``popstate`` handling, so a history
 * entry per open would just be dead Back-button clutter), and every other
 * param (``?q=``, …) survives untouched since only the one key is ever
 * touched. Pass a falsy ``chatId`` to clear the param — used both when the
 * page resets to no session and when the open session has no turns yet (a
 * just-created "Untitled chat" must not become a refreshable/shareable
 * URL). */
function _syncSessionUrl(chatId) {
  try {
    const u = new URL(window.location.href);
    if (chatId) {
      u.searchParams.set("session", chatId);
      u.searchParams.delete("agent");
    } else {
      u.searchParams.delete("session");
    }
    window.history.replaceState({}, "", u.toString());
  } catch (_) {
    // Best-effort — a malformed location must never break the chat itself.
  }
}

// --- Agents in the chat window --------------------------------------------
// Which of the caller's agents a conversation runs AS. The runtime for this
// has existed since the agent-as-API work (`POST /api/chat/sessions` takes an
// `agent_slug`, and `chat_sessions.agent_id` has recorded the answer since
// v101). What was missing was never the plumbing — it was that the chat window
// never SAID who you were talking to.
//
// Two jobs, deliberately split, because a single control could not do both
// honestly. An agent is bound at session CREATION: its scope, memory notebook,
// pinned model and token budget are fixed for the life of the session, so
// nothing can re-target a conversation in progress.
//
//   • CHOOSING  → #chat-agent-select, one small selector under the composer,
//     empty state only. Picking starts a NEW session as that agent, which is
//     the only thing that was ever possible. An empty session is not a dead
//     end: starting another just spawns it, `newChat` releases the one being
//     left, and `ChatManager.create_session` soft-archives the orphan (the
//     same GC that keeps repeated "+ New chat" clicks from littering the
//     sidebar).
//   • SAYING WHO → the hero (#chat-agent-intro) before the first turn, and
//     #chat-thread-agent for the life of the thread after it. Only for an
//     agent the caller named; the default agent is the plain chat and carries
//     no badge at all.
//
// Two shapes were tried and rejected before this one, and both failures are
// worth keeping. A pill INSIDE the composer beside Send, labelled "Default":
// it named the mechanism rather than an identity, and its position promised it
// adjusted the message being composed when clicking it in fact abandoned that
// session for a new one. Then a ROW OF CHIPS under the composer, one per
// agent: right for three, wrong for fifteen — it grew with the list, wrapped
// over the composer it was meant to sit under, and needed a cap and a "+11
// more" link, which is a list apologising for being a list. A selector's
// footprint does not depend on how many agents exist.

/** Resolves when the /api/v1/agents fetch has settled (successfully or not).
 * `loadAndRenderHistory` awaits it before looking up an agent's greeting: the
 * `/chat?agent=<slug>` deep link and a pick from the selector both open a
 * session within
 * the same tick as the fetch, and without this the greeting silently lost the
 * race about as often as it won it. */
let _agentsLoaded = Promise.resolve();

/** The caller's OWN agents, newest-listed-first as the API returns them.
 * Agents merely SHARED with them live in `_runnableAgents` (`mine === false`)
 * and get their own "Shared with you" group in the picker. A shared agent is
 * addressed by its id, never its slug (see `_agentPostKey`): the slug is only
 * unique inside its owner's namespace. */
let _agentsCache = [];
let _runnableAgents = [];
/** Every row the caller may run, drafts included. Only identity lookups read
 * it (`_agentById`): a draft is kept out of the picker, but a chat opened on
 * one from its About page still has to show whose agent it is. */
let _knownAgents = [];
/** `agents.id` this conversation runs as — null before any session opens. */
let _currentAgentId = null;
/** Whether the open conversation has any turns yet. Drives the disabled
 * state: the rule is "has this conversation started", not "does a session row
 * exist", because a session row exists the moment you click "+ New chat". */
let _sessionHasTurns = false;

/** Whether we have actually SEEN this conversation's history and it was
 * empty — not merely "we have not seen a turn yet".
 *
 * `_sessionHasTurns` conflates two different states, and one of the two
 * places that reads it must not: `_releaseEmptyCurrentSession` archives the
 * conversation we are leaving, and a conversation whose history request
 * FAILED (offline, a 500, a superseded open) looks exactly like an empty one
 * through that flag. It archived real conversations for that reason — they
 * left the history rail while their transcript kept growing, recoverable
 * only via /chats → Archived → Restore, if you knew to look.
 *
 * So: `false` means "empty, unknown, or unreadable" and only a successful
 * history fetch of zero messages sets it. Archiving needs proof, not the
 * absence of contrary evidence. */
let _sessionEmptyConfirmed = false;

/** A frame just proved this conversation is under way — so it is no longer a
 * candidate for `_releaseEmptyCurrentSession`.
 *
 * `_sessionEmptyConfirmed` records what the history fetch saw at ONE moment,
 * and turns can start without this tab sending anything: in a co-drive session
 * the peer's first message begins a shared turn, and the frames of it stream in
 * here. Without this the flag stayed true through the whole turn, and this
 * tab's next "+ New chat" archived — and killed — a conversation somebody else
 * was in the middle of (Devin review on this PR). The local-send path clears it
 * through `_markConversationStarted`; this is the same statement for turns we
 * did not start.
 *
 * Cheap enough to call per token: `_markConversationStarted` only re-asserts
 * flags, the thread title and the `?session=` param, all idempotent. */
function _noteIncomingActivity() {
  if (_sessionHasTurns && !_sessionEmptyConfirmed) return;
  _markConversationStarted();
  _claimComposerDraft(currentChatId);
}

/** The conversation has started: settle the agent AND raise the thread
 * header.
 *
 * These were two independent decisions and they disagreed. `openSession`
 * titled every session it opened — "Untitled chat" when there was nothing
 * better — which put `.has-thread` on the shell and swapped the centred
 * empty-state layout for the conversation one. But switching agent on an
 * empty dashboard goes through `newChat()` to get a session for the new
 * agent, so picking an agent redrew the page as a conversation that did not
 * exist: thread header, Copy transcript, composer pushed to the foot, and
 * the dashboard still sitting there underneath.
 *
 * The distinction the agent code already drew is the right one everywhere —
 * "has this conversation started", not "does a session row exist" — so the
 * header is driven from here too, and a session with no turns keeps the
 * empty-state layout it had before the switch. */
/** The composer's invitation inside a conversation a SCHEDULE started: the
 *  instance-wide one ("Ask how to get Agnes set up…" for an admin mid-setup,
 *  else "Ask a question…") reads as if the reader opened a fresh chat, when
 *  they came to reply to a run — often to answer the question it asked.
 *  Every other conversation gets the page's own placeholder back. */
function _syncComposerForRun(meta) {
  const ta = $("chat-input");
  if (!ta) return;
  const scheduled = !!(meta && meta.unattended);
  if (scheduled) {
    if (!("runPlaceholderSaved" in ta.dataset)) ta.dataset.runPlaceholderSaved = _composerPlaceholder(ta);
    _setComposerPlaceholder(ta, meta.agent_name ? `Reply to ${meta.agent_name}…` : "Reply…");
  } else if ("runPlaceholderSaved" in ta.dataset) {
    _setComposerPlaceholder(ta, ta.dataset.runPlaceholderSaved);
    delete ta.dataset.runPlaceholderSaved;
  }
}

function _composerPlaceholder(ta) {
  return ta.dataset.decisionPlaceholderSaved ?? ta.placeholder;
}

function _setComposerPlaceholder(ta, text) {
  if ("topicPlaceholderSaved" in ta.dataset) ta.dataset.topicPlaceholderSaved = text;
  else if ("decisionPlaceholderSaved" in ta.dataset) ta.dataset.decisionPlaceholderSaved = text;
  else ta.placeholder = text;
}

function _markConversationStarted() {
  _settleMemoryChoice();
  _sessionHasTurns = true;
  _sessionEmptyConfirmed = false;
  _syncMemoryControl();
  // A started conversation offers no starter chips (issue #2983).
  _syncArtifactStarterChips(null);
  _syncAgentIdentity();
  const meta = _sessionsCache.find(s => s.id === currentChatId);
  _syncComposerForRun(meta);
  setThreadTitle(meta && meta.title ? meta.title : "Untitled chat");
  // #1914: the moment a conversation has a turn is the moment it deserves a
  // refreshable URL. Reads `currentChatId` rather than taking a parameter —
  // every caller (loadAndRenderHistory's history>0 branch, submitUserMessage's
  // pre/post-send calls) has already settled it by the time this runs.
  _syncSessionUrl(currentChatId);
}

/** The inverse: no turns, so the empty-state dashboard and its selector, and
 * no thread chrome for a transcript that does not exist yet. */
function _markConversationNotStarted() {
  _sessionHasTurns = false;
  _syncMemoryControl();
  _syncComposerForRun(null);
  _syncAgentIdentity();
  setThreadTitle(null);
  // The empty state comes back whole: a Discuss conversation whose first
  // send never started gets the Editor's suggested questions again (issue
  // #2983) — `_markConversationStarted` cleared them before the send.
  _syncArtifactStarterChips(_sessionsCache.find(s => s.id === currentChatId) || null);
}

/** The name to show for an agent. User-authored, so every caller writes it
 *  with textContent.
 *
 *  The seeded default agent is literally named "Default", which answers "who
 *  am I talking to?" with the mechanism rather than an identity. Nothing
 *  displays it any more — the default agent IS the plain chat, and the plain
 *  chat says nothing about agents at all — so this only ever has to name the
 *  ones a person built and named themselves. */
function _agentLabel(a) {
  if (!a) return "";
  return a.name || "Untitled agent";
}

function _callableAgent() {
  if (_boundDiscussMeta()) return null;
  const agent = _selectedAgent();
  if (!agent || !agent.voice_enabled || !agent.slug) return null;
  const voice = window.AgnesVoiceCall;
  return voice && voice.available() ? agent : null;
}

window.addEventListener("agnes:voice-call", (ev) => {
  _voiceRefresh.onVoiceFrame((ev && ev.detail) || {});
});

function _syncCallButton() {
  const btn = $("chat-call-btn");
  if (!btn) return;
  if (!btn.dataset.bound) {
    btn.dataset.bound = "1";
    btn.addEventListener("click", () => {
      const key = btn.getAttribute("data-ag-call");
      if (key && window.AgnesVoiceCall) {
        const chatSessionId = _sessionHasTurns && currentChatId ? currentChatId : null;
        window.AgnesVoiceCall.start(key, btn.getAttribute("data-ag-call-name"), { chatSessionId });
      }
    });
  }
  const agent = _callableAgent();
  btn.hidden = !agent;
  if (!agent) {
    btn.removeAttribute("data-ag-call");
    return;
  }
  const name = _agentLabel(agent);
  btn.setAttribute("data-ag-call", _agentPostKey(agent));
  btn.setAttribute("data-ag-call-name", name);
  btn.setAttribute("aria-label", `Call ${name}`);
  btn.title = `Call ${name}`;
}

function _agentById(id) {
  if (!id) return null;
  return _agentsCache.find(a => a.id === id) || _runnableAgents.find(a => a.id === id) || _knownAgents.find(a => a.id === id) || null;
}

function _defaultAgent() {
  return _agentsCache.find(a => a.is_default) || null;
}

/** The agent this conversation runs as, IF it is one worth announcing.
 *
 * Null for the default agent and null when the list has not loaded — both mean
 * "show nothing", and they mean it for the same reason: the unmarked state is
 * the plain chat, so an unknown agent degrades into it rather than into a
 * half-populated banner. */
function _namedAgentForSession() {
  const a = _agentById(_currentAgentId);
  if (!a || a.is_default) return null;
  return a;
}

/** Say WHO this conversation is with — in the hero before it starts, and in
 * the thread header once it has.
 *
 * This replaced a pill in the composer, and the placement is the whole fix.
 * Arriving through an agent's own front door (its Chat button, or a starter
 * chip) used to look identical to arriving at the general chat: the only
 * evidence was a small control that read as a settings switch, so people came
 * through the door and never saw that they had. Now the agent's name is the
 * heading, in the slot the generic heading was using — same size, same place,
 * more specific claim — and it follows the conversation into the header.
 *
 * The default agent gets NOTHING, in either state. Badging the ordinary case
 * is how a badge stops being read. */
function _syncAgentIdentity() {
  _loadSharedAgentTools(_selectedAgent());
  // The HERO is the identity now, in every state — see `_renderAgentHero`.
  // This function used to fill a separate "You're chatting with X agent" block
  // (`#chat-agent-intro`) that existed only for a non-default agent and only
  // before the first turn, so the page had two ways to say who was answering
  // and neither said it in the ordinary case. That block is gone; what is left
  // here is the THREAD badge, which is a different job: it carries the binding
  // for the life of a conversation, once the hero is off screen.
  _renderAgentHero();
  _syncMemoryControl();
  _syncCallButton();
  const sharedMeta = $("chat-thread-agent-meta");
  if (sharedMeta) {
    const sharedNow = _boundDiscussMeta() ? null : _namedAgentForSession();
    sharedMeta.hidden = !(sharedNow && _paintSharedAgentLine(sharedMeta, sharedNow));
  }
  const badge = $("chat-thread-agent");
  if (!badge) return;
  if (_boundDiscussMeta()) {
    badge.textContent = ARTIFACT_BOUND_AGENT_LABEL;
    badge.title = "This conversation answers from the artifact's own instructions";
    _paintAgentPanelOpener(badge, null);
    badge.hidden = false;
    badge.classList.remove("is-plain", "is-gone");
    _syncTitleOpener();
    return;
  }
  const agent = _namedAgentForSession();
  const name = _agentLabel(agent);

  // The DEFAULT agent is named here too. It used to be the one
  // conversation that said nothing about who was answering, on the reasoning
  // that badging the ordinary case is how a badge stops being read — sound,
  // and it produced a product where most conversations had no visible author
  // at all. The fix is not to make the common case louder but to give it its
  // own register: a neutral glyph and the instance's name, against the agent
  // accent and a monogram for one you built. See agent_mark.css.
  const meta = _agentIdentityMeta(_sessionsCache.find(s => s.id === currentChatId));
  _paintAgentPanelOpener(badge, meta);
  badge.textContent = "";
  // Cleared on EVERY pass, not only in the branch that sets them: switching
  // from a removed agent's conversation into one the fallback below handles
  // would otherwise leave that conversation wearing `is-gone`.
  badge.classList.remove("is-plain", "is-gone");
  if (meta && window.agentMark) {
    // `register` rather than `el` here: the list wants an empty tile to keep
    // its left edge straight, but a CHIP with nothing to say is hidden
    // outright below, and an invisible box inside it is just litter.
    if (window.agentMark.register(meta)) {
      const chip = window.agentMark.el(meta);
      chip.dataset.agentAvatarFace = "always";
      badge.appendChild(chip);
    }
    const who = window.agentMark.label(meta, window.agentMark.brand());
    // textContent, not a template into innerHTML: the name is user-authored.
    const name = document.createElement("span");
    name.className = "cloud-chat-thread-agent-name";
    name.textContent = who;
    badge.appendChild(name);
    badge.title = meta.agent_deleted
      ? `${meta.agent_name} has been removed — this is what it answered before it was`
      : `This conversation runs as ${who} — start a new chat to talk to someone else`;
    badge.hidden = !who;
    _paintMessageAvatars();
    badge.classList.toggle("is-plain", !!meta.agent_is_default);
    badge.classList.toggle("is-gone", !!meta.agent_deleted);
    _syncThreadAgentState();
  } else {
    // No cached row yet (a session opened before the list settled): fall back
    // to the named-agent path this had before, which at worst says nothing.
    badge.textContent = name;
    badge.title = agent ? `This conversation runs as ${name} — start a new chat to talk to someone else` : "";
    badge.hidden = !agent;
  }
  _syncTitleOpener();
}

function _agentIdentityMeta(meta) {
  if (!meta || !meta.agent_id || meta.agent_name || meta.agent_is_default || meta.agent_unresolved) return meta;
  const row = window.railAgents ? window.railAgents.rowForSession(meta.id) : null;
  const agent = _agentById(meta.agent_id);
  const name = (row && row.agent_name) || (agent && agent.name) || "";
  if (!name) return meta;
  return {
    ...meta,
    agent_name: name,
    agent_initials: (row && row.agent_initials) || (agent && agent.initials) || "",
    agent_is_default: !!((row && row.is_default) || (agent && agent.is_default)),
  };
}

function _syncAgentPanelButton() {
  const btn = $("chat-agent-panel-open");
  if (!btn) return;
  if (!_agentPanelEnabled()) {
    btn.hidden = true;
    return;
  }
  const agentId = ($("chat-thread-title")?.dataset.agentPanel) || ($("chat-thread-agent")?.dataset.agentPanel) || "";
  btn.hidden = !agentId;
  if (agentId) btn.dataset.agentPanel = agentId;
  else delete btn.dataset.agentPanel;
}

function _syncTitleOpener() {
  const badge = $("chat-thread-agent");
  const title = $("chat-thread-title");
  if (!badge || !title) return;
  try {
    return _syncTitleOpenerNodes(badge, title);
  } finally {
    _syncAgentPanelButton();
  }
}

function _syncTitleOpenerNodes(badge, title) {
  const agentId = _agentPanelEnabled() ? badge.dataset.agentPanel || "" : "";
  const nameNode = badge.querySelector(".cloud-chat-thread-agent-name");
  const who = nameNode ? nameNode.textContent.trim() : "";
  const same = !!agentId && !!who && title.textContent.trim() === who;
  if (same) {
    title.dataset.agentPanel = agentId;
    title.setAttribute("role", "button");
    title.tabIndex = 0;
    badge.hidden = true;
    badge.dataset.titleOpener = "1";
    return;
  }
  delete title.dataset.agentPanel;
  title.removeAttribute("role");
  title.removeAttribute("tabindex");
  if (badge.dataset.titleOpener === "1" && who) badge.hidden = false;
  delete badge.dataset.titleOpener;
}

const AGENT_PANEL_ISLAND = '[data-agnes-island="agent-panel"]';

function _agentPanelEnabled() {
  return !!document.querySelector('[data-agnes-island="agent-panel"]');
}

function _agentPanelReady() {
  return !!document.querySelector(AGENT_PANEL_ISLAND + "[data-ready]");
}

let _pendingAgentPanel = null;

function _cancelPendingAgentPanel() {
  if (!_pendingAgentPanel) return;
  clearInterval(_pendingAgentPanel.timer);
  _pendingAgentPanel = null;
}

document.addEventListener("agnes:agent-panel-close", _cancelPendingAgentPanel);

function _openAgentPanel(agentId, fallbackHref) {
  if (!agentId) return;
  const send = () => document.dispatchEvent(new CustomEvent("agnes:agent-panel-open", { detail: { agentId } }));
  const fallBack = () => window.location.assign(fallbackHref || `/agents?open=${encodeURIComponent(agentId)}`);
  if (_agentPanelReady()) {
    send();
    return;
  }
  if (!document.querySelector(AGENT_PANEL_ISLAND) || !document.querySelector('script[src*="agent-panel"]')) {
    fallBack();
    return;
  }
  _cancelPendingAgentPanel();
  let waited = 0;
  const timer = setInterval(() => {
    waited += 100;
    if (_agentPanelReady()) {
      _cancelPendingAgentPanel();
      send();
    } else if (waited >= 3000) {
      _cancelPendingAgentPanel();
      fallBack();
    }
  }, 100);
  _pendingAgentPanel = { agentId, timer };
}

function _paintAgentPanelOpener(badge, meta) {
  const agentId =
    _agentPanelEnabled() && meta && meta.agent_id && !meta.agent_is_default && !meta.agent_deleted
      ? meta.agent_id
      : null;
  if (agentId) {
    badge.dataset.agentPanel = agentId;
    badge.setAttribute("role", "button");
    badge.tabIndex = 0;
  } else {
    delete badge.dataset.agentPanel;
    badge.removeAttribute("role");
    badge.removeAttribute("tabindex");
  }
  if (_pendingAgentPanel && _pendingAgentPanel.agentId !== agentId) _cancelPendingAgentPanel();
  _syncAgentPanelButton();
  document.dispatchEvent(new CustomEvent("agnes:agent-panel-context", { detail: { agentId } }));
}

(function _wireAgentPanelButton() {
  const btn = document.getElementById("chat-agent-panel-open");
  if (btn) btn.addEventListener("click", () => _openAgentPanel(btn.dataset.agentPanel));
})();

(function _wireAgentPanelOpener() {
  for (const id of ["chat-thread-agent", "chat-thread-title"]) {
    const node = document.getElementById(id);
    if (!node) continue;
    const open = () => _openAgentPanel(node.dataset.agentPanel);
    node.addEventListener("click", () => {
      if (node.dataset.agentPanel) open();
    });
    node.addEventListener("keydown", (e) => {
      if (!node.dataset.agentPanel || (e.key !== "Enter" && e.key !== " ")) return;
      e.preventDefault();
      open();
    });
  }
})();

/** The caller's named agents, most recently talked to first.
 *
 * Ranked by their own last conversation with each — read off the sidebar
 * cache, which already carries `agent_id` and `last_message_at` — then the
 * ones they have never chatted with, in the order the API returned. With
 * fifteen agents the panel scrolls, so what it puts at the top is the whole
 * question, and "the ones you were just talking to" beats both alphabetical
 * and creation order. */
function _rankedNamedAgents() {
  return _rankByRecency(_agentsCache.filter(a => !a.is_default && a.slug));
}

/** `ownership` sits under `card` on real API rows; older shapes put it on the row. */
function _agentOwnership(a) {
  return (a && (a.ownership || (a.card && a.card.ownership))) || {};
}

function _sharedOwnerName(a) {
  return (a && a.owner_name) || _agentOwnership(a).owner_name || "";
}

/** Ready agents other people built that the caller can use, ranked the same
 * way as their own. Drafts never reach `_runnableAgents` (see `_refreshAgents`). */
function _rankedSharedAgents() {
  return _rankByRecency(
    _runnableAgents.filter(a => a.mine === false && !a.is_default && a.slug)
  );
}

/** What `newChat` posts as `agent_slug` for this agent. The server resolves it
 * in the caller's own slug namespace first and falls back to an agent id, so a
 * shared agent must go by id: a slug could collide with one of the caller's
 * own. This is exactly what the `/chat?agent=<id>` deep link sends. */
function _agentPostKey(a) {
  if (!a) return null;
  return a.mine === false ? (a.id || null) : (a.slug || null);
}

function _rankByRecency(named) {
  const lastSeen = new Map();
  for (const sess of _sessionsCache) {
    if (!sess.agent_id) continue;
    const at = sess.last_message_at || sess.started_at || "";
    const prev = lastSeen.get(sess.agent_id);
    if (prev === undefined || at > prev) lastSeen.set(sess.agent_id, at);
  }
  return named.slice().sort((a, b) => {
    const av = lastSeen.get(a.id);
    const bv = lastSeen.get(b.id);
    if (av && bv) return av < bv ? 1 : av > bv ? -1 : 0;
    if (av) return -1;
    if (bv) return 1;
    return 0;  // neither has been chatted with: keep the API's own order
  });
}

/** Above this many rows the panel grows a filter. Below it, a search box over
 *  five names is furniture. */
const AGENT_FILTER_THRESHOLD = 8;

/** Every agent the selector offers: the default first, under the instance's
 * own name, then the named ones by recency.
 *
 * The default entry does NOT depend on its row existing. That row is seeded
 * lazily — on the owner's first session as the default — so a caller whose
 * sessions have all been with named agents has none, and building the entry
 * from the cache alone would drop the way back in exactly the state that needs
 * it. A slugless entry falls through to `newChat()` with no agent, the same
 * request "+ New chat" makes, which seeds the row on its way through. */
function _agentSelectRows() {
  const wrap = $("chat-agent-select");
  const brand = (wrap && wrap.dataset.brand) || "Agnes";
  const dflt = _defaultAgent() || {is_default: true, id: null, slug: null};
  return [{...dflt, _label: brand}].concat(
    _rankedNamedAgents().map(a => ({...a, _label: _agentLabel(a)})),
    _rankedSharedAgents().map(a => ({...a, _label: _agentLabel(a), _shared: true}))
  );
}

function _closeAgentSelect() {
  const btn = $("chat-agent-select-btn");
  const menu = $("chat-agent-select-menu");
  if (!btn || !menu) return;
  menu.hidden = true;
  btn.classList.remove("is-open");
  btn.setAttribute("aria-expanded", "false");
}

/** Paint the panel. `filter` is the caller's typing, matched against name and
 * role — the role is what makes a name findable to someone who named an agent
 * for its subject rather than its job. */
function _renderAgentSelectMenu(filter) {
  const list = $("chat-agent-select-list");
  if (!list) return;
  const q = (filter || "").trim().toLowerCase();
  const rows = _agentSelectRows().filter(a => {
    if (!q) return true;
    const owner = a._shared ? _sharedOwnerName(a) : "";
    return `${a._label} ${a.role || ""} ${owner}`.toLowerCase().includes(q);
  });
  // What the landing is SHOWING, which before the first turn is the pick —
  // `_namedAgentForSession()` here ticked the session's own agent, so an
  // uncommitted pick left the panel disagreeing with the hero above it.
  const currentId = (_selectedAgent() || {}).id || null;
  list.innerHTML = "";
  if (!rows.length) {
    const none = document.createElement("li");
    none.className = "cloud-chat-agent-select-empty";
    none.textContent = "No agent matches that.";
    list.appendChild(none);
    return;
  }
  // Shared rows go under a heading in their own group. The heading is not an
  // option: no tabindex, `role="presentation"`, and the group is labelled by
  // it, so Tab and screen readers move between agents only.
  let sharedList = null;
  let ownList = null;
  let firstOption = null;
  let anyCurrent = false;
  for (const a of rows) {
    const li = document.createElement("li");
    li.className = "cloud-chat-agent-select-item";
    li.setAttribute("role", "option");
    const isCurrent = a.is_default ? currentId === null : a.id === currentId;
    li.tabIndex = isCurrent ? 0 : -1;
    li.dataset.agentKey = a.is_default ? "" : String(a.id);
    if (!firstOption) firstOption = li;
    if (isCurrent) anyCurrent = true;
    li.setAttribute("aria-selected", isCurrent ? "true" : "false");
    if (isCurrent) li.classList.add("is-current");

    const tick = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    tick.setAttribute("class", "cloud-chat-agent-select-tick");
    tick.setAttribute("viewBox", "0 0 24 24");
    tick.setAttribute("fill", "none");
    tick.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", "M5 13l4 4L19 7");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "2.4");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("stroke-linejoin", "round");
    tick.appendChild(path);

    const avatar = document.createElement("span");
    avatar.className = "cloud-chat-agent-select-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.dataset.agentAvatarSize = "28";
    avatar.dataset.agentAvatarKind = a.is_default ? "default" : "named";
    avatar.dataset.agentAvatar = a.is_default ? "" : a.id;
    li.appendChild(avatar);

    // textContent throughout — name and role are user-authored, and this panel
    // is rebuilt from the API on every open.
    const text = document.createElement("span");
    text.className = "cloud-chat-agent-select-item-text";
    const name = document.createElement("span");
    name.className = "cloud-chat-agent-select-item-name";
    name.textContent = a._label;
    text.appendChild(name);
    const hint = a.is_default
      ? `The general chat — delegates to your other agents`
      : (a._shared ? _sharedOwnerName(a) : (a.role || ""));
    if (hint) {
      const role = document.createElement("span");
      role.className = "cloud-chat-agent-select-item-role";
      role.textContent = hint;
      text.appendChild(role);
    }
    // Whether this agent can answer from data AT ALL, marked before the click.
    // The panel had name and role only, so picking an agent whose package was
    // deleted, emptied, un-granted or whose source is down looked identical to
    // picking a working one, and the reader found out afterwards — from a
    // recomposed page with no suggestions and a note explaining why. The state
    // is already embedded per slug for the hero; this reads the same blob.
    const blocked = AGENT_BLOCKED_STATES[((_reachFor(a.slug) || {}).state) || ""];
    if (blocked) {
      const flag = document.createElement("span");
      flag.className = "cloud-chat-agent-select-item-flag";
      flag.textContent = blocked;
      text.appendChild(flag);
      li.classList.add("is-blocked");
    }
    li.appendChild(text);
    li.appendChild(tick);

    const choose = () => {
      _closeAgentSelect();
      if (!a.is_default && a.id) {
        _openAgentConversationOrFail(_agentPostKey(a));
        return;
      }
      // HOLD the choice; do not spend a session on it.
      //
      // This used to call `newChat(slug)` — a POST, immediately, per click. So
      // the one obvious thing to do with an agent picker (try three, see which
      // fits) cost three sessions in about four seconds and the concurrency cap
      // refused the third, and that cost is why the control had to be small and
      // apologetic in the first place. `ensureWsReady` already creates the
      // session lazily on the first send, so the slug can simply wait there.
      //
      // Nothing is bound until a message goes: the empty state recomposes for
      // the agent, and `chat_sessions.agent_id` is still written exactly once,
      // at the INSERT the first message triggers.
      _pendingAgentSlug = _agentPostKey(a);
      _pendingAgentId = a.is_default ? null : a.id;
      _pendingAgentPicked = true;
      _setAgentRefusal(false);
      _syncAgentSelect();
      _syncMemoryControl();
      _renderAgentHero({ animate: true });
      if (typeof _syncCallButton === "function") _syncCallButton();
    };
    li.addEventListener("click", choose);
    li.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        choose();
        const trigger = $("chat-agent-select-btn");
        if (trigger) trigger.focus();
      }
    });
    if (a._shared) {
      if (!sharedList) {
        const group = document.createElement("li");
        group.setAttribute("role", "presentation");
        group.className = "cloud-chat-agent-select-group";
        const head = document.createElement("span");
        head.id = "chat-agent-select-shared-head";
        head.className = "cloud-chat-agent-select-group-head";
        head.textContent = "Shared with you";
        sharedList = document.createElement("ul");
        sharedList.className = "cloud-chat-agent-select-group-list";
        sharedList.setAttribute("role", "group");
        sharedList.setAttribute("aria-labelledby", head.id);
        group.appendChild(head);
        group.appendChild(sharedList);
        list.appendChild(group);
      }
      sharedList.appendChild(li);
    } else {
      if (!a.is_default) {
        if (!ownList) {
          const group = document.createElement("li");
          group.setAttribute("role", "presentation");
          group.className = "cloud-chat-agent-select-group";
          const head = document.createElement("span");
          head.id = "chat-agent-select-own-head";
          head.className = "cloud-chat-agent-select-group-head cloud-chat-agent-select-own-head";
          head.textContent = "Your agents";
          ownList = document.createElement("ul");
          ownList.className = "cloud-chat-agent-select-group-list";
          ownList.setAttribute("role", "group");
          ownList.setAttribute("aria-labelledby", head.id);
          group.appendChild(head);
          group.appendChild(ownList);
          list.appendChild(group);
        }
        ownList.appendChild(li);
      } else {
        list.appendChild(li);
      }
    }
  }
  if (firstOption && !anyCurrent) firstOption.tabIndex = 0;
}

function _agentSelectOptions() {
  const list = $("chat-agent-select-list");
  return list ? Array.from(list.querySelectorAll('[role="option"]')) : [];
}

function _focusAgentOption(option) {
  if (!option) return;
  for (const o of _agentSelectOptions()) o.tabIndex = o === option ? 0 : -1;
  option.focus();
}

let _agentTypeahead = "";
let _agentTypeaheadAt = 0;

function _onAgentListKey(e) {
  const options = _agentSelectOptions();
  const at = options.indexOf(document.activeElement);
  if (at < 0) return;
  const filter = $("chat-agent-select-filter");
  if (e.key === "ArrowDown") {
    e.preventDefault();
    _focusAgentOption(options[Math.min(at + 1, options.length - 1)]);
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    if (at === 0 && filter && !filter.hidden) filter.focus();
    else _focusAgentOption(options[Math.max(at - 1, 0)]);
  } else if (e.key === "Home") {
    e.preventDefault();
    _focusAgentOption(options[0]);
  } else if (e.key === "End") {
    e.preventDefault();
    _focusAgentOption(options[options.length - 1]);
  } else if (e.key === "Tab") {
    _closeAgentSelect();
  } else if (e.key.length === 1 && e.key !== " " && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const now = Date.now();
    _agentTypeahead = (now - _agentTypeaheadAt > 700 ? "" : _agentTypeahead) + e.key.toLowerCase();
    _agentTypeaheadAt = now;
    const nameOf = o => (o.querySelector(".cloud-chat-agent-select-item-name") || o).textContent.trim().toLowerCase();
    const query = /^(.)\1+$/.test(_agentTypeahead) ? _agentTypeahead[0] : _agentTypeahead;
    const from = query.length > 1 ? at : at + 1;
    const ordered = options.slice(from).concat(options.slice(0, from));
    const hit = ordered.find(o => nameOf(o).startsWith(query));
    if (hit) _focusAgentOption(hit);
  }
}

/** The selector's own state: whether it shows at all, and what the button says.
 *
 * Hidden unless the caller has at least one agent they BUILT — a control whose
 * only entry is the agent the composer already talks to cannot change
 * anything, which is most instances on day one. */
function _paintTopicDescription(desc, agent) {
  const topic = _agentConvDetail && _agentConvDetail.topic;
  if (topic) document.body.dataset.agentTopic = "1";
  else delete document.body.dataset.agentTopic;
  if (!desc) return;
  if (!topic) {
    if (desc.dataset.topic === "1") {
      delete desc.dataset.topic;
      desc.textContent = (agent && agent.role) || desc.dataset.fallback || "";
    }
    return;
  }
  const who = agent ? _agentLabel(agent) : "this agent";
  desc.dataset.topic = "1";
  desc.textContent = topic.closed
    ? `This topic with ${who} is done. Reopen it to write here again.`
    : `Your own thread with ${who}, kept apart from the main conversation. Start it with a question or a task.`;
}

function _syncAgentSelect() {
  const wrap = $("chat-agent-select");
  const label = $("chat-agent-select-label");
  if (!wrap || !label) return;
  if (_boundDiscussMeta()) {
    _closeAgentSelect();
    wrap.hidden = true;
    return;
  }
  // ALWAYS rendered — this element is the page's identity as well as its
  // control, and the identity is true whether or not there is an alternative.
  // It used to hide itself below two agents, which was right while "who" and
  // "how do I change it" lived in different elements and this was only the
  // second; now hiding it would take the heading with it. With nothing to
  // choose it renders as TEXT (`is-static` drops the caret and the hover), so
  // it never offers a menu of one.
  wrap.hidden = false;
  const rows = _agentSelectRows();
  const canChoose = rows.length > 1 && !_agentConvDetail;
  wrap.classList.toggle("is-static", !canChoose);
  const btn = $("chat-agent-select-btn");
  if (btn) {
    btn.disabled = !canChoose;
    if (canChoose) btn.setAttribute("aria-haspopup", "listbox");
    else btn.removeAttribute("aria-haspopup");
  }
  if (!canChoose) _closeAgentSelect();
  const brand = wrap.dataset.brand || "Agnes";
  const current = _selectedAgent();
  const topic = _agentConvDetail && _agentConvDetail.topic;
  label.textContent = topic ? topic.title : current ? _agentLabel(current) : brand;
  if (btn) {
    btn.title = canChoose ? "Choose which agent to chat with" : "";
  }
}

/** The agent the empty state is showing: the one bound to an open session
 *  once there is one, otherwise the one the reader picked and has not sent to
 *  yet. `null` is the default agent — the plain chat.
 *
 *  Two sources because the empty state and a live thread answer the question
 *  differently: mid-conversation the binding is a fact (`_currentAgentId`,
 *  fixed at session creation), and before it the binding is an intention. */
function _selectedAgent() {
  // A pick outranks the session UNTIL the conversation starts.
  //
  // "+ New chat" and `/chat?agent=` both spend a session eagerly, so the
  // landing very often renders over a session row that already exists. Read
  // naively, `currentChatId` then means "the binding is a fact" and a pick made
  // on that landing is invisible — the hero kept naming the default agent while
  // the reader was looking at the one they had just chosen (review on #2389).
  //
  // `_sessionHasTurns` is the distinction that was already right everywhere
  // else in this file: a session ROW is not a conversation. Until it has a
  // turn, the reader is still on the landing and the binding is an intention.
  if (!_sessionHasTurns && _pendingAgentPicked) {
    return _pendingAgentId ? _agentById(_pendingAgentId) : null;
  }
  const live = _namedAgentForSession();
  if (live) return live;
  if (currentChatId) return null; // a live session on the DEFAULT agent
  return _pendingAgentId ? _agentById(_pendingAgentId) : null;
}

/** Would starting from this landing go to a DIFFERENT agent than the session
 *  already sitting under it?
 *
 *  Compared on slug, which is what `newChat` posts, and normalised through the
 *  agents cache so the default agent compares equal however it was reached. An
 *  agent the cache cannot resolve reads as "different", which fails towards
 *  honouring the explicit pick rather than silently sending elsewhere. */
function _pendingPickChangesAgent() {
  if (_boundDiscussMeta()) return false;
  if (!_pendingAgentPicked) return false;
  const bound = _agentById(_currentAgentId);
  return _agentPostKey(bound) !== (_pendingAgentSlug || null);
}

/** What each agent REACHES, and the starters that follow — embedded at render
 *  by the /chat route (see `_chat_agent_reach`) so a switch recomposes without
 *  a round-trip. Read once; a missing slug simply has no scope to name. */
let _agentReach = null;
function _reachFor(slug) {
  if (_agentReach === null) {
    _agentReach = {};
    try {
      const el = document.getElementById("chat-agent-reach-data");
      if (el) _agentReach = JSON.parse(el.textContent) || {};
    } catch (_) { /* a bad blob must not take the landing down */ }
  }
  return (slug && _agentReach[slug]) || null;
}

/** Paint the hero for whichever agent is selected: name, description, what it
 *  can reach, and its own starters.
 *
 *  `animate` runs the RECOMPOSE — the orb and the composer never move, and the
 *  three things that change settle together rather than the page blinking
 *  between two layouts. The class is removed on the next frame so the
 *  transition has two states to run between.
 *
 *  Everything is written with textContent: names, roles and package names are
 *  user- and admin-authored. */
/** The capability snapshot, parsed once. `readCapabilitySnapshot` is called
 *  from boot and hands its result to the dashboard; the hero needs the same
 *  blob on every agent switch, and re-parsing it per switch is work with no
 *  new information in it — the blob is rendered with the page and never
 *  changes. */
let _capSnapshot;
function _capabilitySnapshot() {
  if (_capSnapshot === undefined) _capSnapshot = readCapabilitySnapshot();
  return _capSnapshot;
}

/** The agent states that mean "cannot answer from data right now", and the
 *  word the switcher marks them with. Short by necessity — it sits in a 272px
 *  row beside a name and a role — and the reach line says the whole sentence
 *  once the agent is selected. Keyed so an unknown state marks nothing rather
 *  than guessing. */
const AGENT_BLOCKED_STATES = {
  scope_gone: "no data",
  scope_empty: "no data",
  all_blocked: "data unavailable",
  all_revoked: "no access",
  // Not blocked — narrowed. The switcher marks it because picking it changes
  // what can be asked (the row's suggestions go away), and finding that out
  // by picking is what the marks exist to prevent.
  //
  // Which is why this map answers the SWITCHER's question ("is this worth a
  // mark?") and not the composer's ("can this agent answer from data?"). Read
  // as the second, a narrowed but perfectly working agent got the can't-reach
  // placeholder and lost its extras — see `AGENT_CANNOT_REACH_DATA`.
  scope_opaque: "specific tables",
};

/** The states in which the agent genuinely cannot answer from data.
 *
 *  `AGENT_BLOCKED_STATES` above is a different question wearing a similar
 *  name: it decides what the switcher MARKS, and marking a narrowed agent is
 *  right there because picking it changes what can be asked. Telling its
 *  reader the data is unavailable is not — a `scope_opaque` agent reaches
 *  tables this surface cannot name, which is a display limit, not an outage. */
const AGENT_CANNOT_REACH_DATA = new Set(
  Object.keys(AGENT_BLOCKED_STATES).filter(s => s !== "scope_opaque")
);

/** The reach line: what this agent can see, or why it can see nothing.
 *
 *  Seven outcomes, and they are not interchangeable — an agent nobody
 *  finished setting up, an agent whose packages were deleted, an agent whose
 *  credential expired and an agent whose reader lost the grant all show no
 *  suggestions, and the reader can only tell which from this line.
 *
 *  WHICH one it is comes from the server (`block.state`, resolved by
 *  `_chat_agent_state`); this function only renders it. The condition used to
 *  be re-derived here from whatever was at hand, which is how the client and
 *  the server came to disagree about what an empty starter list meant.
 *
 *  A blocked package is an infrastructure fact. An admin gets the names,
 *  because they can go and fix it. A member does not: they cannot act on it,
 *  and a landing page is not where someone learns that a source they have
 *  never heard of lost its token. They still get told the agent cannot
 *  answer, because the alternative — a named agent, a description and a
 *  silent empty page — reads as broken rather than as temporarily
 *  unavailable.
 *
 *  A REVOKED package is the one exception to that split, and it is the
 *  reader's own fact rather than the instance's: their grant on data this
 *  agent was pointed at is gone. Everyone is told, because it is about them
 *  and because it is the one cause that will not fix itself.
 *
 *  Everything is written with textContent: names, roles and package names are
 *  user- and admin-authored. */
/** What this instance calls itself, for copy that names the product.
 *
 *  Same source as the agent switcher's own label (`#chat-agent-select`'s
 *  `data-brand`, resolved server-side from `instance.brand`), so a
 *  white-labelled instance does not say "Agnes" in one sentence and its own
 *  name in the heading directly above it. "Agnes" when the node is absent,
 *  which is the topnav chat and every non-branded instance. */
function _brandName() {
  const wrap = document.getElementById("chat-agent-select");
  return (wrap && wrap.dataset && wrap.dataset.brand) || "Agnes";
}

function _speakerName() {
  const name = document.querySelector("#chat-thread-agent:not([hidden]) .cloud-chat-thread-agent-name");
  const who = name && name.textContent.trim();
  return who && !/· removed$/.test(who) ? who : _brandName();
}

let _threadWasBusy = false;

function _syncThreadAgentState() {
  const mark = document.querySelector("#chat-thread-agent .agent-mark");
  if (mark) mark.dataset.agentAvatarState = _turnInFlight ? "thinking" : "idle";
  _paintMessageAvatars();
  if (_threadWasBusy && !_turnInFlight) _beamLatestAnswer();
  _threadWasBusy = _turnInFlight;
}

function _beamLatestAnswer() {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const avatars = document.querySelectorAll("#chat-messages .msg-assistant:not(.is-thinking) .msg-agent-avatar .aura");
    const orb = avatars[avatars.length - 1];
    if (!orb) return;
    orb.classList.add("is-beaming");
    setTimeout(() => orb.classList.remove("is-beaming"), 2600);
  }));
}

function _threadAgentIdentity() {
  const mark = document.querySelector("#chat-thread-agent .agent-mark[data-agent-avatar-kind]");
  if (mark) return { id: mark.dataset.agentAvatar || "", kind: mark.dataset.agentAvatarKind };
  const agent = typeof _selectedAgent === "function" ? _selectedAgent() : null;
  if (agent && agent.id && !agent.is_default) return { id: agent.id, kind: "named" };
  return { id: "", kind: "default" };
}

function _paintAgentAvatarHost(host, who) {
  if (host.dataset.agentAvatar !== who.id) host.dataset.agentAvatar = who.id;
  if (host.dataset.agentAvatarKind !== who.kind) host.dataset.agentAvatarKind = who.kind;
}

function _paintMessageAvatars() {
  window.__agnesSpeaker = _speakerName();
  const who = _threadAgentIdentity();
  document.querySelectorAll("#chat-messages .msg-agent-avatar").forEach((host) => {
    _paintAgentAvatarHost(host, who);
    const state = host.closest(".msg.is-streaming") ? "responding" : "idle";
    if (!host.closest(".msg.is-thinking") && (host.dataset.agentAvatarState || "idle") !== state) host.dataset.agentAvatarState = state;
  });
  const waiting = document.querySelector("#chat-messages .msg.is-thinking .msg-agent-avatar");
  if (waiting) {
    const state = _activityHint && _activityHint.kind === "tool_input" ? "working" : "thinking";
    if (waiting.dataset.agentAvatarState !== state) waiting.dataset.agentAvatarState = state;
  }
}

function _paintConnectionIssues(reach, issues) {
  reach.textContent = "";
  reach.classList.add("is-note");
  const expired = issues.filter((i) => i.state === "expired");
  const shown = expired.length ? expired : issues;
  const s = document.createElement("span");
  s.className = "cld-reach-note";
  s.textContent = expired.length
    ? `${_listNames(shown)} sign-in expired`
    : `${_listNames(shown)} not connected`;
  reach.appendChild(s);
  const a = document.createElement("a");
  a.className = "cld-reach-act";
  a.href = shown[0].href;
  a.textContent = expired.length ? "Reconnect" : "Connect";
  reach.appendChild(a);
}

function _paintReach(reach, block) {
  reach.textContent = "";
  reach.classList.remove("is-note");
  const isAdmin = !!(_capabilitySnapshot() || {}).is_admin;
  const items = (block && block.reach) || [];
  const state = (block && block.state) || null;
  const unreadable = items.filter((i) => i.status === "source_unreadable");
  const revoked = items.filter((i) => i.status === "not_granted");
  const empty = items.filter((i) => i.status === "no_tables");
  const ready = items.filter((i) => i.status === "ready");
  // How many are withheld in TOTAL — the list of names is capped server-side,
  // because one dead connection can be pinned behind thirty packages and a
  // hero line is one sentence.
  const withheldTotal = (block && typeof block.blocked === "number")
    ? block.blocked
    : items.length - ready.length;

  const note = (text, link) => {
    reach.classList.add("is-note");
    const s = document.createElement("span");
    s.className = "cld-reach-note";
    s.textContent = text;
    reach.appendChild(s);
    if (link) {
      const a = document.createElement("a");
      a.className = "cld-reach-act";
      a.href = link.href;
      a.textContent = link.label;
      reach.appendChild(a);
    }
  };
  /** A marker beside the ready names: "X unavailable", or the count once
   *  naming them would be a paragraph. `kind` is the wording, because an
   *  empty package and an unreadable one are opposite messages — one is
   *  unfinished authoring, the other an outage. */
  const mark = (list, total, kind) => {
    if (!list.length) return;
    const s = document.createElement("span");
    s.className = "cld-reach-item is-blocked";
    const many = total > list.length;
    if (kind === "revoked") {
      s.textContent = many
        ? `${total} no longer shared with you`
        : `${_listNames(list)} no longer shared with you`;
    } else if (kind === "empty") {
      s.textContent = many ? `${total} still empty` : `${_listNames(list)} still empty`;
    } else {
      // "can't be read", not "unavailable". The chip sits in a row of things
      // the agent CAN reach, so a one-word adjective left the reader guessing
      // which of three unrelated things had happened — the package is gone,
      // their access is gone, or the source is down — and it is the third.
      // Same words as the sentence the all-blocked state shows, so the two
      // readings of one fact match.
      s.textContent = many
        // "can't be read" was asked what it meant twice by the person who
        // commissioned this page, which is the whole evidence needed. The
        // failure is always the same one — `readable_connection_ids()`
        // excludes a connection with no stored secret and no `token_env`, so
        // there is no working credential for it — and "can't sign in to" is
        // that, in words a business reader already owns. It also points at
        // the fix: this is a locked door, not an empty room.
        ? `${_brandName()} can't sign in to ${total} sources right now`
        : `${_brandName()} can't sign in to ${_listNames(list)} right now`;
    }
    reach.appendChild(s);
  };
  /** "and N more" — the reachable things the line does not name. One chip,
   *  because twelve near-identical names is a wall rather than an answer:
   *  the line exists so a reader can check whether the dataset they have in
   *  mind is in there, and past a handful the count plus the agent's own page
   *  serves that better than the whole list. */
  const more = (n) => {
    if (!n) return;
    const s = document.createElement("span");
    s.className = "cld-reach-item is-more";
    s.textContent = `and ${n} more`;
    reach.appendChild(s);
  };

  // Declares no scope — the plain chat, or an agent pointed at nothing in
  // particular. Both reach whatever their owner reaches, and saying so beats
  // a silent gap where the other agents list two package names.
  if (!block || !block.scoped) {
    const s = document.createElement("span");
    s.className = "cld-reach-all";
    // "Everything you can reach" is a claim about a set, and on an instance
    // where that set is EMPTY it is the page's most confident lie — it reads
    // as unrestricted access to data that is not there. The number is the
    // caller's own RBAC-filtered count, so this is also right for a member on
    // a loaded instance nobody has granted them anything on. `null` is "the
    // registry could not be read", which concludes nothing.
    const caps = _capabilitySnapshot() || {};
    if (caps.tables_total !== 0) {
      s.textContent = "Everything you can reach";
    } else if (caps.is_admin) {
      s.textContent = "Nothing connected yet";
    } else {
      // Not "nothing connected" — that is a claim about the INSTANCE, and a
      // member with no grants may be looking at a full one. The lede two
      // lines up already says "connected for you"; this said the opposite of
      // it in the same breath.
      s.textContent = "Nothing shared with you yet";
    }
    reach.appendChild(s);
    // DEGRADED, on the caller's own reach: the packages whose source cannot be
    // read right now — an outage on data that answered yesterday, and the
    // reason some of the questions they are used to seeing are missing.
    // Admin-only: it is an infrastructure fact, and nobody else can act on it.
    if (isAdmin) mark(unreadable, withheldTotal, "unreadable");
    return;
  }

  // Scoped. WHICH of the outcomes this is comes from the server
  // (`_chat_agent_state`) — the client used to re-derive each condition from
  // whatever was at hand, and on an agent blocked for two different reasons
  // at once the two disagreed: the server said `all_blocked` while the
  // client's fallbacks named a revoked grant as an unreadable source.
  if (state === "scope_gone") {
    // Declared, and nothing resolves: the packages it was given are gone.
    // Agents are owner-only today (agents_repo().list_for_user is WHERE
    // owner_user_id = ?), so the person reading this is the person who built
    // it and the fix is one click away. Deliberately NOT "nothing was ever
    // assigned" — that would send them looking for a step they already did.
    note("Some attached data is no longer available.", {
      href: "/agents",
      label: "Choose data",
    });
    return;
  }
  if (state === "all_revoked") {
    // Two sentences under one state, because there are two grant stories and
    // only one of them is a loss.
    //
    // `not_agent_granted` is the reader still holding the data while their
    // AGENT cannot inherit it — an agent's authority is its owner's group
    // grants intersected with their stack, with no admin short-circuit. That
    // is most admin-built agents on a normal instance, and "you no longer
    // have access" told those readers they had lost something they can see
    // working everywhere else in the product.
    const notInherited = items.filter((i) => i.status === "not_agent_granted");
    if (notInherited.length) {
      note(
        withheldTotal > notInherited.length
          ? "This agent can't reach its data, though you can — an agent only gets what your groups are granted."
          : `This agent can't reach ${_listNames(notInherited)}, though you can — an agent only gets what your groups are granted.`,
        // An admin can end this from the access page (grant the package to a
        // group they are in). A member's fix is a stack subscription, which
        // has no web surface, so they get the sentence and no false door.
        isAdmin ? { href: "/admin/access", label: "Check access" } : null,
      );
      return;
    }
    // Theirs, not the instance's. Named for everyone: an agent they built
    // against data they can no longer reach is a thing only they can resolve,
    // and only by asking.
    note(
      withheldTotal > revoked.length
        ? "You no longer have access to the data this agent uses."
        : `You no longer have access to the data this agent uses — ${_listNames(revoked)}.`,
      { href: "/agents", label: "Choose data" },
    );
    return;
  }
  if (state === "scope_opaque") {
    // Narrowed to raw tables or connections, which this surface cannot name —
    // they are not a governed set with a display name here. Saying so beats
    // the two things the page did before: claiming "Everything you can reach",
    // and then offering the caller's whole default set of questions under it.
    note("Narrowed to specific tables.", { href: "/agents", label: "See its data" });
    return;
  }
  if (state === "nothing_attached") return;
  if (state === "scope_empty") {
    // Authored and empty: a plan, not a dataset. The owner's own move.
    note("Its data has no tables yet.", {
      href: "/agents",
      label: "Choose data",
    });
    return;
  }
  if (state === "all_blocked") {
    // Everything it has is withheld, for mixed or infrastructure reasons. The
    // admin gets the source that failed — the only one of these outcomes with
    // an admin move behind it — and only the UNREADABLE ones are named, since
    // a revoked grant is not a source anyone can go and check.
    if (isAdmin && unreadable.length) {
      note(
        withheldTotal > unreadable.length
          ? `${_brandName()} can't sign in to some of its sources right now.`
          : `${_brandName()} can't sign in to ${_listNames(unreadable)} right now.`,
        { href: "/admin/data-sources", label: "Check the source" },
      );
    } else if (isAdmin) {
      note("Its data isn't available right now.", {
        href: "/admin/data-sources",
        label: "Check the source",
      });
    } else {
      // The only branch that had nothing for the reader to do. They cannot
      // see WHICH source failed (an infrastructure fact they cannot act on)
      // but "ask your admin" is the same route the no-reach state already
      // gives them, and it is the one that ends this.
      note("Its data isn't available right now. Ask your admin to check the source.");
    }
    return;
  }

  // Ready, or ready-but-unauthored: name what it reaches, then what it does
  // not. Each kind keeps its own wording — see `mark`.
  for (const it of ready) {
    const s = document.createElement("span");
    s.className = "cld-reach-item";
    s.textContent = it.name;
    reach.appendChild(s);
  }
  more((block && block.reach_more) || 0);
  // Their own grant, so it is not admin-gated — an admin cannot be in this
  // branch anyway, since god mode never loses a grant.
  mark(revoked, revoked.length, "revoked");
  if (isAdmin) {
    // The NAME, not a count with the name hidden in a `title`: a tooltip on a
    // non-interactive span is unreachable by keyboard, absent on touch and
    // unreliably announced, so "1 unavailable" was the whole message for most
    // admins — a number with no referent, about a source they are the only
    // person who can fix.
    mark(unreadable, unreadable.length, "unreadable");
    mark(empty, empty.length, "empty");
  }
}

/** The agent's own SKILLS, when it narrows them — the other half of "what can
 *  this agent access", and the half that was missing: an agent restricted to
 *  two skills looked identical to one carrying every skill its owner has.
 *
 *  Rendered only when the agent declares any. An agent that declares none is
 *  not narrowed, and "0 skills" would be a claim about a restriction that does
 *  not exist. */
function _paintSkills(el, reachData) {
  if (!el) return;
  el.textContent = "";
  const skills = (reachData && reachData.skills) || [];
  el.hidden = !skills.length;
  if (!skills.length) return;
  const label = document.createElement("span");
  label.className = "cld-skills-label";
  label.textContent = "Skills";
  el.appendChild(label);
  for (const name of skills) {
    const s = document.createElement("span");
    s.className = "cld-skills-item";
    s.textContent = name;
    el.appendChild(s);
  }
  // The remainder comes from the SERVER's count of what the agent declares,
  // not from this already-capped list — an agent with fifteen skills showed
  // four and "+8", because the list it counted had been truncated to twelve
  // two layers up.
  const rest = (reachData && reachData.skills_more) || 0;
  if (rest) {
    const more = document.createElement("span");
    more.className = "cld-skills-item is-more";
    more.textContent = `+${rest}`;
    el.appendChild(more);
  }
}

/** "A", "A and B", "A, B and C" — a sentence, not a CSV, because this lands
 *  inside prose rather than in a chip row. */
function _listNames(items) {
  const names = items.map((i) => i.name).filter(Boolean);
  if (names.length <= 1) return names[0] || "it";
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** "Sales Ops", "Sales Ops and Finance", "Sales Ops +2" — the same wording the
 *  /agents card meta line uses for a shared agent's groups. */
function _viaGroupsPhrase(groups) {
  const names = (groups || []).map((g) => g && g.name).filter(Boolean);
  if (!names.length) return "";
  if (names.length === 1) return names[0];
  if (names.length === 2) return `${names[0]} and ${names[1]}`;
  return `${names[0]} +${names.length - 1}`;
}

const _sharedAgentToolsPending = new Set();
const _sharedAgentTools = new Map();

function _applySharedAgentTools(agent) {
  if (agent && _sharedAgentTools.has(agent.id)) agent.tools_unavailable = _sharedAgentTools.get(agent.id);
}

function _loadSharedAgentTools(agent) {
  if (!agent || agent.mine !== false || _sharedAgentTools.has(agent.id) || _sharedAgentToolsPending.has(agent.id)) return;
  const id = agent.id;
  _sharedAgentToolsPending.add(id);
  fetch(`/api/v1/agents/${encodeURIComponent(id)}`, { credentials: "same-origin", cache: "no-store" })
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
    .then((row) => { _sharedAgentTools.set(id, Array.isArray(row.tools_unavailable) ? row.tools_unavailable : []); })
    .catch(() => { _sharedAgentTools.set(id, []); })
    .finally(() => {
      _sharedAgentToolsPending.delete(id);
      [..._agentsCache, ..._runnableAgents, ..._knownAgents].forEach(_applySharedAgentTools);
      const shown = _selectedAgent();
      if (shown && shown.id === id) _syncAgentIdentity();
    });
}

/** Fill `host` with the second line for a shared agent:
 *  `Dana Novak's agent · via Sales Ops · About`, plus a warning chip when some
 *  of its tools are unavailable to this reader. Everything is textContent: the
 *  owner and group names are user-authored. `ownership.via_groups` /
 *  `via_everyone` arrive from the API; when they are absent the line degrades
 *  to `Dana Novak's agent · About`. */
function _paintSharedAgentLine(host, agent) {
  host.textContent = "";
  if (!agent || agent.mine !== false) return false;
  const own = _agentOwnership(agent);
  const owner = _sharedOwnerName(agent);
  const aboutHref = `/agents?open=${encodeURIComponent(agent.id)}`;
  const parts = [owner ? `${owner}'s agent` : "Shared agent"];
  const via = _viaGroupsPhrase(own.via_groups);
  if (via) parts.push(`via ${via}`);
  else if (own.via_everyone) parts.push("shared with everyone");
  const text = document.createElement("span");
  text.className = "cloud-chat-shared-line-text";
  text.textContent = `${parts.join(" · ")} · `;
  host.appendChild(text);
  const about = document.createElement("a");
  about.className = "cloud-chat-shared-line-about";
  about.href = aboutHref;
  about.textContent = "About";
  host.appendChild(about);
  const unavailable = Array.isArray(agent.tools_unavailable) ? agent.tools_unavailable.length : 0;
  if (unavailable) {
    const chip = document.createElement("a");
    chip.className = "cloud-chat-shared-line-warn";
    chip.href = aboutHref;
    chip.textContent = unavailable === 1
      ? "1 tool isn't available to you"
      : `${unavailable} tools aren't available to you`;
    host.appendChild(chip);
  }
  return true;
}

const _sharedAgentReach = new Map();
const _sharedAgentReachPending = new Set();
let _sharedAgentReachGen = 0;

function _agentPaused(agent) {
  return !!agent && agent.mine === false && _agentOwnership(agent).owner_active === false;
}

function _paintPausedComposer(agent) {
  const paused = _agentPaused(agent);
  const readOnly = !!_sessionReadOnlyNotice();
  const ta = $("chat-input");
  const send = document.querySelector("#chat-form .cloud-chat-send-btn");
  if (ta) {
    ta.disabled = (paused && !readOnly) || _openTopicClosed;
    ta.readOnly = _composerHeld || readOnly;
    if (paused && !readOnly) ta.placeholder = "This agent is paused";
  }
  if (send) send.disabled = paused || readOnly || _openTopicClosed;
}

function _summarizeReach(d) {
  const data = d && !d.areas && d.data ? d.data : d;
  if (!data || data.unavailable) return null;
  const areas = (data.areas || []).filter(Boolean);
  if (areas.some((a) => a.unresolved)) return null;
  const dataArea = areas.find((a) => a.area === "data");
  return {
    dataOpen: !!(dataArea && dataArea.open_ended),
    otherOpen: areas.some((a) => a.area !== "data" && a.open_ended),
    nothing: !areas.some((a) => a.open_ended || (a.items || []).length || a.hidden_count || a.hidden_label),
  };
}

function _paintTrustLine(host, agent) {
  if (!host) return;
  const shared = !!agent && agent.mine === false;
  if (!shared) { host.hidden = true; return; }
  const owner = _sharedOwnerName(agent) || "the owner";
  if (_agentOwnership(agent).owner_active === false) {
    host.textContent = `Paused because ${owner} left. An admin can transfer it to someone or delete it.`;
    host.hidden = false;
    return;
  }
  const reach = _sharedAgentReach.get(agent.id);
  const retryUnresolved = !!reach && reach.unresolved && Date.now() - reach.at > 60000;
  if ((!reach || reach.gen !== _sharedAgentReachGen || retryUnresolved) && !_sharedAgentReachPending.has(agent.id)) {
    if (retryUnresolved) reach.at = Date.now();
    _sharedAgentReachPending.add(agent.id);
    const gen = _sharedAgentReachGen;
    fetch(`/api/v1/agents/${encodeURIComponent(agent.id)}/reach`, { credentials: "same-origin", cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((d) => {
        const summary = _summarizeReach(d);
        _sharedAgentReach.set(agent.id, summary ? { ...summary, gen } : { unresolved: true, gen, at: Date.now() });
      })
      .catch(() => {})
      .finally(() => {
        _sharedAgentReachPending.delete(agent.id);
        const cur = _selectedAgent();
        const got = _sharedAgentReach.get(agent.id);
        if (cur && cur.id === agent.id && got && got.gen === gen) _paintTrustLine(host, cur);
      });
  }
  if (!reach || reach.unresolved) {
    host.hidden = true;
    return;
  }
  if (reach.dataOpen) {
    host.textContent = `Answers with your access: anything you and ${owner} can both reach.`;
  } else if (reach.nothing) {
    host.textContent = `Answers with your access. Nothing is attached yet, so it can't read data.`;
  } else if (reach.otherOpen) {
    host.textContent = `Answers with your access. Data is limited to what ${owner} attached; its other areas are open-ended.`;
  } else {
    host.textContent = `Answers with your access, limited to what ${owner} attached.`;
  }
  host.hidden = false;
}

function _paintHeroAvatar(hero, agent) {
  const avatar = $("chat-hero-avatar");
  const orb = hero.querySelector(".cld-orb");
  const named = !!(agent && agent.id && !agent.is_default);
  const branded = !!(orb && orb.classList.contains("is-brand"));
  const showAvatar = named || !branded;
  if (avatar) {
    avatar.hidden = !showAvatar;
    if (showAvatar) {
      avatar.dataset.agentAvatarKind = named ? "named" : "default";
      avatar.dataset.agentAvatar = named ? agent.id : "";
    }
  }
  if (orb) orb.hidden = showAvatar;
}

function _renderAgentHero({ animate = false } = {}) {
  const hero = $("chat-hero");
  const desc = $("chat-agent-desc");
  const reach = $("chat-agent-reach");
  if (!hero) return;

  const agent = _selectedAgent();
  const sharedAgent = !!agent && agent.mine === false;
  // The plain chat has an entry too, under a reserved key — its reach is the
  // caller's own reach, so it takes the same shape as a named agent's and
  // needs no second code path.
  const reachData = sharedAgent ? null : _reachFor(agent ? agent.slug : "__default__");
  // An agent that declares no scope reaches whatever its owner reaches, so
  // the honest set under its name is the owner's own — not an empty list.
  // Falling through to the dashboard's instance-wide fallback instead put the
  // admin governance card "Who can see what?" under the name of an agent that
  // has nothing to do with access control, and left a member with a silently
  // empty slot under a reach line saying "Everything you can reach".
  const unscoped = !!agent && !sharedAgent && !(reachData && reachData.scoped);
  const source = unscoped ? _reachFor("__default__") : reachData;
  const starters = (source && source.starters) || [];
  // WHICH empty, when there is nothing to offer — from whichever block the
  // starters came from, so an unscoped agent inherits the caller's own state
  // along with the caller's own questions rather than reporting "unscoped" at
  // a row that is showing the default set.
  const state = (source && source.state) || null;
  const connectionIssues = (reachData && reachData.connection_issues) || [];

  const paint = () => {
    _syncAgentSelect();
    _paintHeroAvatar(hero, agent);
    if (desc) {
      // The default agent keeps the sentence the server rendered — it is the
      // product's own description and there is no `role` behind it.
      if (agent) desc.textContent = agent.role || desc.dataset.fallback || "";
      else if (desc.dataset.fallback) desc.textContent = desc.dataset.fallback;
      _paintTopicDescription(desc, agent);
    }
    if (reach) {
      // `source`, not `reachData`: an unscoped agent reaches whatever its
      // owner reaches, and `source` is already that block (it is where its
      // starters come from). Painting its own empty block instead dropped the
      // degraded notice for exactly that case — the plain chat said "X
      // unavailable" and an unscoped agent, showing the same questions from
      // the same packages, said nothing.
      if (sharedAgent) {
        reach.classList.remove("is-note");
        _paintSharedAgentLine(reach, agent);
      } else if (connectionIssues.length) {
        _paintConnectionIssues(reach, connectionIssues);
      } else {
        _paintReach(reach, source);
      }
    }
    // What else this agent can access. Named agents only: the plain chat has
    // its owner's whole skill set by definition, so there is no restriction
    // to state.
    _paintSkills($("chat-agent-skills"), agent ? reachData : null);
    // The one-time "use this same knowledge in your editor" offer is resolved
    // server-side, per reader, and cannot know which agent is selected — so on
    // an agent whose data is gone it read "use this same knowledge" directly
    // under a line saying the data is not available. Withheld while the
    // selected agent cannot reach anything; it comes back on the next agent,
    // and nothing about the offer's own lifecycle is touched (it is not
    // dismissed, just not shown in a state where it contradicts the page).
    const cannotReach = AGENT_CANNOT_REACH_DATA.has(state || "");
    const extras = $("chat-empty-extras");
    if (extras) extras.hidden = cannotReach;
    // The composer stops promising data this agent cannot reach. Same element,
    // same behaviour — only the invitation changes, because asking still works
    // and the answer simply comes from general knowledge.
    const ta = $("chat-input");
    if (ta && ta.dataset.placeholderDefault) {
      _setComposerPlaceholder(ta, ta.dataset.placeholderDefault);
    }
    const composerReach = $("chat-composer-reach");
    if (composerReach) {
      const composerNote = !sharedAgent && (connectionIssues.length > 0 || cannotReach);
      if (!composerNote) composerReach.textContent = "";
      else if (connectionIssues.length) _paintConnectionIssues(composerReach, connectionIssues);
      else _paintReach(composerReach, source);
      composerReach.hidden = !composerNote || !composerReach.textContent.trim();
    }
    // The product line belongs under a NAMED agent's description, which talks
    // about the agent, and not under the default one's, which is already the
    // product sentence. Only rendered at all on a first visit.
    const lede = $("chat-lede");
    if (lede) lede.hidden = !agent || sharedAgent;
    _paintTrustLine($("chat-trust"), agent);
    _paintPausedComposer(agent);
    // Provenance is dropped when the line above already names the one source
    // everything came from: an agent scoped to a single package printed its
    // name once in the reach line and then again under every question, three
    // times on one screen. Only when the reach line is actually SHOWING that
    // name — a scoped agent with exactly one readable source — so the plain
    // chat, whose line says "everything you can reach" and names nothing,
    // keeps it.
    const readyNames = ((source && source.reach) || []).filter((i) => i.status === "ready");
    const namesItsSource = !!(source && source.scoped) && readyNames.length === 1;
    updateDashboardSuggestions(null, starters, {
      named: !!agent,
      state,
      provenance: !namesItsSource,
    });
  };

  // Paint FIRST and always, synchronously. An earlier version deferred the
  // paint into `requestAnimationFrame` so the transition had a start state to
  // run from — and rAF does not fire in a hidden tab, so a switch made just
  // before the tab went to the background left the identity saying one thing
  // and the description another until something forced a frame. The content is
  // never allowed to depend on the animation.
  paint();
  if (!animate) return;
  // The settle is a one-shot ANIMATION, restarted by a synchronous reflow —
  // no rAF, no second state to schedule. The orb and the composer are not in
  // the list: they do not change between agents, and holding them still is
  // what makes this read as one screen recomposing rather than two screens
  // swapping.
  const settling = [$("chat-agent-select-label"), desc, reach, $("chat-agent-skills"), $("rdb-actions-list")];
  for (const el of settling) {
    if (!el) continue;
    el.classList.remove("cld-settle");
    void el.offsetWidth; // reflow — restarts the animation on the same element
    el.classList.add("cld-settle");
  }
}

/** Load the agent list, wire the selector, paint everything it feeds.
 * Best-effort throughout: every failure path leaves the plain chat intact. */
async function initAgentSelect() {
  const btn = $("chat-agent-select-btn");
  const menu = $("chat-agent-select-menu");
  const filter = $("chat-agent-select-filter");
  if (btn && menu) {
    const focusedKey = () => {
      const el = document.activeElement;
      return el && el.getAttribute("role") === "option" && menu.contains(el) ? el.dataset.agentKey : null;
    };
    const focusChosen = (edge) => {
      const options = _agentSelectOptions();
      const start = options.find(o => o.tabIndex === 0);
      _focusAgentOption(edge === "last" ? options[options.length - 1] : (start || options[0]));
    };
    btn.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      if (btn.disabled) return;
      e.preventDefault();
      if (menu.hidden) btn.click();
      focusChosen(e.key === "ArrowUp" ? "last" : "first");
    });
    const list = $("chat-agent-select-list");
    if (list) list.addEventListener("keydown", _onAgentListKey);
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (!menu.hidden) { _closeAgentSelect(); return; }
      // Paint from cache first so the panel opens with no delay, then reconcile
      // against the API — the DEFAULT agent's row is seeded lazily, so a
      // boot-time fetch on a fresh account can legitimately have missed it.
      const rowCount = _agentSelectRows().length;
      if (filter) {
        filter.value = "";
        filter.hidden = rowCount <= AGENT_FILTER_THRESHOLD;
      }
      _renderAgentSelectMenu("");
      menu.hidden = false;
      btn.classList.add("is-open");
      btn.setAttribute("aria-expanded", "true");
      // Flip above the button when the panel would run past the fold. Measured
      // rather than assumed: the control's distance to the bottom of the window
      // depends on the empty state's height, which varies with the greeting,
      // the suggestions and whether this instance has any data registered.
      // Which side, and how tall. The old rule was "flip up if it does not fit
      // below" — which flips up even when there is LESS room up there, and
      // that is exactly what happens now that the composer sits high and the
      // selector with it: the panel opened upward from ~235px and its first
      // rows, its filter and its note were clipped off the top of the window.
      //
      // So: take the roomier side, and never ask for more than that side has.
      // The list is the flexible part — the note, the filter and the "Manage
      // agents" foot are fixed — so the budget goes to `--agent-list-max` and
      // the list scrolls inside whatever is left. A floor keeps a very short
      // window from collapsing the list to nothing.
      menu.classList.remove("is-up");
      const _r = btn.getBoundingClientRect();
      const _below = window.innerHeight - _r.bottom - 16;
      const _above = _r.top - 16;
      const _wanted = menu.getBoundingClientRect().height;
      const _side = _wanted > _below && _above > _below ? _above : _below;
      if (_side === _above) menu.classList.add("is-up");
      const _list = $("chat-agent-select-list");
      const _chrome = _wanted - (_list ? _list.getBoundingClientRect().height : 0);
      menu.style.setProperty(
        "--agent-list-max",
        `${Math.max(140, Math.round(_side - _chrome))}px`,
      );
      if (filter && !filter.hidden) filter.focus();
      else if (e.detail === 0) focusChosen("first");
      _refreshAgents().then(() => {
        if (!menu.hidden) {
          const key = focusedKey();
          _renderAgentSelectMenu(filter ? filter.value : "");
          if (key !== null) {
            const again = _agentSelectOptions().find(o => o.dataset.agentKey === key);
            if (again) _focusAgentOption(again);
            else focusChosen("first");
          }
        }
        _syncAgentSelect();
      });
    });
    if (filter) {
      filter.addEventListener("input", () => _renderAgentSelectMenu(filter.value));
      filter.addEventListener("click", (e) => e.stopPropagation());
      filter.addEventListener("keydown", (e) => {
        if (e.key !== "ArrowDown") return;
        e.preventDefault();
        focusChosen("first");
      });
    }
    document.addEventListener("click", (e) => {
      if (menu.hidden) return;
      if (!menu.contains(e.target) && !btn.contains(e.target)) _closeAgentSelect();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !menu.hidden) { _closeAgentSelect(); btn.focus(); }
    });
  }
  _agentsLoaded = _refreshAgents();
  await _agentsLoaded;
  _syncAgentSelect();
  _syncAgentIdentity();
}

/** (Re)fetch the caller's agents. Never throws: a list that cannot be loaded
 * leaves the page exactly as it is without agents — no selector, no identity
 * banner — because failing to enumerate agents must not block chatting. */
async function _refreshAgents() {
  try {
    // Re-pointed from this page's own now-deleted /api/agents (Task C1.2) —
    // /api/v1/agents absorbed its wire shape, `mine` included, in Task C1.1.
    const res = await api("/api/v1/agents?runnable=true&view=picker");
    // Ready agents only — a draft is unfinished by its author's own say-so,
    // and offering one here invites a conversation with something half-built.
    //
    // `|| a.is_default` is a BACKSTOP, not the mechanism. The default agent is
    // seeded `status: "ready"` and an older draft one is promoted on first
    // touch (`AgentsRepository.get_or_create_default`); this keeps it in the
    // cache in the window before that heal lands, so `_namedAgentForSession`
    // can still recognise a default session as the unmarked case.
    const usable = (res.data || []).filter(
      a => a.slug && (a.status === "ready" || a.is_default)
    );
    _sharedAgentReachGen += 1;
    _runnableAgents = usable;
    _knownAgents = (res.data || []).filter(a => a.slug);
    _knownAgents.forEach(_applySharedAgentTools);
    _agentsCache = usable.filter(a => a.mine);
  } catch (err) {
    console.warn("chat: could not load agents", err);
  }
}


/** What to say when starting a chat as an agent fails.
 *
 * The generic "Could not start a chat with that agent" blamed the agent for
 * the one failure that is really about the reader's own open conversations:
 * the per-user concurrency cap answers 429, and the fix is theirs to make.
 *
 * Which 429 it is now comes from the server's own code (`api()` carries it),
 * not from spotting "429" in the status line: an upstream model quota answers
 * 429 too, and telling someone to delete their conversations does nothing
 * about a rate limit two systems away. */
function _agentStartMessage(err) {
  const code = String((err && err.code) || "");
  const msg = String((err && err.message) || "");
  if (code === "concurrency_cap") return SAY.conversationCap;
  if (code || msg.includes("429")) {
    return chatErrorCopy(msg, code);
  }
  return "Could not start a chat with that agent.";
}

/** Same shape as `_agentStartMessage` — the cap and rate-limit sentences are
 *  shared — but the `?artifact=` deep link's fallback names what was really
 *  happening: a `/chat?artifact=` session most often fails to start because
 *  the caller lost read access to that artifact between opening the reader
 *  and following its "Discuss with Agnes" link, not a generic agent-start
 *  failure the reader has no agent to blame for. */
function _artifactStartMessage(err) {
  const code = String((err && err.code) || "");
  const msg = String((err && err.message) || "");
  if (code === "concurrency_cap") return SAY.conversationCap;
  if (code || msg.includes("429")) {
    return chatErrorCopy(msg, code);
  }
  return "Could not open a conversation about this artifact — you may not have access to it.";
}

/** What the LANDING says when a send could not start a conversation, and what
 *  to list under it.
 *
 *  This catch used to say one sentence for every failure — "Agnes couldn't be
 *  reached just now" — which is an OUTAGE, and most of what reaches it is not
 *  one. The per-user concurrency cap is the case that made this a bug worth
 *  fixing (#2593): the server refuses with a structured, explained 429, the
 *  reader gets told the product is unreachable while every other part of the
 *  page plainly works, and the actual reason — three conversations open, cap
 *  of three — reached the browser console and nowhere else. Several minutes
 *  of "is the page broken?" each time, three times in one acceptance run.
 *
 *  So: a refusal the server NAMED is described with the shared copy every
 *  other surface uses (`chat_errors.js`), and only an unexplained failure
 *  keeps the outage sentence. The tone comes from the same module's
 *  classifier, because a cap the reader can clear is a caution, not a fault.
 *
 *  `items` names the conversations holding the slots, resolved from the
 *  sidebar cache — the rail beside the empty state is already showing those
 *  same rows, so this names what the reader can see rather than sending them
 *  to look. Ids the cache does not know are skipped rather than guessed at:
 *  the cap counts a CO-SESSION the reader joined but does not own, and the
 *  rail's `GET /api/chat/sessions` lists owned rows only, so that slot is
 *  counted in the numbers and left unnamed. Deliberate — a raw uuid, or a
 *  label invented for a conversation somebody else titled, is worse than a
 *  list one line shorter than the count above it. */
function _submitFailureNotice(err) {
  const status = err && typeof err.status === "number" ? err.status : 0;
  const code = String((err && err.code) || "");
  const detail = (err && err.detail) || null;
  // "Your question is back in the box" is true on every path out of the catch
  // — the composer is refilled a few lines above — so it is appended to
  // whichever cause we name rather than being a sentence of its own.
  const BACK = "Your question is back in the box.";
  // The sentence for a failure NOBODY explained: a socket that never opened, a
  // dropped connection, a fetch that threw. This is what the catch used to say
  // for every failure, and it is right for exactly these.
  const UNREACHABLE = `${_brandName()} couldn't be reached just now.`;
  const cause = refusalCopy({ ...(detail || {}), status, code }, UNREACHABLE);
  return {
    message: `${cause} ${BACK}`,
    // `requestErrorTone` reads the status and the code the same way every
    // other surface does, so a cap is a caution here and in the upload
    // dialogs, not red in one and amber in the other.
    tone: cause === UNREACHABLE ? "error" : requestErrorTone(status, code),
    // Only the cap names anything: it is the one refusal whose next step
    // ("wait for one, or delete it") needs to say WHICH.
    items: code === "concurrency_cap" ? _openConversationTitles(detail && detail.sessions) : [],
  };
}

/** Titles for the session ids a cap refusal named, in the refusal's own order.
 *  At most three: the list is a pointer into the rail, not a second rail. */
function _openConversationTitles(ids) {
  if (!Array.isArray(ids) || !ids.length) return [];
  const out = [];
  for (const id of ids) {
    const row = _sessionsCache.find((s) => s.id === id);
    if (row) out.push(row.title || "Untitled chat");
    if (out.length === 3) break;
  }
  return out;
}

/** Let go of the conversation we are leaving, IF there is nothing in it.
 *
 * A session becomes live the moment the browser attaches to it, and the
 * per-user concurrency cap counts live sessions — so three abandoned empty
 * ones are enough to make the NEXT create fail with 429. That is not
 * hypothetical: starting a chat with an agent, changing your mind, and
 * starting one with a different agent is three sessions in about four seconds,
 * and the third click was refused with "Could not start a chat with that
 * agent" — a message that blames the agent for a slot the reader is holding
 * themselves.
 *
 * `create_session` already soft-archives a user's prior EMPTY web sessions,
 * for the same reason ("+ New chat" clicked ten times used to leave ten
 * 'Untitled chat' rows) — but it does that AFTER the cap check and only in the
 * database, so the live session keeping the slot survives it. Archiving
 * through the endpoint is what actually releases one: it kills the sandbox
 * (`_kill_quietly`) and drops the row from the manager's live registry.
 *
 * Only ever an EMPTY session, and only the one we are leaving: a conversation
 * with a single turn in it is somebody's work. Best-effort — a failure here
 * must never be the reason a new chat cannot start, so the create runs either
 * way and the cap simply behaves as it did before.
 *
 * "Empty" means CONFIRMED empty (`_sessionEmptyConfirmed`): a successful
 * history fetch that came back with nothing. `!_sessionHasTurns` alone was not
 * that — a history request that failed or was superseded leaves the same
 * absence of turns, and this function then archived a real conversation out of
 * its owner's history rail (the transcript kept growing; the way back was
 * /chats → Archived → Restore, if you knew to look). A slot we fail to release
 * costs one refused "+ New chat" until it goes idle; a conversation we archive
 * by mistake costs the conversation. */
async function _releaseEmptyCurrentSession() {
  if (!currentChatId || _sessionHasTurns || !_sessionEmptyConfirmed) return;
  const leaving = currentChatId;
  const leavingMeta = _sessionsCache.find(s => s.id === leaving);
  if (leavingMeta && (leavingMeta.agent_thread === "main" || leavingMeta.agent_thread === "topic")) return;
  try {
    await api(`/api/chat/sessions/${leaving}/archived`, {
      method: "PUT",
      body: JSON.stringify({ archived: true }),
    });
  } catch (err) {
    console.warn("chat: could not release the empty session being left", err);
  }
}

function _chipsThatFollowANewChat() {
  if (!currentChatId || _sessionHasTurns || !_sessionEmptyConfirmed) return [];
  return ChatAttachments.readyUploads().filter((item) => item.uploadChatId === currentChatId);
}

async function _followersStillUploaded(followerIds) {
  if (!followerIds.length) return followerIds;
  try {
    const listed = await api("/api/chat/uploads");
    const known = new Set((listed || []).map((row) => row.id));
    return followerIds.filter((id) => known.has(id));
  } catch (_err) {
    return followerIds;
  }
}

const _RC_POLL_MS = 20000;
const _RC_WORKING_POLL_MS = 5000;
const _RC_WORKING_GIVE_UP_MS = 15 * 60 * 1000;
const _RC_HIGHLIGHT_MS = 2000;
const _RC_PENDING_GIVE_UP_MS = 20000;
const _RC_STUCK_AFTER_MS = 60 * 60 * 1000;

function _rcMomentOf(item) {
  const t = Date.parse(item.moment || item.finished_at || item.started_at || "");
  return Number.isNaN(t) ? 0 : t;
}

function _rcSameError(a, b) {
  if (a.schedule_id !== b.schedule_id) return false;
  const ea = a.error || {};
  const eb = b.error || {};
  return (ea.code || "") === (eb.code || "") && (ea.text || "") === (eb.text || "");
}

function _rcEntryKind(item) {
  if (item.live) return "live";
  if (item.status === "cancelled") return "stopped";
  if (item.status === "failed" && item.superseded_by_run_id) return "fixed";
  if (!item.report_kind && item.status === "succeeded") return "finished";
  if (item.report_kind === "none" || !item.report_kind) return item.status === "failed" ? "failed" : "quiet";
  if (item.status === "failed" || (item.report_kind === "problem" && item.status !== "succeeded")) return "failed";
  return item.report_kind;
}

function _rcGroupItems(items) {
  const ordered = items.filter((i) => !i.live).slice().sort((a, b) => _rcMomentOf(a) - _rcMomentOf(b));
  const entries = [];
  for (const item of ordered) {
    const kind = _rcEntryKind(item);
    const last = entries[entries.length - 1];
    if (kind === "quiet" && last && last.type === "quiet") last.items.push(item);
    else if (kind === "failed" && last && last.type === "failed" && _rcSameError(last.items[last.items.length - 1], item)) last.items.push(item);
    else entries.push({ type: kind, items: [item] });
  }
  for (const item of items) if (item.live) entries.push({ type: "live", items: [item] });
  for (const entry of entries) {
    entry.moment = _rcMomentOf(entry.items[entry.items.length - 1]);
    entry.runIds = entry.items.map((i) => i.run_id);
    entry.key = entry.runIds[0];
  }
  return entries;
}

function _rcStuck(item, nowMs) {
  const started = Date.parse(item.started_at || "");
  return !Number.isNaN(started) && nowMs - started > _RC_STUCK_AFTER_MS;
}

function _rcEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function _rcButton(label, className, onClick) {
  const b = _rcEl("button", className, label);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
}

function _createRunCards({ api: runApi, getHost, getSlot, getComposer, giveUpScroll, landOn, whenReady = () => Promise.resolve() }) {
  const state = {
    detail: null,
    startGen: 0,
    landedFor: null,
    seq: 0,
    items: [],
    loadedFor: null,
    renderedChat: null,
    nodes: new Map(),
    expanded: new Set(),
    working: new Map(),
    stopping: new Set(),
    reply: null,
    timer: null,
    observer: null,
    placing: false,
    unavailable: false,
    pending: null,
  };

  const isLive = () => !!state.detail && !state.detail.readOnly;
  const reducedMotion = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  function runDetails(runId) {
    window.dispatchEvent(new CustomEvent("agnes:run-details", { detail: { runId } }));
    if (window.parent !== window) window.parent.postMessage({ type: "agnes:run-details", runId }, window.location.origin);
  }

  function setReply(item) {
    state.reply = item ? { runId: item.run_id, headline: item.headline || item.schedule_name || "this run" } : null;
    renderChip();
    const composer = getComposer();
    if (item && composer) composer.focus();
  }

  function renderChip() {
    const slot = getSlot();
    if (!slot) return;
    slot.replaceChildren();
    slot.hidden = !state.reply;
    if (!state.reply) return;
    const chip = _rcEl("div", "run-reply-chip");
    chip.appendChild(_rcEl("span", "run-reply-chip-label", `About: ${state.reply.headline}`));
    const remove = _rcButton("×", "run-reply-chip-remove", () => setReply(null));
    remove.setAttribute("aria-label", "Remove the reference to this run");
    chip.appendChild(remove);
    slot.appendChild(chip);
  }

  async function runAgain(item) {
    const detail = state.detail;
    if (!detail || !item.schedule_id) return;
    state.working.set(item.schedule_id, { since: Date.now(), afterMoment: _rcMomentOf(item) });
    render();
    schedulePoll();
    try {
      await runApi(
        `/api/v1/agents/${encodeURIComponent(detail.agentSlug)}/schedules/${encodeURIComponent(item.schedule_id)}/runs`,
        { method: "POST", body: "{}" },
      );
    } catch (err) {
      if (!(err && err.status === 409)) {
        state.working.delete(item.schedule_id);
        render();
        if (window.appToast) window.appToast({ kind: "error", msg: "Could not start the run. Try again in a moment." });
        return;
      }
    }
    poll();
  }

  async function stopRun(item) {
    if (!item.run_id || state.stopping.has(item.run_id)) return;
    state.stopping.add(item.run_id);
    render();
    try {
      await runApi(`/api/v1/agent-runs/${encodeURIComponent(item.run_id)}/cancel`, { method: "POST" });
    } catch (err) {
      state.stopping.delete(item.run_id);
      render();
      const code = err && err.code;
      const msg = code === "run_already_finished"
        ? "It already finished."
        : code === "feature_disabled"
          ? "Stopping runs is turned off on this instance. Ask an admin to stop it."
          : err && err.status === 404
            ? "Could not stop the run. It is gone, or it isn't yours to stop."
            : "Could not stop the run. Try again in a moment.";
      if (window.appToast) window.appToast({ kind: code === "run_already_finished" ? "info" : "error", msg });
      if (code === "run_already_finished") poll();
      return;
    }
    if (window.appToast) window.appToast({ kind: "success", msg: "Stopping the run. It ends at its next safe point." });
    poll();
  }

  function scheduleBusy(scheduleId) {
    return !!scheduleId && state.items.some((i) => i.live && i.schedule_id === scheduleId);
  }

  function toggleExpanded(key) {
    if (state.expanded.has(key)) state.expanded.delete(key);
    else state.expanded.add(key);
    render();
  }

  function cardFor(entry, nowMs) {
    const last = entry.items[entry.items.length - 1];
    return {
      type: entry.type,
      items: entry.items,
      expanded: state.expanded.has(entry.key),
      working: !!(last.schedule_id && state.working.get(last.schedule_id)),
      busy: scheduleBusy(last.schedule_id),
      stopping: state.stopping.has(last.run_id),
      live: isLive(),
      admin: !!(_capabilitySnapshot() || {}).is_admin,
      now: nowMs,
    };
  }

  function handlersFor(entry) {
    return {
      onAsk: (item) => setReply(item),
      onDetails: (runId) => runDetails(runId),
      onRunAgain: (item) => runAgain(item),
      onStop: (item) => stopRun(item),
      onToggle: () => toggleExpanded(entry.key),
    };
  }

  function paint(node) {
    if (!window.agnesRunCards || !node._rcPaint) return;
    window.agnesRunCards.render(node, node._rcPaint.card, node._rcPaint.handlers);
    node._rcPaint = null;
  }

  function buildEntry() {
    return _rcEl("div", "run-card-slot");
  }

  function describe(node, entry, nowMs) {
    node.dataset.runId = entry.runIds[entry.runIds.length - 1];
    node.dataset.runIds = entry.runIds.join(" ");
    node.dataset.runCard = entry.type;
    node.dataset.runStuck = entry.type === "live" && _rcStuck(entry.items[0], nowMs) ? "1" : "";
    node.dataset.createdAt = new Date(entry.moment).toISOString();
    node._rcPaint = { card: cardFor(entry, nowMs), handlers: handlersFor(entry) };
    paint(node);
  }

  function release(node) {
    if (window.agnesRunCards) window.agnesRunCards.unmount(node);
    node.remove();
  }

  function refreshWorking() {
    const now = Date.now();
    for (const [scheduleId, w] of [...state.working]) {
      const arrived = state.items.some((i) => i.schedule_id === scheduleId && _rcMomentOf(i) > w.afterMoment);
      if (arrived || now - w.since > _RC_WORKING_GIVE_UP_MS) state.working.delete(scheduleId);
    }
    for (const runId of [...state.stopping]) {
      if (!state.items.some((i) => i.run_id === runId && i.live)) state.stopping.delete(runId);
    }
  }

  function render() {
    refreshWorking();
    const host = getHost();
    const nowMs = Date.now();
    const entries = state.detail ? _rcGroupItems(state.items) : [];
    const next = new Map();
    for (const entry of entries) {
      const sig = JSON.stringify([
        entry.type,
        entry.items,
        state.expanded.has(entry.key),
        entry.items.map((i) => !!(i.schedule_id && state.working.get(i.schedule_id))),
        scheduleBusy(entry.items[entry.items.length - 1].schedule_id),
        state.stopping.has(entry.items[entry.items.length - 1].run_id),
        isLive(),
        Math.floor(nowMs / 60000),
      ]);
      let node = state.nodes.get(entry.key);
      if (node && node.dataset.sig === sig) {
        next.set(entry.key, node);
        continue;
      }
      if (!node) node = buildEntry();
      node.dataset.sig = sig;
      describe(node, entry, nowMs);
      next.set(entry.key, node);
    }
    for (const [key, node] of state.nodes) if (!next.has(key)) release(node);
    state.nodes = next;
    place();
    if (entries.length && host && host.querySelector(".msg") === null) {
      const panel = document.getElementById("chat-capabilities");
      if (panel) panel.hidden = true;
    }
  }

  function datedChildren(host) {
    const out = [];
    let last = -Infinity;
    for (const child of host.children) {
      if (child.dataset && child.dataset.runCard) continue;
      const ts = child.dataset && child.dataset.createdAt ? Date.parse(child.dataset.createdAt) : NaN;
      if (!Number.isNaN(ts)) last = ts;
      out.push({ node: child, ts: last });
    }
    return out;
  }

  function place() {
    const host = getHost();
    if (!host || state.placing) return;
    state.placing = true;
    try {
      const others = datedChildren(host);
      const cards = [...state.nodes.values()].sort((a, b) => Date.parse(a.dataset.createdAt) - Date.parse(b.dataset.createdAt));
      for (const card of cards) {
        const at = Date.parse(card.dataset.createdAt);
        const ref = others.find((o) => o.ts > at);
        const refNode = ref ? ref.node : null;
        let prevOther = null;
        for (const o of others) {
          if (o.node === refNode) break;
          prevOther = o.node;
        }
        let sibling = card.previousElementSibling;
        while (sibling && sibling.dataset && sibling.dataset.runCard) sibling = sibling.previousElementSibling;
        const inPlace = card.parentNode === host && sibling === prevOther;
        if (!inPlace) host.insertBefore(card, refNode);
      }
    } finally {
      state.placing = false;
    }
  }

  function watchHost() {
    const host = getHost();
    if (!host || state.observer) return;
    state.observer = new MutationObserver(() => {
      if (state.placing || !state.nodes.size) return;
      place();
    });
    state.observer.observe(host, { childList: true });
  }

  async function load() {
    const detail = state.detail;
    if (!detail) return;
    const seq = ++state.seq;
    let data;
    try {
      const scope = detail.sessionId ? `?session_id=${encodeURIComponent(detail.sessionId)}` : "";
      data = await runApi(`/api/chat/agents/${encodeURIComponent(detail.agentSlug)}/runs${scope}`);
    } catch (err) {
      if (err && err.status === 501) state.unavailable = true;
      return;
    }
    const now = state.detail;
    if (seq !== state.seq || !now || now.sessionId !== detail.sessionId || now.agentId !== detail.agentId) return;
    state.items = (data && data.items) || [];
    state.loadedFor = keyOf(detail);
    render();
    processPending();
    land();
  }

  function land() {
    const detail = state.detail;
    if (!detail || !landOn || state.pending || state.landedFor === keyOf(detail)) return;
    if (!historyReady(detail) || state.loadedFor !== keyOf(detail)) return;
    state.landedFor = keyOf(detail);
    const host = getHost();
    const asks = host
      ? [...host.children].filter((n) => n.dataset && (n.dataset.runCard === "failed" || n.dataset.runCard === "question" || n.dataset.runStuck === "1"))
      : [];
    landOn(asks.length ? asks[asks.length - 1] : null);
  }

  function keyOf(detail) {
    return detail.sessionId || `landing:${detail.agentId}`;
  }

  function historyReady(detail) {
    return !detail.sessionId || state.renderedChat === detail.sessionId;
  }

  function poll() {
    if (document.visibilityState === "hidden") return;
    load();
  }

  function schedulePoll() {
    if (state.timer) clearTimeout(state.timer);
    state.timer = null;
    if (!state.detail || state.detail.readOnly || state.unavailable) return;
    state.timer = setTimeout(() => {
      state.timer = null;
      poll();
      schedulePoll();
    }, state.working.size || state.stopping.size || state.items.some((i) => i.live && !_rcStuck(i, Date.now())) ? _RC_WORKING_POLL_MS : _RC_POLL_MS);
  }

  function stop() {
    state.startGen++;
    if (state.timer) clearTimeout(state.timer);
    state.timer = null;
    state.seq++;
    state.items = [];
    state.loadedFor = null;
    state.unavailable = false;
    state.expanded.clear();
    state.working.clear();
    for (const node of state.nodes.values()) release(node);
    state.nodes = new Map();
    setReply(null);
  }

  function setConversation(detail) {
    const same = state.detail && detail && state.detail.sessionId === detail.sessionId && state.detail.agentId === detail.agentId;
    const wasReadOnly = !!(state.detail && state.detail.readOnly);
    state.detail = detail;
    if (!detail) {
      stop();
      return;
    }
    watchHost();
    if (same) {
      if (wasReadOnly !== !!detail.readOnly) {
        render();
        schedulePoll();
      }
      return;
    }
    stop();
    state.detail = detail;
    const startGen = ++state.startGen;
    whenReady().then(() => {
      if (startGen === state.startGen && state.detail) load();
    });
    schedulePoll();
  }

  function pulse(node) {
    node.classList.remove("is-pulsing");
    void node.offsetWidth;
    node.classList.add("is-pulsing");
    setTimeout(() => node.classList.remove("is-pulsing"), _RC_HIGHLIGHT_MS);
  }

  function findCard(runId) {
    for (const node of state.nodes.values()) {
      if ((node.dataset.runIds || "").split(" ").includes(runId)) return node;
    }
    return null;
  }

  function reveal(node, runId) {
    const entryKey = node.dataset.runIds.split(" ")[0];
    const needsExpand =
      (node.dataset.runCard === "quiet" || node.dataset.runCard === "failed") &&
      node.dataset.runIds.includes(" ") &&
      !state.expanded.has(entryKey);
    let target = node;
    if (needsExpand) {
      state.expanded.add(entryKey);
      render();
      target = findCard(runId) || node;
    }
    const host = getHost();
    if (host) _scrollIntoClearBand(host, target, reducedMotion() ? "auto" : "smooth");
    pulse(target);
    if (state.detail) state.landedFor = keyOf(state.detail);
  }

  function endPending() {
    const pending = state.pending;
    if (!pending) return;
    clearTimeout(pending.timer);
    state.pending = null;
  }

  function givePending() {
    endPending();
    giveUpScroll();
  }

  async function processPending() {
    const pending = state.pending;
    const detail = state.detail;
    if (!pending || pending.busy || !detail) return;
    if (!historyReady(detail) || state.loadedFor !== keyOf(detail)) return;
    const node = findCard(pending.runId);
    if (node) {
      endPending();
      reveal(node, pending.runId);
      return;
    }
    if (pending.looked === keyOf(detail)) {
      givePending();
      return;
    }
    pending.busy = true;
    let found = null;
    try {
      found = await runApi(`/api/chat/agents/${encodeURIComponent(detail.agentSlug)}/runs/${encodeURIComponent(pending.runId)}/conversation`);
    } catch (_err) {
      found = null;
    }
    pending.busy = false;
    if (state.pending !== pending) return;
    if (!found || !found.session_id) {
      givePending();
      return;
    }
    pending.looked = keyOf(detail);
    if (found.session_id !== detail.sessionId) {
      await pending.openConversation(found.session_id, found.live);
      return;
    }
    await load();
    if (state.pending === pending) processPending();
  }

  function showRun(runId, openConversation) {
    if (!runId) return;
    endPending();
    const pending = { runId, openConversation, looked: null, busy: false, timer: null };
    pending.timer = setTimeout(() => {
      if (state.pending === pending) givePending();
    }, _RC_PENDING_GIVE_UP_MS);
    state.pending = pending;
    processPending();
  }

  function historyPending() {
    state.renderedChat = null;
  }

  function historyRendered(chatId) {
    state.renderedChat = chatId;
    processPending();
    land();
  }

  function decorateEcho(bubble, reply) {
    if (!bubble || !reply) return;
    const body = bubble.querySelector(".msg-body") || bubble;
    if (body.querySelector(".msg-run-about")) return;
    body.insertBefore(aboutNode(reply.headline), body.firstChild);
  }

  function aboutNode(headline) {
    return _rcEl("span", "msg-run-about", `About: ${headline}`);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") poll();
  });

  window.addEventListener("agnes:run-cards-ready", () => {
    for (const node of state.nodes.values()) paint(node);
  });

  return {
    setConversation,
    showRun,
    historyRendered,
    historyPending,
    showPending: () => !!state.pending,
    currentReply: () => state.reply,
    clearReply: () => setReply(null),
    decorateEcho,
    aboutNode,
  };
}

const _runCards = _createRunCards({
  api: (path, init) => api(path, init),
  getHost: () => document.getElementById("chat-messages"),
  getSlot: () => document.getElementById("chat-run-reply"),
  getComposer: () => document.getElementById("chat-input"),
  giveUpScroll: () => scrollToLatestMessage(),
  landOn: (card) => _landOnRunCard(card),
  whenReady: () => _whenPainted(),
});

function _landOnRunCard(card) {
  const el = $("chat-messages");
  if (!el) return;
  if (!card) {
    scrollToLatestMessage();
    return;
  }
  const settle = () => {
    _scrollIntoClearBand(el, card);
    noteSelfScroll(el);
    if (!isNearBottom(el)) stopFollowingStream();
  };
  settle();
  requestAnimationFrame(settle);
}

function _clearBand(el) {
  const box = el.getBoundingClientRect();
  let top = box.top;
  let bottom = box.bottom;
  const header = document.querySelector(".cloud-chat-shell.has-thread .cloud-chat-thread-header");
  if (header && header.offsetHeight) top = Math.max(top, header.getBoundingClientRect().bottom);
  const form = $("chat-form");
  if (form && form.offsetHeight && getComputedStyle(form).position === "absolute") {
    bottom = Math.min(bottom, form.getBoundingClientRect().top);
  }
  return { top: top + 16, bottom: bottom - 16 };
}

function _scrollIntoClearBand(el, card, behavior = "auto") {
  const band = _clearBand(el);
  const at = card.getBoundingClientRect();
  const room = band.bottom - band.top;
  const shift = at.height <= room ? at.top - band.top - (room - at.height) / 2 : at.top - band.top;
  el.scrollTo({ top: el.scrollTop + shift, behavior });
}

document.addEventListener("agnes:history-rendered", (e) => _runCards.historyRendered(e.detail && e.detail.chatId));

function _openRunConversation(sessionId, live) {
  const detail = _agentConvDetail;
  if (!detail) return Promise.resolve();
  if (live) {
    const agent = _agentById(detail.agentId);
    return agent ? _openAgentConversationOrFail(_agentPostKey(agent)) : Promise.resolve();
  }
  _agentConversationRowsFor(sessionId, detail.agentId, { archived: true });
  openSession(sessionId);
  return Promise.resolve();
}

function _showRun(runId) {
  if (!runId) return;
  const detail = _agentConvDetail;
  const agent = detail && detail.topic ? _agentById(detail.agentId) : null;
  _runCards.showRun(runId, _openRunConversation);
  if (agent) _openAgentConversationOrFail(_agentPostKey(agent));
}

window.addEventListener("agnes:show-run", (e) => _showRun(e.detail && e.detail.runId));
window.addEventListener("message", (e) => {
  if (e.origin !== window.location.origin || window.parent === window || e.source !== window.parent) return;
  if (e.data && e.data.type === "agnes:show-run") _showRun(e.data.runId);
});

function _switchAgentConversation({ agentRef = null, sessionId = null, agentId = null }) {
  const seq = ++_agentSwitchSeq;
  const isStale = () => seq !== _agentSwitchSeq;
  const target = _agentFromRef(agentRef || agentId);
  if (!target && (agentRef || agentId)) _agentsLoaded = _refreshAgents();
  const current = _agentConvDetail;
  const sameAgent = !!(target && current && current.agentId === target.id);
  _provisional = null;
  if (!sameAgent) {
    ++_openGeneration;
    _beginAgentLoad();
    if (ws) { ws.close(); ws = null; }
    _resetStreamingState();
    _publishAgentConversation(null);
    _endToolGroup();
    setThreadTitle(null);
    setStatus("");
    _clearHistoryLoading();
    if (!(agentRef && !sessionId && _paintProvisional(agentRef))) _paintHistoryLoading();
    _threadWiped = true;
  }
  if (sessionId) {
    if (agentId) _agentConversationRowsFor(sessionId, agentId, {});
    _journeyStart("chat_open");
    openSession(sessionId);
  } else if (agentRef) {
    _openAgentConversationOrFail(agentRef, isStale);
  }
}

window.addEventListener("message", (e) => {
  if (e.origin !== window.location.origin || window.parent === window || e.source !== window.parent) return;
  const data = e.data;
  if (!data || typeof data !== "object") return;
  if (data.type === PREFETCH_MESSAGE) {
    _prefetchAgent(data.agentId);
  } else if (data.type === "agnes:open-agent-conversation" && typeof data.agentRef === "string" && data.agentRef) {
    _switchAgentConversation({ agentRef: data.agentRef });
  } else if (data.type === "agnes:open-session" && typeof data.sessionId === "string" && data.sessionId) {
    if (data.topic === true && typeof data.agentId === "string" && data.agentId) {
      _journeyStart("chat_open");
      openTopicConversation({ session_id: data.sessionId, agent_id: data.agentId, title: null, message_count: null })
        .catch((err) => console.error("chat: could not open the topic", err));
      return;
    }
    _switchAgentConversation({ sessionId: data.sessionId, agentId: typeof data.agentId === "string" ? data.agentId : null });
  }
});

function _publishAgentConversation(detail) {
  _agentConvDetail = detail;
  _runCards.setConversation(detail && !detail.topic ? detail : null);
  window.__agnesAgentConversation = detail;
  if (detail) document.body.dataset.agentConversation = detail.agentId;
  else delete document.body.dataset.agentConversation;
  const shell = document.querySelector(".cloud-chat-shell");
  if (shell) shell.classList.toggle("is-read-only", !!(detail && detail.readOnly));
  const readonlyBar = document.getElementById("chat-readonly-bar");
  if (readonlyBar) readonlyBar.hidden = !(detail && detail.readOnly);
  _syncAgentUrl(detail);
  _syncAgentSelect();
  _paintTopicDescription($("chat-agent-desc"), _selectedAgent());
  const hero = $("chat-hero");
  if (hero && detail && detail.topic) _paintHeroAvatar(hero, _agentById(detail.agentId));
  window.dispatchEvent(new CustomEvent("agnes:agent-conversation", { detail }));
  if (detail) _endAgentLoad();
}

function _syncAgentUrl(detail) {
  try {
    const u = new URL(window.location.href);
    if (detail && detail.agentSlug && !u.searchParams.has("session")) u.searchParams.set("agent", detail.agentSlug);
    else if (!detail) u.searchParams.delete("agent");
    window.history.replaceState({}, "", u.toString());
  } catch (_) {}
  const railNewChat = document.getElementById("new-chat");
  if (railNewChat && detail) {
    railNewChat.classList.remove("on");
    railNewChat.removeAttribute("aria-current");
  }
}

function _agentConversationRowsFor(chatId, agentId, extra) {
  if (_sessionsCache.some(s => s.id === chatId)) return;
  _sessionsCache.unshift({
    id: chatId,
    surface: "web",
    title: null,
    agent_id: agentId || null,
    started_at: new Date().toISOString(),
    last_message_at: null,
    pinned: false,
    pinned_at: null,
    paused: false,
    status: null,
    subject: null,
    artifact_chat: null,
    memory_off: false,
    agent_is_default: false,
    ...extra,
  });
}

async function _ensureSessionAgent(chatId) {
  if (_sessionsCache.some(s => s.id === chatId)) return;
  try {
    const page = await api("/api/chat/sessions?all=true&limit=200");
    const row = ((page && page.sessions) || []).find(s => s.id === chatId);
    if (row && !_sessionsCache.some(s => s.id === chatId)) _sessionsCache.push(row);
  } catch (_err) {
    return;
  }
}

function _isEmptyAgentSession(chatId, agentId) {
  if (_agentConversationsOn()) return false;
  const meta = _sessionsCache.find(s => s.id === chatId);
  return !!meta && meta.agent_id === agentId && !meta.archived && meta.message_count === 0;
}

async function _syncAgentConversation(chatId) {
  const seq = ++_agentConvSeq;
  const stale = () => seq !== _agentConvSeq || chatId !== currentChatId;
  const prev = _agentConvDetail;
  if (prev && prev.agentId !== _currentAgentId) {
    _publishAgentConversation(null);
  } else if (prev && !prev.sessionId) {
    const cached = _sessionsCache.find(s => s.id === chatId);
    const topic = _isTopicMeta(cached) ? { title: cached.title || "Untitled topic", closed: !!cached.closed_at } : null;
    _publishAgentConversation({
      ...prev,
      sessionId: chatId,
      readOnly: false,
      liveSessionId: topic ? prev.liveSessionId || null : chatId,
      topic,
    });
  } else if (prev && prev.sessionId !== chatId) {
    const cached = _sessionsCache.find(s => s.id === chatId);
    const topic = _isTopicMeta(cached) ? { title: cached.title || "Untitled topic", closed: !!cached.closed_at } : null;
    _publishAgentConversation({
      ...prev,
      sessionId: chatId,
      readOnly: !topic && (!!(cached && cached.archived) || (!!prev.liveSessionId && chatId !== prev.liveSessionId)),
      topic,
    });
  }
  await _agentsLoaded;
  if (stale()) return;
  if (!_sessionsCache.some(s => s.id === chatId)) {
    await _whenPainted(chatId);
    if (stale()) return;
    await _ensureSessionAgent(chatId);
    if (stale()) return;
    if (!_sessionsCache.some(s => s.id === chatId) && _agentTopicsOn()) {
      const view = await _fetchThread(chatId);
      if (stale()) return;
      if (view && view.kind === "topic") {
        _agentConversationRowsFor(chatId, view.agent_id, {
          agent_thread: "topic",
          title: view.title,
          message_count: view.message_count,
        });
      }
    }
    const found = _sessionsCache.find(s => s.id === chatId);
    if (found && found.agent_id && !_currentAgentId) {
      _currentAgentId = found.agent_id;
      _syncAgentIdentity();
    }
  }
  const agent = _agentById(_currentAgentId);
  if (!agent || agent.is_default) {
    _publishAgentConversation(null);
    _endAgentLoad();
    return;
  }
  const base = { agentId: agent.id, agentSlug: agent.slug || agent.id, topic: null };
  if (_isTopicMeta(_sessionsCache.find(s => s.id === chatId))) {
    await _whenPainted(chatId);
    if (stale()) return;
    const view = await _fetchThread(chatId);
    if (stale()) return;
    if (!view || view.kind !== "topic" || view.agent_id !== agent.id) {
      _publishAgentConversation(null);
      _endAgentLoad();
      return;
    }
    _publishAgentConversation({
      ...base,
      sessionId: chatId,
      readOnly: false,
      liveSessionId: _agentConvDetail && _agentConvDetail.agentId === agent.id ? _agentConvDetail.liveSessionId : null,
      topic: { title: view.title || "Untitled topic", closed: !!view.closed_at },
    });
    return;
  }
  const hint = _agentConvHint;
  if (hint && hint.sessionId === chatId && hint.agentId === agent.id) {
    _agentConvHint = null;
    _publishAgentConversation({ ...base, sessionId: chatId, readOnly: false, liveSessionId: chatId });
    return;
  }
  if (_isEmptyAgentSession(chatId, agent.id)) {
    _publishAgentConversation({ ...base, sessionId: chatId, readOnly: false, liveSessionId: chatId });
    return;
  }
  await _whenPainted(chatId);
  if (stale()) return;
  let data;
  try {
    data = await api(`/api/chat/agents/${encodeURIComponent(_agentPostKey(agent))}/conversations`);
  } catch (_err) {
    if (!stale()) {
      _publishAgentConversation(null);
      _endAgentLoad();
    }
    return;
  }
  if (stale()) return;
  const row = ((data && data.items) || []).find(i => i.id === chatId);
  if (!row) {
    const view = _agentTopicsOn() ? await _fetchThread(chatId) : null;
    if (stale()) return;
    if (view && view.kind === "topic" && view.agent_id === agent.id) {
      const meta = _sessionsCache.find(s => s.id === chatId);
      if (meta) meta.agent_thread = "topic";
      _publishAgentConversation({
        ...base,
        sessionId: chatId,
        readOnly: false,
        liveSessionId: data.live_session_id || null,
        topic: { title: view.title || "Untitled topic", closed: !!view.closed_at },
      });
      _syncTopicChrome(chatId);
      return;
    }
    _publishAgentConversation(null);
    _endAgentLoad();
    return;
  }
  _publishAgentConversation({
    ...base,
    sessionId: chatId,
    readOnly: !!row.archived || !row.live,
    liveSessionId: data.live_session_id || null,
  });
}

const INLINE_OPEN_MAX_AGE_MS = 30 * 1000;
const INLINE_OPEN_CLOCK_SKEW_MS = 5 * 1000;
let _inlineOpen;
let _inlineHistory = null;

function _takeInlineConversation(agentRef) {
  if (_inlineOpen === undefined) {
    _inlineOpen = null;
    try {
      const node = document.getElementById("chat-inline-open-data");
      const data = node ? JSON.parse(node.textContent) : null;
      if (data && data.conversation && data.history && Number.isFinite(data.generated_at)) _inlineOpen = data;
    } catch (_) {}
  }
  const data = _inlineOpen;
  if (!data) return null;
  _inlineOpen = null;
  const body = document.body.dataset;
  const lean = data.conversation;
  const age = Date.now() - data.generated_at;
  if (
    data.agent_ref !== agentRef ||
    age > INLINE_OPEN_MAX_AGE_MS ||
    age < -INLINE_OPEN_CLOCK_SKEW_MS ||
    body.viewAs === "1" ||
    !body.ident ||
    data.ident !== body.ident ||
    !_snapshots.identityHolds() ||
    !_agentConversationsOn() ||
    !lean.session_id ||
    !lean.agent_id
  ) {
    return null;
  }
  _inlineHistory = { chatId: lean.session_id, envelope: data.history, generatedAt: data.generated_at };
  return lean;
}

function _takeInlineHistory(chatId) {
  const held = _inlineHistory;
  _inlineHistory = null;
  if (!held || held.chatId !== chatId || !_snapshots.identityHolds()) return null;
  const age = Date.now() - held.generatedAt;
  if (age > INLINE_OPEN_MAX_AGE_MS || age < -INLINE_OPEN_CLOCK_SKEW_MS) return null;
  return held.envelope;
}

async function _resolveAgentSession(agentRef) {
  const inlined = _takeInlineConversation(agentRef);
  if (inlined) {
    return { id: inlined.session_id, agent_id: inlined.agent_id, title: null, memory_off: inlined.memory_off === true };
  }
  if (_agentConversationsOn()) {
    try {
      const lean = await _sharedGet(`/api/v1/agents/${encodeURIComponent(agentRef)}/conversation`);
      if (lean && lean.session_id && lean.agent_id) {
        return { id: lean.session_id, agent_id: lean.agent_id, title: null, memory_off: lean.memory_off === true };
      }
    } catch (_err) {}
  }
  const data = await api(`/api/chat/agents/${encodeURIComponent(agentRef)}/conversation`);
  return data.session;
}

async function openAgentConversation(agentRef, isStale) {
  _flushUserNoteDismissals();
  let session;
  try {
    session = await _resolveAgentSession(agentRef);
  } catch (err) {
    _lookupFailed(agentRef, err);
    if (!_isNoConversationYet(err)) throw err;
    if (isStale && isStale()) return null;
    return _openAgentLanding(agentRef, _agentConversationsOn(), isStale);
  }
  if (isStale && isStale()) return null;
  if (_snapshots.enabled() && _readerOwnsAgent(session.agent_id || agentRef)) {
    _mainSessionIds.add(session.id);
    _snapshots.setHint([agentRef, session.agent_id], session.id);
  }
  if (session.id === currentChatId && !_threadWiped && !_provisional) {
    if (!_agentConvDetail || _agentConvDetail.sessionId !== session.id || _agentConvDetail.readOnly) {
      _agentConvHint = { agentId: session.agent_id, sessionId: session.id };
      _syncAgentConversation(session.id);
    }
    return session.id;
  }
  await _releaseEmptyCurrentSession();
  if (isStale && isStale()) return null;
  _agentConversationRowsFor(session.id, session.agent_id, {
    title: session.title || null,
    memory_off: session.memory_off === true,
    ...(_agentConversationsOn() ? { agent_thread: "main" } : {}),
  });
  _agentConvHint = { agentId: session.agent_id, sessionId: session.id };
  setThreadTitle(null);
  openSession(session.id);
  if (document.documentElement.dataset.embedded !== "pane") {
    try {
      await loadSidebar();
    } catch (err) {
      console.warn("chat: sidebar refresh failed after opening agent conversation", err);
    }
  }
  return session.id;
}

function _isNoConversationYet(err) {
  return !!err && err.status === 404 && err.code === "conversation_not_found";
}

async function _openAgentLanding(agentRef, main, isStale) {
  _dropProvisionalPaint();
  await _releaseEmptyCurrentSession();
  await _agentsLoaded;
  if (isStale && isStale()) return null;
  const agent = _agentFromRef(agentRef);
  if (ws) { ws.close(); ws = null; }
  _switchComposerDraft(null);
  currentChatId = null;
  _syncSubjectLine(null);
  _syncArtifactsStrip(null);
  ChatAttachments.setChatId(null);
  window.agnesSessionStatus?.setCurrent(null);
  _syncSessionUrl(null);
  markActiveSidebar(null);
  _markConversationNotStarted();
  setTurnInFlight(false);
  const host = $("chat-messages");
  if (host) host.innerHTML = "";
  _clearTranscriptItems();
  _clearHistoryLoading();
  _endToolGroup();
  setStatus("");
  setThreadTitle(null);
  _threadWiped = false;
  _currentAgentId = null;
  _pendingAgentSlug = agent ? _agentPostKey(agent) : agentRef;
  _pendingAgentId = agent && !agent.is_default ? agent.id : null;
  _pendingAgentPicked = true;
  _agentLanding = { agentRef: agent ? agent.id : agentRef, main: !!main };
  _setAgentRefusal(false);
  _syncAgentIdentity();
  if (agent && agent.greeting) {
    hideCapabilities();
    renderMessage({ role: "assistant", content: agent.greeting });
  }
  if (agent && !agent.is_default) {
    _publishAgentConversation({
      agentId: agent.id,
      agentSlug: agent.slug || agent.id,
      sessionId: null,
      readOnly: false,
      liveSessionId: null,
    });
  } else {
    _publishAgentConversation(null);
  }
  _endAgentLoad();
  if (!(agent && agent.greeting)) showCapabilities();
  return null;
}

function _openEmbeddedAgentEarly() {
  if (document.documentElement.dataset.embedded !== "pane") return null;
  if (_initialSessionId || currentChatId || _initialRestorePromise) return null;
  const params = new URLSearchParams(window.location.search);
  if (!params.get("agent") || params.get("artifact")) return null;
  const agentRef = _takeAgentSlugFromUrl();
  if (!agentRef) return null;
  hideCapabilities();
  _pendingMemoryOff = false;
  const seq = ++_agentSwitchSeq;
  return _openAgentConversationOrFail(agentRef, () => seq !== _agentSwitchSeq);
}

function _landingStartsMainConversation() {
  return !!(_agentLanding && _agentLanding.main);
}

function _startMainConversationFromLanding() {
  return openMainConversation(_agentLanding.agentRef, { create: true });
}

function _agentFromRef(ref) {
  if (!ref) return null;
  const pool = [..._agentsCache, ..._runnableAgents, ..._knownAgents];
  return pool.find(a => a.id === ref) || pool.find(a => a.slug === ref) || null;
}

async function _openAgentConversationOrFail(agentRef, isStale) {
  if (document.documentElement.dataset.embedded !== "pane") {
    window.location.assign(`/agents?open=${encodeURIComponent(agentRef)}`);
    return;
  }
  try {
    await openAgentConversation(agentRef, isStale);
  } catch (err) {
    if (isStale && isStale()) return;
    console.error("chat: could not open the agent conversation", err);
    _dropProvisionalPaint();
    _endAgentLoad();
    if (_threadWiped) showCapabilities();
    const refused = _isAgentRefusal(err);
    if (!refused && !handleExpiredSession(err) && window.appToast) {
      window.appToast({ kind: requestErrorTone(err.status, err.code || err.message), msg: _agentStartMessage(err) });
    }
    if (refused && !currentChatId) _setAgentRefusal(true);
  }
}

window.addEventListener("agnes:agent-conversation-ready", () => {
  window.dispatchEvent(new CustomEvent("agnes:agent-conversation", { detail: _agentConvDetail }));
});

window.addEventListener("agnes:open-session", (e) => {
  const id = e.detail && e.detail.sessionId;
  if (!id) return;
  if (e.detail.agentId) _agentConversationRowsFor(id, e.detail.agentId, { archived: e.detail.archived === true });
  _journeyStart("chat_open");
  openSession(id);
});

window.addEventListener("agnes:open-topic", (e) => {
  const d = e.detail;
  if (!d || !d.sessionId || !d.agentId) return;
  _journeyStart("chat_open");
  openTopicConversation({
    session_id: d.sessionId,
    agent_id: d.agentId,
    title: d.title || null,
    message_count: typeof d.messageCount === "number" ? d.messageCount : null,
  })
    .then(() => {
      const rail = _hostRail();
      if (rail) rail.reload();
    })
    .catch((err) => {
      console.error("chat: could not open the topic", err);
      if (window.appToast) window.appToast({ kind: requestErrorTone(err.status, err.code || err.message), msg: "The topic could not be opened. Try again." });
    });
});

window.addEventListener("agnes:topic-action", async (e) => {
  const action = e.detail && e.detail.action;
  if (!_openTopicIsCurrent() && currentChatId) await _syncTopicChrome(currentChatId);
  if (action === "close") closeOpenTopic();
  else if (action === "reopen") reopenOpenTopic();
  else if (action === "rename") renameOpenTopic();
});

window.addEventListener("agnes:open-agent-conversation", (e) => {
  const ref = e.detail && e.detail.agentRef;
  if (ref) _openAgentConversationOrFail(ref);
});

document.addEventListener("click", (e) => {
  if (!e.target.closest || !e.target.closest("#chat-readonly-back")) return;
  const detail = _agentConvDetail;
  const agent = detail ? _agentById(detail.agentId) : null;
  if (agent) _openAgentConversationOrFail(_agentPostKey(agent));
});

function _applyMainConversationTitles() {
  const rail = window.railAgents;
  if (!rail) return;
  for (const s of _sessionsCache) {
    if (s.agent_thread !== "main") continue;
    const row = rail.rowForSession(s.id);
    const started = s.message_count > 0 || (s.id === currentChatId && _sessionHasTurns);
    if (row && started) s.title = row.agent_name;
  }
}

function _currentMainConversation() {
  const meta = currentChatId ? _sessionsCache.find(s => s.id === currentChatId) : null;
  if (!meta || meta.agent_thread !== "main") return null;
  const rail = _hostRail();
  const row = rail ? rail.rowForSession(meta.id) : null;
  return { meta, row };
}

function _currentTopicMeta() {
  const meta = currentChatId ? _sessionsCache.find(s => s.id === currentChatId) : null;
  return _isTopicMeta(meta) ? meta : null;
}

function _paintTopicBanner(closed) {
  _openTopicClosed = closed;
  if (typeof _syncThreadMoreVisibility === "function") _syncThreadMoreVisibility();
  const banner = $("chat-topic-banner");
  if (banner) banner.hidden = !closed;
  const ta = $("chat-input");
  const send = document.querySelector("#chat-form .cloud-chat-send-btn");
  if (closed) {
    if (document.documentElement.dataset.embedded !== "pane") hideCapabilities();
    if (ta) {
      if (!("topicPlaceholderSaved" in ta.dataset)) ta.dataset.topicPlaceholderSaved = ta.placeholder;
      ta.disabled = true;
      ta.placeholder = "This topic is done";
    }
    if (send) send.disabled = true;
    return;
  }
  if (ta && "topicPlaceholderSaved" in ta.dataset) {
    ta.placeholder = ta.dataset.topicPlaceholderSaved;
    delete ta.dataset.topicPlaceholderSaved;
  }
  const meta = currentChatId ? _sessionsCache.find(s => s.id === currentChatId) : null;
  _paintPausedComposer(meta ? _agentById(meta.agent_id) : null);
}

async function _syncTopicChrome(chatId) {
  if (!_agentTopicsOn()) return;
  const meta = _sessionsCache.find(s => s.id === chatId);
  if (meta && !_isTopicMeta(meta)) {
    _openTopic = null;
    if (_openTopicClosed) _paintTopicBanner(false);
    return;
  }
  if (!meta && !_historyPaging.has(chatId)) return;
  const view = await _fetchThread(chatId);
  if (chatId !== currentChatId) return;
  if (!view || view.kind !== "topic") {
    _openTopic = null;
    if (_openTopicClosed) _paintTopicBanner(false);
    return;
  }
  _openTopic = view;
  if (meta) meta.closed_at = view.closed_at || null;
  if (!meta) {
    _sessionsCache.unshift({
      id: view.session_id,
      surface: "web",
      title: view.title,
      agent_id: view.agent_id,
      agent_thread: "topic",
      started_at: view.last_message_at || new Date().toISOString(),
      last_message_at: view.last_message_at,
      message_count: view.message_count,
      pinned: false,
      pinned_at: null,
      paused: false,
      status: null,
      subject: null,
      artifact_chat: null,
      memory_off: false,
    });
    _syncAgentIdentity();
  }
  setThreadTitle(view.title || "Untitled topic");
  _paintTopicBanner(!!view.closed_at);
  if (_agentConvDetail && _agentConvDetail.sessionId === view.session_id) {
    _publishAgentConversation({
      ..._agentConvDetail,
      topic: { title: view.title || "Untitled topic", closed: !!view.closed_at },
    });
  }
  if (!view.closed_at) _markTopicRead(view);
}

async function _fetchThread(sessionId) {
  try {
    return await api(`/api/v1/agent-threads/${encodeURIComponent(sessionId)}`);
  } catch (_err) {
    return null;
  }
}

async function _markTopicRead(view) {
  const rail = await _hostRailReady();
  if (!rail || document.visibilityState !== "visible" || !view.unread) return;
  rail.markThreadRead(view.session_id, view.agent_post_seq);
}

function _applyTopicState(view) {
  const meta = _sessionsCache.find(s => s.id === view.session_id);
  if (meta) {
    meta.title = view.title;
    meta.closed_at = view.closed_at || null;
  }
  if (view.session_id === currentChatId) {
    _openTopic = view;
    setThreadTitle(view.title || "Untitled topic");
    _paintTopicBanner(!!view.closed_at);
    if (_agentConvDetail && _agentConvDetail.sessionId === view.session_id) {
      _publishAgentConversation({
        ..._agentConvDetail,
        topic: { title: view.title || "Untitled topic", closed: !!view.closed_at },
      });
    }
  }
  const rail = _hostRail();
  if (rail) {
    rail.invalidateClosed(view.agent_id);
    rail.reload();
  }
}

function _topicErrorMessage(err, fallback) {
  if (err.code === "turn_running") return "The agent is still answering in this topic. Close it when the answer is done.";
  if (err.code === "topic_limit_reached") {
    const limit = err.detail && err.detail.limit;
    return limit
      ? `You already have ${limit} open topics with this agent. Close one to open another.`
      : "You already have the most open topics allowed with this agent. Close one to open another.";
  }
  return fallback;
}

function _openTopicIsCurrent() {
  return !!_openTopic && _openTopic.session_id === currentChatId;
}

async function _patchOpenTopic(body, failure) {
  if (!_openTopicIsCurrent()) return;
  try {
    const view = await api(`/api/v1/agent-threads/${encodeURIComponent(_openTopic.session_id)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    _applyTopicState(view);
  } catch (err) {
    showToast(_topicErrorMessage(err, failure), requestErrorTone(err.status, err.code || err.message));
  }
}

async function renameOpenTopic() {
  if (!_openTopicIsCurrent() || typeof window.promptModal !== "function") return;
  const renamingId = _openTopic.session_id;
  const next = await window.promptModal({
    title: "Rename topic",
    message: "This is the name shown under the agent in the sidebar.",
    defaultValue: _openTopic.title || "",
    placeholder: "Topic title",
    confirmText: "Rename",
  });
  if (next === null) return;
  const title = next.trim();
  if (!_openTopicIsCurrent() || _openTopic.session_id !== renamingId) return;
  if (!title || title === (_openTopic.title || "")) return;
  await _patchOpenTopic({ title }, "The topic could not be renamed. Try again.");
}

async function closeOpenTopic() {
  await _patchOpenTopic({ closed: true }, "The topic could not be marked done. Try again.");
}

async function reopenOpenTopic() {
  await _patchOpenTopic({ closed: false }, "The topic could not be reopened. Try again.");
}

async function openTopicConversation(topic) {
  _flushUserNoteDismissals();
  await _releaseEmptyCurrentSession();
  if (!_sessionsCache.some(s => s.id === topic.session_id)) {
    _sessionsCache.unshift({
      id: topic.session_id,
      surface: "web",
      title: topic.title,
      agent_id: topic.agent_id,
      agent_thread: "topic",
      started_at: topic.last_message_at || new Date().toISOString(),
      last_message_at: topic.last_message_at,
      message_count: topic.message_count == null ? 1 : topic.message_count,
      pinned: false,
      pinned_at: null,
      paused: false,
      status: null,
      subject: null,
      artifact_chat: null,
      memory_off: false,
    });
  }
  setThreadTitle(topic.title || "Untitled topic");
  await openSession(topic.session_id);
  return topic.session_id;
}

document.addEventListener("click", (event) => {
  const reopen = event.target.closest && event.target.closest("#chat-topic-reopen");
  if (reopen && _openTopicIsCurrent()) reopenOpenTopic();
});

function _hostRail() {
  if (window.railAgents) return window.railAgents;
  if (!window.parent || window.parent === window) return null;
  try {
    return window.parent.railAgents || null;
  } catch (_) {
    return null;
  }
}

function _hostRailReady() {
  if (_hostRail() || !window.parent || window.parent === window) {
    return Promise.resolve(_hostRail());
  }
  return new Promise((resolve) => {
    try {
      if (window.parent.document.readyState === "complete") return resolve(null);
      window.parent.addEventListener("load", () => resolve(_hostRail()), { once: true });
    } catch (_) {
      resolve(null);
    }
  });
}

async function _markMainConversationRead(chatId) {
  const rail = await _hostRailReady();
  if (!rail || document.visibilityState !== "visible") return;
  let row = rail.rowForSession(chatId);
  if (!row) {
    await rail.reload();
    row = rail.rowForSession(chatId);
  }
  if (!row || chatId !== currentChatId || !row.unread) return;
  rail.markRead(row.agent_id, row.agent_post_seq);
}

async function openMainConversation(agentRef, { create = false } = {}) {
  _flushUserNoteDismissals();
  await _releaseEmptyCurrentSession();
  let view;
  try {
    view = await api(
      `/api/v1/agents/${encodeURIComponent(agentRef)}/conversation`,
      create ? { method: "POST", body: "{}" } : undefined,
    );
  } catch (err) {
    if (err.status === 409 && err.code === "agent_conversations_disabled") {
      return create ? newChat(agentRef) : _openAgentLanding(agentRef, false);
    }
    if (!create && _isNoConversationYet(err)) return _openAgentLanding(agentRef, true);
    throw err;
  }
  if (create) _agentConvHint = { agentId: view.agent_id, sessionId: view.session_id };
  const railRow = window.railAgents ? window.railAgents.rowForSession(view.session_id) : null;
  const agent = _agentById(view.agent_id);
  const existing = _sessionsCache.find(s => s.id === view.session_id);
  const name = (railRow && railRow.agent_name) || (agent && agent.name) || null;
  if (existing) {
    existing.agent_thread = "main";
    if (name && existing.message_count > 0) existing.title = name;
  } else {
    _sessionsCache.unshift({
      id: view.session_id,
      surface: "web",
      title: view.message_count > 0 ? name : null,
      agent_id: view.agent_id,
      agent_thread: "main",
      started_at: view.last_message_at || new Date().toISOString(),
      last_message_at: view.last_message_at,
      message_count: view.message_count,
      pinned: false,
      pinned_at: null,
      paused: false,
      status: null,
      subject: null,
      artifact_chat: null,
      memory_off: false,
    });
  }
  setThreadTitle(null);
  await openSession(view.session_id);
  if (window.railAgents) await window.railAgents.reload();
  return view.session_id;
}


async function _reconcileOpenTopicWithRail(meta) {
  const rail = _hostRail();
  if (!rail || !_agentTopicsOn()) return;
  const chatId = meta.id;
  const listed = rail.topicForSession(chatId);
  const closedHere = _openTopicClosed;
  const renamed = !!(listed && _openTopicIsCurrent() && (listed.title || null) !== (_openTopic.title || null));
  if (renamed || (listed && closedHere) || (!listed && !closedHere && _openTopicIsCurrent())) {
    await _syncTopicChrome(chatId);
    return;
  }
  if (!listed || !listed.unread || document.visibilityState !== "visible" || _turnInFlight) return;
  const reconciled = await reconcileHistory(chatId).catch(() => null);
  if (reconciled && reconciled.ok && !reconciled.superseded && chatId === currentChatId) {
    rail.markThreadRead(chatId, listed.agent_post_seq);
  }
}

async function _onAgentConversationsUpdated() {
  _applyMainConversationTitles();
  const openTopicMeta = _currentTopicMeta();
  if (openTopicMeta) {
    await _reconcileOpenTopicWithRail(openTopicMeta);
    return;
  }
  const current = _currentMainConversation();
  if (!current) return;
  if (current.row) _resyncOpenSessionMeta();
  if (!current.row || !current.row.unread || document.visibilityState !== "visible") return;
  if (_turnInFlight) return;
  const chatId = current.meta.id;
  const reconciled = await reconcileHistory(chatId).catch(() => null);
  if (reconciled && reconciled.ok && !reconciled.superseded) _markMainConversationRead(chatId);
}

document.addEventListener("agnes:agent-conversations-updated", _onAgentConversationsUpdated);
if (document.documentElement.dataset.embedded === "pane" && window.parent !== window) {
  try {
    const hostDocument = window.parent.document;
    hostDocument.addEventListener("agnes:agent-conversations-updated", _onAgentConversationsUpdated);
    window.addEventListener("pagehide", () => {
      hostDocument.removeEventListener("agnes:agent-conversations-updated", _onAgentConversationsUpdated);
    });
  } catch (_) {}
}

async function newChat(agentSlug, artifactId, options = {}) {
  _flushUserNoteDismissals();
  await _releaseEmptyCurrentSession();
  const { ask = false, dockVersion = null, attachUploadIds = [], onAttached = null, actionPreview = null } = options;
  const following = _chipsThatFollowANewChat();
  const body = { surface: "web" };
  if (agentSlug) body.agent_slug = agentSlug;
  if (!actionPreview && _memoryOffForNewChat(agentSlug, artifactId)) body.memory_off = true;
  if (actionPreview) body.action_preview = actionPreview;
  if (artifactId) {
    // Seeds a normal, full-tool session that knows which artifact it is
    // about — see `_takeArtifactIdFromUrl` and `app/chat/profile_context.py`.
    body.profile = "artifact-discuss";
    body.profile_context = ask ? { artifact_id: artifactId, ask: true } : { artifact_id: artifactId };
  }
  const followerIds = await _followersStillUploaded(following.map((item) => item.uploadId));
  let wantedIds = [...new Set([...attachUploadIds, ...followerIds])];
  let created = null;
  while (!created) {
    try {
      created = await api("/api/chat/sessions", {
        method: "POST",
        body: JSON.stringify(wantedIds.length ? { ...body, attach_upload_ids: wantedIds } : body),
      });
    } catch (err) {
      const staleFollower = (err.status === 404 || err.status === 409) && wantedIds.length > attachUploadIds.length;
      if (!staleFollower) throw err;
      wantedIds = attachUploadIds;
    }
  }
  _pendingMemoryOff = false;
  const attachedIds = created.attached_upload_ids || [];
  for (const item of following) if (attachedIds.includes(item.uploadId)) item.uploadChatId = created.id;
  if (onAttached) onAttached(created.id, attachedIds);
  // Reset the thread title — a brand-new session has no real title
  // yet, so the empty-state should show the capability panel and not
  // a stale label from the previous conversation.
  setThreadTitle(null);
  // The created session becomes the ROUTING TARGET before anything else here
  // waits on the network. `openSession`'s synchronous prefix does that: it
  // claims `currentChatId`, closes the previous conversation's socket and
  // wipes the transcript ahead of its own history fetch. It used to run only
  // after the sidebar fetch below, and for that whole round trip the composer
  // was live while `currentChatId` (and an OPEN socket) still named the
  // conversation being left — a fast first prompt went there (review on this
  // change). The cache row is what `openSession` reads the agent id from (the
  // greeting decision in `loadAndRenderHistory`); `loadSidebar` replaces it
  // with the server's copy a moment later, and it is empty, so `_showsInRail`
  // keeps it out of the list either way.
  _sessionsCache.unshift({
    id: created.id,
    surface: created.surface,
    title: created.title || null,
    agent_id: created.agent_id || null,
    started_at: new Date().toISOString(),
    last_message_at: null,
    message_count: 0,
    pinned: false,
    pinned_at: null,
    paused: false,
    status: null,
    subject: created.subject || null,
    artifact_chat: created.artifact_chat || null,
    memory_off: created.memory_off === true,
    agent_is_default: actionPreview ? (_agentById(created.agent_id) || {}).is_default === true : _isDefaultAgentSlug(agentSlug),
  });
  // A pending `chat_new` is this create's; the open below claims it.
  _journeyTag("chat_new", "opening");
  if (dockVersion) _pendingDockVersion = { chatId: created.id, version: dockVersion };
  _unsentChats.add(created.id);
  openSession(created.id, created.ws_url);
  // `openSession` claimed `chat_new` for this generation before its first await.
  const openGen = _openGeneration;
  // …and show the landing NOW. The session has nothing in it by construction,
  // so what it opens onto is known here, while `loadAndRenderHistory` (started
  // by the call above) shows it only once its fetch returns — the panel it has
  // just wiped sat empty with the composer at its foot until then, and the
  // hero popped in. The reload re-derives this identical state and paints
  // nothing new. An agent that opens with an authored greeting is left to that
  // reload: it would hide the hero again to render the greeting, which is
  // exactly the flash this block exists to prevent.
  //
  // Decided on SETTLED agent data: `initAgentSelect` runs at boot without being
  // awaited, and the `/chat?agent=` deep link reaches this line while its
  // fetch is still in flight — a lookup against the empty cache took the
  // landing branch for an agent that greets, which is the very flash the block
  // exists to prevent (review on this change). `_agentsLoaded` settles either
  // way (it never rejects), and after the first paint it is already resolved.
  await _agentsLoaded;
  const agent = _agentById(created.agent_id);
  if (!(agent && agent.greeting)) {
    showCapabilities();
    // The landing IS the new conversation, usable now: `chat_new` ends when
    // it paints, not after the history fetch that re-derives it. A greeting
    // agent is ready only once its greeting renders — the history path ends it.
    _journeyEndAfterPaint("chat_new", openGen);
  }
  // The session is already open at this point (claimed above by
  // `openSession`) — a sidebar refresh failure here must not reject
  // `newChat`, or a caller awaiting it (the `/chat?artifact=` deep link)
  // takes the catch branch and shows a failed-start toast, skipping
  // `_prefillArtifactStarter`, even though the conversation is live.
  try {
    await loadSidebar();
  } catch (err) {
    console.warn("chat: sidebar refresh failed after opening new session", err);
  }
  // The session this call created — NOT `currentChatId`, which the reader
  // may have re-pointed during the two awaits above. A caller that wants to
  // act on the new conversation (the `/chat?artifact=` prefill) pins to this.
  _syncMemoryControl();
  return created.id;
}

/** A chat_id for an upload that may fire before any session exists (paste,
 *  drop, or either "+" upload dialog on the fresh landing page — TEAG-212).
 *  `chat_id` is required and scopes delivery to one conversation, but
 *  `newChat`/`ensureWsReady` only create that conversation ON SEND — so an
 *  upload landing here with `currentChatId` still null recorded against an
 *  empty id, one the real session (created moments later, on send) could
 *  never match, and the file silently never reached it (#2869). Creating
 *  the session now, at upload time, instead of waiting for
 *  send is exactly what "+ New chat" already does before its own landing
 *  paints — this just does it a little earlier, from the first attachment
 *  rather than the first click. */
let _pendingUploadChatId = null;
async function _ensureUploadChatId() {
  if (currentChatId) return currentChatId;
  // Several files dropped/pasted at once each call this independently, with
  // no `await` between them before the first `newChat()` sets `currentChatId`
  // — without sharing ONE in-flight call, each file's upload raced its own
  // `newChat()`, and only the LAST one to finish stayed `currentChatId`,
  // stranding the earlier files under a chat now abandoned (#2869, round 2).
  if (!_pendingUploadChatId) {
    // Same agent `ensureWsReady`'s own no-session branch would pick on
    // send — a picked-but-unbound agent (the switcher's `choose`, above)
    // ignored here created the chat under the DEFAULT agent instead, and
    // the first send then created a SECOND, differently-agent-bound chat
    // and switched to it, stranding this upload's chat_id in the abandoned
    // first one (#2869, round 2).
    _pendingUploadChatId = (_landingStartsMainConversation()
      ? _startMainConversationFromLanding()
      : newChat(_pendingAgentSlug || undefined)
    ).finally(() => {
      _pendingUploadChatId = null;
    });
  }
  await _pendingUploadChatId;
  return currentChatId;
}

/** What the transcript on screen was rendered FROM — the conversation and a
 *  fingerprint of the `/messages` payload `loadAndRenderHistory` last drew.
 *  `reconcileHistory` compares a fresh fetch against it, so the reconciliation
 *  every open arms (`_historyRecheckPending`) redraws the transcript only when
 *  something actually changed in the REST-fetch-to-attach gap. Cleared the
 *  moment a render wipes the panel and set again only by a fetch that
 *  succeeded, so a failed or superseded load can never pass for "unchanged". */
let _renderedHistory = { chatId: null, fingerprint: null };

//: Which conversation's history the last successful fetch was for — the only
//: proof that "no turns" means no turns. `_sessionHasTurns` starts out false
//: on a switch, so before this equals `currentChatId` it is not evidence.
let _historyLoadedFor = null;

/** A cheap identity for one `/messages` payload: message ids, roles, a digest
 *  of each body and the tool-call counts, in order. Notices a turn that landed
 *  (new rows) and a message that finalized or was rewritten (a different
 *  body) — a body LENGTH was the first cut, and a same-length replacement
 *  slipped past it (review on this change). One linear pass over text the
 *  browser already holds, once per open. */
function _historyFingerprint(history) {
  if (!Array.isArray(history)) return null;
  return JSON.stringify(
    history.map(m => [
      m.id ?? m.created_at ?? null,
      m.role,
      _fnv1a(m.content || ""),
      Array.isArray(m.tool_calls) ? m.tool_calls.length : 0,
      Array.isArray(m.files) ? m.files.map(f => `${f.path}:${f.size_bytes}`).join("|") : "",
    ]),
  );
}

/** 32-bit FNV-1a over a string: a stable, allocation-free digest for
 *  `_historyFingerprint`. Not cryptographic and not meant to be — a collision
 *  costs one skipped redraw of a transcript the next open re-fetches anyway. */
function _fnv1a(str) {
  let h = 0x811c9dc5;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h;
}

/** The reconciliation `openSession` arms for the first `ready` after every
 *  open (see `_historyRecheckPending`): fetch the transcript again and redraw
 *  it ONLY if it differs from what `loadAndRenderHistory` just put on screen.
 *
 *  It used to call `loadAndRenderHistory` outright, which wipes
 *  `#chat-messages` synchronously and rebuilds every bubble — so every click
 *  on a conversation, and every "+ New chat", painted the panel twice within
 *  a few hundred milliseconds. Whether the second paint was needed was never
 *  asked, and the answer is "almost never": a turn has to finish in the gap
 *  between the REST fetch and the socket attach. Asking first is the whole
 *  change — the common case now costs one GET and no paint, and the rare gap
 *  is still recovered by exactly the redraw this always did.
 *
 *  Returns the shape `loadAndRenderHistory` returns, so `_historyRecheckInFlight`
 *  can await either. A fetch that fails leaves the transcript alone: it came
 *  from a fetch that succeeded moments ago, and a recheck that could not run is
 *  not evidence against it. An expired login still gets its redirect. When the
 *  transcript DID change, the payload in hand is what gets drawn — handed to
 *  the renderer as `prefetched`, so the redraw never depends on a third request
 *  that could fail after the wipe and leave a blank panel where a perfectly
 *  good transcript had just been fetched (review on this change). */
async function reconcileHistory(chatId) {
  const gen = _openGeneration;
  const mark = _submitCounter;
  let history;
  try {
    history = await api(`/api/chat/sessions/${chatId}/messages`);
  } catch (err) {
    if (gen !== _openGeneration) return { ok: true, error: null, count: 0, superseded: true };
    handleExpiredSession(err);
    return { ok: false, error: err.message, count: 0, unchanged: true };
  }
  if (gen !== _openGeneration) return { ok: true, error: null, count: 0, superseded: true };
  if (
    _renderedHistory.chatId === chatId &&
    _renderedHistory.fingerprint !== null &&
    _renderedHistory.fingerprint === _historyFingerprint(history)
  ) {
    return { ok: true, error: null, count: history.length, unchanged: true };
  }
  if (
    !reconcileStillValid({
      genAtStart: gen,
      genNow: _openGeneration,
      markAtStart: mark,
      markNow: _submitCounter,
      turnInFlight: _turnInFlight,
      submitPending: _localSubmitPending,
    })
  ) {
    return gen === _openGeneration
      ? { ok: false, error: "a turn started while the history was loading", count: 0, unchanged: true }
      : { ok: true, error: null, count: 0, superseded: true };
  }
  return loadAndRenderHistory(chatId, { prefetched: history });
}

const HISTORY_RETRY_WAIT = "Earlier messages will load when this answer finishes.";
let _historyFailureNote = null;
let _historyRetryFor = null;

function _clearHistoryRetryWait() {
  if ($("chat-status")?.textContent === HISTORY_RETRY_WAIT) setStatus("");
}

function _renderHistoryLoadFailure(chatId, { again = false } = {}) {
  const text = again
    ? "Still couldn't load the earlier messages. Try again in a moment."
    : "Couldn't load the earlier messages in this conversation. Nothing is lost.";
  _historyRetryFor = chatId;
  if (_historyFailureNote) _historyFailureNote.remove();
  renderSystemNote(text, "warn", {
    action: { label: "Retry", onClick: () => _retryHistoryLoad(chatId, _openGeneration, false) },
  });
  const host = $("chat-messages");
  _historyFailureNote = host.lastElementChild;
  host.prepend(_historyFailureNote);
}

function _retryHistoryAfterTurn(frame) {
  if (frame.type !== "done" || !currentChatId || _historyRetryFor !== currentChatId) return;
  if (_historyLoadedFor === currentChatId) return;
  const chatId = currentChatId;
  const gen = _openGeneration;
  setTimeout(() => _retryHistoryLoad(chatId, gen, true), 1000);
}

async function _retryHistoryLoad(chatId, gen, quiet) {
  if (chatId !== currentChatId || gen !== _openGeneration || _historyLoadedFor === chatId) return;
  if (_turnInFlight || _localSubmitPending) {
    if (!quiet) setStatus(HISTORY_RETRY_WAIT, "info");
    setTimeout(() => _retryHistoryLoad(chatId, gen, quiet), 2000);
    return;
  }
  const mark = _submitCounter;
  let history;
  try {
    history = await api(`/api/chat/sessions/${chatId}/messages`);
  } catch (err) {
    if (chatId !== currentChatId || gen !== _openGeneration || _historyLoadedFor === chatId) return;
    if (handleExpiredSession(err)) return;
    _clearHistoryRetryWait();
    _renderHistoryLoadFailure(chatId, { again: true });
    if (!quiet) showToast("Still couldn't load the earlier messages.", "warn");
    return;
  }
  if (chatId !== currentChatId || gen !== _openGeneration || _historyLoadedFor === chatId) return;
  if (mark !== _submitCounter || _turnInFlight || _localSubmitPending) {
    setTimeout(() => _retryHistoryLoad(chatId, gen, quiet), 2000);
    return;
  }
  _clearHistoryRetryWait();
  _historyFailureNote = null;
  _historyRetryFor = null;
  const result = await loadAndRenderHistory(chatId, { prefetched: history });
  if (result.ok && !result.superseded) await _redrawUnsentSubmits(chatId);
}

/** Fetch persisted history for ``chatId`` and render it into
 * #chat-messages (or show the capability/intro panel if there is none
 * yet). Shared by openSession's initial hydrate and the ``full_refresh``
 * reconnect path (wave-2F task 3, see handleFrame) — the server sends
 * ``full_refresh`` when it can't confidently replay everything since our
 * last-seen seq (coordination-backend reset, or the replay stream's
 * MAXLEN evicted past our watermark), and reloading from REST is exactly
 * what openSession already does on first open, so this is just that
 * logic made callable a second time.
 *
 * ``prefetched`` is a `/messages` payload the caller already holds —
 * `reconcileHistory` passes the one its own fetch returned — and is drawn in
 * place of a new request. Everything else (the wipe, the resets, the empty vs
 * started branches) is identical either way.
 *
 * ``switching`` marks a reader-visible move onto a DIFFERENT conversation —
 * `openSession` passes its own `_switchingSession` — as opposed to a resync
 * of the one already on screen (`full_refresh`, `reconcileHistory`, a
 * same-session reconnect). Only `switching` paints the loading skeleton
 * (TEAG-158): those other callers already redraw an established transcript
 * from a payload in hand or a fast local fetch, and flashing a skeleton over
 * a conversation the reader is actively looking at would be a regression,
 * not a fix. */
const OLDER_HISTORY_RENDERED_EVENT = "agnes:history-rendered";
let _olderHistoryLoading = false;
let _olderHistoryNote = null;
let _olderHistoryFailedFor = null;

function _clearOlderHistoryNote() {
  if (_olderHistoryNote) _olderHistoryNote.remove();
  _olderHistoryNote = null;
  _olderHistoryFailedFor = null;
}

function _showOlderHistoryFailure(chatId) {
  _clearOlderHistoryNote();
  _olderHistoryFailedFor = chatId;
  renderSystemNote("Could not load earlier messages", "warn", {
    action: {
      label: "Retry",
      onClick: () => {
        _clearOlderHistoryNote();
        _loadOlderHistory(chatId);
      },
    },
  });
  const host = $("chat-messages");
  _olderHistoryNote = host.lastElementChild;
  host.prepend(_olderHistoryNote);
}

function _readsNewestFirst(chatId) {
  const meta = _sessionsCache.find(s => s.id === chatId);
  return meta ? meta.agent_thread === "main" || meta.agent_thread === "topic" : _agentConversationsOn();
}

function _afterHistoryRendered(chatId) {
  _startIdlePrefetch();
  _armOlderHistory(chatId);
  _syncTopicChrome(chatId);
  if (_historyPaging.has(chatId) || _readsNewestFirst(chatId)) _markMainConversationRead(chatId);
}

function _armOlderHistory(chatId) {
  const el = $("chat-messages");
  if (!el) return;
  _olderHistoryNote = null;
  _olderHistoryFailedFor = null;
  if (el._olderHistoryHandler) {
    el.removeEventListener("scroll", el._olderHistoryHandler);
    el._olderHistoryHandler = null;
  }
  const paging = _historyPaging.get(chatId);
  if (!paging || !paging.hasMore) return;
  const handler = () => {
    if (el.scrollTop < 160) _loadOlderHistory(chatId);
  };
  el._olderHistoryHandler = handler;
  el.addEventListener("scroll", handler, { passive: true });
  requestAnimationFrame(() => {
    if (el.scrollHeight <= el.clientHeight + 40) _loadOlderHistory(chatId);
  });
}

async function _loadOlderHistory(chatId) {
  const el = $("chat-messages");
  const paging = _historyPaging.get(chatId);
  if (_olderHistoryLoading || !el || !paging || !paging.hasMore || !paging.nextCursor) return;
  if (chatId !== currentChatId || _olderHistoryFailedFor === chatId) return;
  _olderHistoryLoading = true;
  const gen = _openGeneration;
  try {
    const body = await api(
      `/api/chat/sessions/${chatId}/messages?direction=backward&limit=50&cursor=${encodeURIComponent(paging.nextCursor)}`,
    );
    if (gen !== _openGeneration || chatId !== currentChatId) return;
    const older = Array.isArray(body.messages) ? body.messages : [];
    _historyPaging.set(chatId, { hasMore: !!body.next_cursor, nextCursor: body.next_cursor || null });
    _clearOlderHistoryNote();
    _flushProgressiveRender();
    _prependRenderedMessages(el, older);
    document.dispatchEvent(new CustomEvent(OLDER_HISTORY_RENDERED_EVENT, { detail: { chatId } }));
  } catch (err) {
    if (!handleExpiredSession(err) && chatId === currentChatId && gen === _openGeneration) {
      _showOlderHistoryFailure(chatId);
    }
  } finally {
    _olderHistoryLoading = false;
    const more = _historyPaging.get(chatId);
    if (more && more.hasMore && chatId === currentChatId && el.scrollHeight <= el.clientHeight + 40) {
      requestAnimationFrame(() => _loadOlderHistory(chatId));
    }
  }
}

const PROGRESSIVE_MIN_TAIL = 2;
const PROGRESSIVE_MAX_TAIL = 12;
const PROGRESSIVE_CHUNK = 1;
const PROGRESSIVE_FRAME_BUDGET_MS = 10;
let _progressive = null;

function _prependRenderedMessages(el, messages) {
  const firstBefore = el.firstElementChild;
  const lastBefore = el.lastElementChild;
  const heightBefore = el.scrollHeight;
  const topBefore = el.scrollTop;
  const keepArticle = lastAssistantArticle;
  const keepUserText = lastUserText;
  _endToolGroup();
  _autoScrollSuppressed = true;
  try {
    for (const m of messages) renderMessage(m);
  } finally {
    _autoScrollSuppressed = false;
  }
  _endToolGroup();
  const added = [];
  for (let n = lastBefore ? lastBefore.nextElementSibling : el.firstElementChild; n; n = n.nextElementSibling) {
    added.push(n);
  }
  for (const n of added) el.insertBefore(n, firstBefore);
  if (keepArticle) _markLatestAssistant(keepArticle);
  lastAssistantArticle = keepArticle || lastAssistantArticle;
  lastUserText = keepUserText;
  if (firstBefore) {
    el.scrollTop = topBefore + (el.scrollHeight - heightBefore);
    noteSelfScroll(el);
  }
}

function _progressiveLive(job) {
  return _progressive === job && job.chatId === currentChatId && job.gen === _openGeneration && !!$("chat-messages");
}

function _cancelProgressiveRender() {
  _progressive = null;
}

function _finishProgressive(job) {
  if (_progressive === job) _progressive = null;
  job.onDone();
}

function _drainProgressive(job, budgetMs) {
  if (!_progressiveLive(job)) {
    if (_progressive === job) _progressive = null;
    return;
  }
  const el = $("chat-messages");
  const started = performance.now();
  while (job.end > 0) {
    const from = Math.max(0, job.end - PROGRESSIVE_CHUNK);
    _prependRenderedMessages(el, job.history.slice(from, job.end));
    job.end = from;
    if (performance.now() - started >= budgetMs) break;
  }
  if (job.end > 0) _scheduleProgressive(job);
  else _finishProgressive(job);
}

function _scheduleProgressive(job) {
  let ran = false;
  const run = () => {
    if (ran) return;
    ran = true;
    _drainProgressive(job, PROGRESSIVE_FRAME_BUDGET_MS);
  };
  requestAnimationFrame(() => setTimeout(run, 0));
  setTimeout(run, 150);
}

function _flushProgressiveRender() {
  const job = _progressive;
  if (job) _drainProgressive(job, Infinity);
}

document.addEventListener(
  "keydown",
  (e) => {
    if ((e.metaKey || e.ctrlKey) && (e.key === "f" || e.key === "F")) _flushProgressiveRender();
  },
  true,
);
window.addEventListener("beforeprint", _flushProgressiveRender);

function _renderHistoryTail(el, history) {
  let rendered = 0;
  const minimum = Math.min(PROGRESSIVE_MIN_TAIL, history.length);
  while (rendered < history.length && rendered < PROGRESSIVE_MAX_TAIL) {
    _prependRenderedMessages(el, [history[history.length - 1 - rendered]]);
    rendered += 1;
    if (rendered >= minimum && el.clientHeight > 0 && el.scrollHeight >= el.clientHeight + 40) break;
  }
  return history.length - rendered;
}

async function _agentForGreeting(agentId) {
  const cached = _agentById(agentId);
  if (cached) return cached;
  if (agentId) {
    try {
      const fetched = await api(`/api/v1/agents/${encodeURIComponent(agentId)}`);
      if (fetched && fetched.id) return fetched;
    } catch (_) {}
  }
  await _agentsLoaded;
  return _agentById(agentId);
}

async function loadAndRenderHistory(chatId, { prefetched = null, switching = false } = {}) {
  // Whichever open (or `full_refresh`) we belong to. If another one starts
  // while our fetch is in flight, the transcript below is no longer ours to
  // draw — see `_openGeneration`.
  const gen = _openGeneration;
  const inlineEnvelope = prefetched === null ? _takeInlineHistory(chatId) : null;
  const provisional = prefetched === null && _provisional && _provisional.chatId === chatId ? _provisional : null;
  if (prefetched === null) _provisional = null;
  if (!provisional) _resetTranscriptDom();
  // The reader just clicked a different conversation and nothing has told
  // them yet — #chat-messages collapses to `display:none` the instant it's
  // empty (it's `:empty`), so whatever was on screen before (the "Ask
  // anything" hero, or a previous transcript) would otherwise just sit there
  // unchanged for however long the fetch below takes. On a slow connection
  // that reads as "nothing happened" and is exactly what TEAG-158 reports.
  // Harmless to call every time: for the `prefetched` path below there is no
  // `await` between this paint and the clear further down, so the browser
  // never gets a frame in which to show it.
  if (switching && !provisional) {
    hideCapabilities();
    _paintHistoryLoading();
  }
  // Nothing trustworthy is on screen from here until the fetch below lands —
  // `reconcileHistory` must not take a failed or half-done load for a render.
  _renderedHistory = { chatId: null, fingerprint: null };
  _historyLoadedFor = null;
  // The wipe above detached every card, so the per-turn maps are now holding
  // nodes that are no longer on screen. That was already harmless for the
  // result frames (renderToolCallEnd would update a detached node nobody can
  // see), but #2156 made `inFlightToolCalls` load-bearing for what the reader
  // sees: left stale, a mid-turn `full_refresh` would suppress the activity
  // indicator for the rest of that turn.
  inFlightToolCalls.clear();
  _currentTurnToolCards = [];
  // The wipe detached it; holding the reference would leave `_retireNoteAction`
  // operating on a node nobody can see.
  _liveNoteAction = null;
  // Reset recall state for the chat being loaded up front, not after a
  // successful fetch — a failed fetch must not leave ArrowUp/ArrowDown
  // browsing the PREVIOUS conversation's prompts under the new chatId.
  _promptHistory = [];
  _historyPos = 0;
  _historyDraft = "";
  _historyBrowsing = false;
  let history = [];
  let envelope = null;
  let reuse = false;
  let deferredCount = 0;
  _cancelProgressiveRender();
  try {
    if (prefetched !== null) {
      history = prefetched;
    } else if (inlineEnvelope) {
      envelope = _snapshotsEligible(chatId) ? inlineEnvelope : null;
      history = _acceptHistoryEnvelope(chatId, inlineEnvelope);
    } else if (_snapshotsEligible(chatId)) {
      envelope = await _sharedGet(_newestPagePath(chatId));
      if (gen !== _openGeneration) return { ok: true, error: null, count: 0, superseded: true };
      history = _acceptHistoryEnvelope(chatId, envelope);
    } else {
      history = await api(`/api/chat/sessions/${chatId}/messages`);
    }
    if (gen !== _openGeneration) return { ok: true, error: null, count: 0, superseded: true };
    if (envelope !== null) {
      const stored = _snapshots.put(chatId, envelope);
      reuse = !!(provisional && provisional.reusable && stored && stored.canon === provisional.canon);
    }
    if (provisional && !reuse) _resetTranscriptDom();
    if (reuse) _markRevalidating($("chat-messages"), false);
    // This payload is what the rest of the function draws — the identity
    // `reconcileHistory` compares its own fetch against.
    _renderedHistory = { chatId, fingerprint: _historyFingerprint(history) };
    _historyLoadedFor = chatId;
  } catch (err) {
    if (gen !== _openGeneration) return { ok: true, error: null, count: 0, superseded: true };
    _snapshotFailed(chatId, err);
    if (provisional) {
      _resetTranscriptDom();
      if (switching) _paintHistoryLoading();
    }
    // Same split as every other entry path: a signed-out reader gets the
    // login, not a warning about history they cannot reach either way.
    const authHandled = handleExpiredSession(err);
    const transient = !(err && err.status) || err.status >= 500;
    const meta = _sessionsCache.find((s) => s.id === chatId);
    const knownEmpty = _unsentChats.has(chatId) && !(meta && meta.message_count > 0);
    const offerRetry = switching && !authHandled && transient && !knownEmpty;
    if (switching) {
      _clearHistoryLoading();
      if (offerRetry) {
        hideCapabilities();
        _markConversationStarted();
        _renderHistoryLoadFailure(chatId);
        const retryGen = _openGeneration;
        setTimeout(() => _retryHistoryLoad(chatId, retryGen, true), 3000);
      } else {
        showCapabilities();
      }
    }
    if (!authHandled && !offerRetry) {
      setStatus(`Could not load history: ${err.message}`, "warn");
    }
    // #1973: the outcome is the caller's to act on — a RESTORE that cannot
    // read its own history must show an error, not the empty-state hero.
    //
    // `authHandled` is what stops the caller overwriting the sentence just
    // written: a 401 is mid-redirect and its explanation is the only thing
    // the reader gets to read before the page goes, and a 403 is a grant
    // they lack, not the "deleted, archived, or someone else's" that
    // `_renderRestoreFailure` would claim (Devin Review on 8906f735).
    // The STATUS travels with the flag: the caller has to tell the two
    // handled cases apart. A 401 is mid-redirect and the page is about to be
    // replaced, so it must be left exactly as it is; a 403 stays, and a
    // caller that treats it the same way leaves the reader on a blank chat.
    return { ok: false, error: err.message, count: 0, authHandled, authStatus: err && err.status, retryOffered: offerRetry };
  }
  if (history.length === 0) {
    // Proof, not assumption: the fetch above came back and this conversation
    // genuinely has nothing in it, which is the only state
    // `_releaseEmptyCurrentSession` may archive.
    _sessionEmptyConfirmed = true;
    _adoptSessionMemoryChoice();
    // A conversation with an agent opens with that agent introducing itself —
    // the `greeting` its owner authored in the builder (agents.greeting, v110),
    // which until now was only ever shown in the builder's preview bubble.
    // Rendered client-side and never persisted: generating a hello through the
    // model would force a sandbox spawn and burn a turn before the user
    // has typed anything, and the whole point of an authored greeting is that
    // the words already exist. Re-rendered on every open of a still-empty
    // session, so a reload before the first message keeps it.
    //
    // The skeleton stays up through this await rather than being cleared
    // before it (Devin Review on #2814): `_agentsLoaded` is normally
    // already resolved, but when it isn't, clearing first exposed a blank
    // panel for however long it took — the exact gap this skeleton exists
    // to close, just moved a few lines later.
    const greetingAgent = await _agentForGreeting(_currentAgentId);
    // A newer open (or full_refresh) may have taken over while we waited —
    // its own render owns the screen now, and this one drawing over it
    // would be the same clobber `_openGeneration` guards everywhere else.
    if (gen !== _openGeneration) return { ok: true, error: null, count: 0, superseded: true };
    if (switching) _clearHistoryLoading();
    // Proven empty: an artifact discussion offers the Editor's suggested
    // questions (issue #2983) — by this proof, never by the title, since a
    // rename does not need a turn.
    _syncArtifactStarterChips(_sessionsCache.find(s => s.id === chatId) || null);
    const agent = greetingAgent;
    const topic = _isTopicMeta(_sessionsCache.find(s => s.id === chatId));
    if (agent && agent.greeting && !topic) {
      hideCapabilities();
      renderMessage({ role: "assistant", content: agent.greeting });
    } else {
      showCapabilities();
    }
  } else {
    if (switching && !reuse) _clearHistoryLoading();
    hideCapabilities();
    _markConversationStarted();
    _claimComposerDraft(chatId);
    if (!reuse) lastAssistantArticle = null;
    lastUserText = "";
    _cancelProgressiveRender();
    for (const m of history) {
      if (m.role === "user") {
        lastUserText = m.content || "";
        const recalled = ChatAttachments.splitUploadLines(lastUserText).rest;
        // Recall is "this conversation's own sent messages" — a co-drive
        // peer's prompt (sender_email set and not ours) must not surface
        // under MY ArrowUp, matching submitUserMessage's live-send path,
        // which only ever appends the local sender's own text and skips a
        // repeat of the immediately preceding entry (same reason here: a
        // reload/full_refresh must rebuild the identical recall stack a
        // live session would have ended up with, not re-materialize
        // duplicates the live path would have collapsed).
        if (
          recalled &&
          (!m.sender_email || m.sender_email === currentUserEmail) &&
          _promptHistory[_promptHistory.length - 1] !== recalled
        ) {
          _promptHistory.push(recalled);
        }
      }
    }
    deferredCount = reuse
      ? Math.max(0, history.length - provisional.tailCount)
      : _renderHistoryTail($("chat-messages"), history);
    // The artifacts strip, from the same payload the live turn would have
    // stamped it from (the last assistant row carries the server's list).
    _syncArtifactsStrip(_artifactsFromHistory(history));
    // A reload must end in the same state as the live turn: the follow-up
    // chips belong under the newest assistant answer — and only while it is
    // still the conversation's tail. A user message after it means the
    // conversation moved on (error-aborted turn, mid-turn full_refresh),
    // where the live path clears the chips. renderMessage stripped the
    // trailer from the DOM; re-extract it from the raw content here.
    const lastTurnMsg = [...history].reverse().find(m => m.role === "assistant" || m.role === "user");
    if (lastTurnMsg && lastTurnMsg.role === "assistant" && lastAssistantArticle) {
      const modelActions = extractNextActions(lastTurnMsg.content || "").actions;
      renderNextActions(lastAssistantArticle.querySelector(".msg-bubble"), modelActions);
    }
  }
  // Only _historyPos needs re-syncing here — the else branch above grew
  // _promptHistory via push(); draft/browsing were already reset up top
  // and nothing since has touched them.
  _historyPos = _promptHistory.length;
  // Re-draw any approval still waiting for an answer. The wipe above is a
  // transcript redraw, and a pending card is not transcript — without this
  // a full_refresh racing a replayed card erases it and the blocked command
  // has no way out but the timeout denial (review finding on #1145).
  for (const frame of pendingApprovalFrames.values()) {
    renderApprovalRequest(frame);
  }
  // Same rule for pending question cards (AskUserQuestion round-trip).
  for (const frame of pendingQuestionFrames.values()) {
    renderQuestionRequest(frame);
  }
  // #1973: a freshly rendered transcript opens at its NEWEST message. A
  // restored conversation used to open at the very top — for a long analysis
  // that is a full scroll away from where the reader left off. Unconditional
  // (not maybeScrollToBottom): this is a fresh render, so there is no reading
  // position to protect, and the container's scrollTop is 0 either way.
  if (history.length > 0) scrollToLatestMessage();
  // The transcript was just redrawn from what is persisted, which carries no
  // file chips: the session-files module puts them back on the answers. Here,
  // not in openSession, because a reconcile and a `full_refresh` redraw the
  // transcript through this same function.
  window.__agnesPaintedChat = chatId;
  if (window.parent !== window && document.documentElement.dataset.embedded === "pane") {
    _afterNextPaint(() => {
      if (gen !== _openGeneration || currentChatId !== chatId) return;
      window.parent.postMessage({ type: "agnes:history-painted", chatId }, window.location.origin);
    });
  }
  const afterTranscript = () => {
    $("chat-messages")?.removeAttribute("aria-busy");
    document.dispatchEvent(new CustomEvent("agnes:history-rendered", { detail: { chatId } }));
    if (typeof _afterHistoryRendered === "function") _afterHistoryRendered(chatId);
  };
  if (deferredCount > 0) {
    const job = { chatId, gen, history, end: deferredCount, onDone: afterTranscript };
    _progressive = job;
    $("chat-messages").setAttribute("aria-busy", "true");
    _scheduleProgressive(job);
  } else {
    afterTranscript();
  }
  // TEAG-126: what the reload's OWN persisted tail says the last user turn
  // was — `null` when there is none. Informational: the bounded page cannot
  // decide whether a submit landed (past 500 rows its tail is not the
  // conversation's), so `_reconcilePendingSubmitsAfterReload` asks the
  // server instead of reading this.
  const lastPersistedUserMessage = [...history].reverse().find((m) => m.role === "user");
  return {
    ok: true,
    error: null,
    count: history.length,
    lastUserContent: lastPersistedUserMessage ? lastPersistedUserMessage.content || "" : null,
  };
}

/** Put the newest message in view. Used after a full transcript render
 *  (first open, deep-link restore, `full_refresh`) where `maybeScrollToBottom`
 *  cannot help: it protects a reading position, and a fresh render has none. */
function scrollToLatestMessage() {
  const el = $("chat-messages");
  if (!el) return;
  if (_runCards.showPending()) return;
  // A fresh transcript is a fresh reading position, so it also re-arms
  // following: whatever the previous thread's last turn left `_stickToBottom`
  // as, this one opens at its newest message and keeps up from there.
  resumeFollowingStream();
  el.scrollTop = el.scrollHeight;
  noteSelfScroll(el);
  // Once more after layout settles — images, mermaid diagrams and code
  // highlighting all change the height after the first paint.
  requestAnimationFrame(() => { el.scrollTop = el.scrollHeight; noteSelfScroll(el); });
}

/** A deep-link restore that could not be completed (#1973).
 *
 *  The failure modes are all "this id is not openable by you": deleted,
 *  archived, someone else's (the session-scoped endpoints answer 404 for all
 *  three), or the backend is down. Whichever it is, the reader asked for a
 *  specific conversation and must be told they are not in it — the pre-#1973
 *  path set a status line nobody looks at, left the "Ask anything" hero up and
 *  the `?session=` param already stripped, so it read as "the app quietly
 *  started a new chat".
 *
 *  Leaves the page in a usable pre-conversation state: no session pointer, no
 *  socket, the dashboard back, the dead id out of the URL so a reload does not
 *  re-run the same failure. */
/** Put the page back to a usable, sessionless state after a restore that
 *  cannot proceed.
 *
 *  Factored out because there are now TWO such endings — the conversation
 *  could not be READ (`_renderRestoreFailure`) and the reader is not allowed
 *  to read it (`_renderAccessDeniedRestore`) — and they differ only in what
 *  they SAY. Everything below is what makes the page usable again, and the
 *  two must not drift apart: leaving any of it out is what left a denied
 *  restore on a blank chat with the inaccessible id still current, the
 *  `?session=` URL still pointing at it, its row still lit in the sidebar and
 *  the capability panel still hidden (Devin Review on 9526b6e4). */
function _clearInaccessibleRestore() {
  if (ws) { ws.close(); ws = null; }
  _switchComposerDraft(null);
  currentChatId = null;
  _publishAgentConversation(null);
  _syncSubjectLine(null);
  _syncArtifactsStrip(null);
  ChatAttachments.setChatId(currentChatId);
  window.agnesSessionStatus?.setCurrent(null);
  _syncSessionUrl(null);
  markActiveSidebar(null);
  _markConversationNotStarted();
  setTurnInFlight(false);
  const host = $("chat-messages");
  if (host) host.innerHTML = "";
  _clearTranscriptItems();
  _endAgentLoad();
  showCapabilities();
}

/** A deep-linked restore the reader is not permitted to open (403).
 *
 *  Terminal HERE, unlike a 401: no redirect is coming — signing in again
 *  cannot conjure a grant — so this is the reader's final state and it has to
 *  be a page they can use. Says what `_renderRestoreFailure` must not say
 *  ("deleted, or belongs to someone else" is wrong and alarming when the
 *  truth is a missing grant), and re-states the sentence
 *  `handleExpiredSession` already set so this state reads the same however it
 *  was reached. */
function _renderAccessDeniedRestore() {
  _clearInaccessibleRestore();
  renderSystemNote(
    "You do not have access to that conversation. Nothing was lost from it — " +
      "ask an administrator to grant you chat access, then open it again. " +
      "This is a new chat in the meantime.",
    "error",
  );
  setStatus("You do not have access to chat — ask an administrator to grant it.", "error");
  showToast("You do not have access to that conversation.", "error", { durationMs: 6000 });
}

const _EMBEDDED_AGENT_AT_LOAD = document.documentElement.dataset.embedded === "pane"
  ? new URLSearchParams(window.location.search).get("agent")
  : null;

function _embeddedAgentRef() {
  if (document.documentElement.dataset.embedded !== "pane") return null;
  return (_agentConvDetail && _agentConvDetail.agentId) || _EMBEDDED_AGENT_AT_LOAD;
}

function _renderRestoreFailure(detail) {
  const agentRef = _embeddedAgentRef();
  _clearInaccessibleRestore();
  if (agentRef) {
    showToast("That conversation isn't available to you, so this is your conversation with the agent instead.", "error", { durationMs: 6000 });
    _openAgentConversationOrFail(agentRef);
    return;
  }
  renderSystemNote(
    "That conversation could not be opened — it may have been deleted, or it " +
      "belongs to someone else. Nothing was lost from it; this is a new chat." +
      (detail ? ` (${detail})` : ""),
    "error",
  );
  setStatus("Conversation could not be opened.", "error");
  // Status banner AND toast: the report on #1973 was explicit that the silent
  // fallback showed "no error, no toast", and the banner alone sits above a
  // hero the reader is already looking past.
  showToast("That conversation could not be opened.", "error", { durationMs: 6000 });
}

/** The transcript loaded but the socket could not be armed (#1973 review).
 *
 *  Deliberately non-destructive, and the difference from
 *  `_renderRestoreFailure` is the whole point: there, the conversation could
 *  not be READ, so there is nothing to keep and the id is probably dead. Here
 *  it was read — the reader is looking at it — and only the WS ticket failed,
 *  which is usually a blip. So the transcript, `currentChatId` and the
 *  `?session=` URL all stay exactly as they are, and the message says how to
 *  retry: both routes back (send a message, or reload this same URL) re-mint a
 *  ticket for this same session. */
function _renderResumeFailure(detail) {
  setTurnInFlight(false);
  renderSystemNote(
    "Could not reconnect to this conversation just now. Nothing is lost — " +
      "send a message or reload the page to try again." + (detail ? ` (${detail})` : ""),
    "warn",
  );
  setStatus(`Could not resume chat: ${detail}`, "error");
}

let _turnWatchOwnsSpinner = false;
let _turnWatchCopyShown = false;

function _applyWatchedTurnState(state, chatId) {
  if (chatId !== currentChatId) return;
  if (state === "running") {
    if (_turnWatchCopyShown) { setStatus(""); _turnWatchCopyShown = false; }
    if (!_turnInFlight) {
      _turnWatchOwnsSpinner = true;
      _reattachGuessedTurn = true;
      setTurnInFlight(true, { immediate: true });
    }
    return;
  }
  if (_turnWatchOwnsSpinner) {
    _turnWatchOwnsSpinner = false;
    setTurnInFlight(false);
  }
  const copy = TURN_COPY[state];
  if (copy) {
    setStatus(copy, "info");
    _turnWatchCopyShown = true;
  } else if (_turnWatchCopyShown) {
    setStatus("");
    _turnWatchCopyShown = false;
  }
}

const _durableChats = new Set();
const _stopLines = new Map();

function _stopLine(chatId) {
  let line = _stopLines.get(chatId);
  if (!line) {
    line = createStopLine();
    _stopLines.set(chatId, line);
  }
  return line;
}

function _noteStopTurns(chatId, turns) {
  const copy = _stopLine(chatId).merge(turns);
  if (copy && chatId === currentChatId) setStatus(copy, "info");
}
const _durableResolved = new Set();

function _noteDurable(chatId, status) {
  if (!status || !status.state) return;
  _durableResolved.add(chatId);
  if (status.durable === true) _durableChats.add(chatId);
  else _durableChats.delete(chatId);
}

async function _resolveDurable(chatId) {
  if (_durableResolved.has(chatId)) return _durableChats.has(chatId);
  try {
    _noteDurable(chatId, await api(`/api/chat/sessions/${chatId}/status`));
  } catch (_) {
    return null;
  }
  return _durableChats.has(chatId);
}

const _turnWatcher = createTurnStatusWatcher({
  fetchStatus: async (chatId, tracked = []) => {
    const query = tracked.length ? `?turn_ids=${encodeURIComponent(tracked.slice(0, 20).join(","))}` : "";
    const status = await api(`/api/chat/sessions/${chatId}/status${query}`);
    _noteDurable(chatId, status);
    return status;
  },
  now: () => Date.now(),
  setTimer: (fn, ms) => setTimeout(fn, ms),
  clearTimer: (id) => clearTimeout(id),
  isHidden: () => document.hidden,
  socketLive: () => !!ws && ws.readyState === WebSocket.OPEN && _serverReadySettled,
  currentChatId: () => currentChatId,
  openGeneration: () => _openGeneration,
  submitPending: () => _localSubmitPending,
  renderedAssistantId: (chatId) => (_renderedHistory.chatId === chatId ? assistantIdFromFingerprint(_renderedHistory.fingerprint) : undefined),
  reconcile: (chatId) => reconcileHistory(chatId),
  onState: _applyWatchedTurnState,
  onTurnOutcome: (turn, chatId) => {
    if (turn.stop) return;
    const copy = TURN_OUTCOME_COPY[turn.state];
    if (copy && chatId === currentChatId) setStatus(copy, "info");
  },
  onStopTurns: (turns, chatId) => _noteStopTurns(chatId, turns),
  onRefused: (err) => { handleExpiredSession(err); },
});

let _quiesceChatId = null;
let _quiesceStartedAt = 0;
let _quiesceAttempt = 0;
let _quiesceLastAt = 0;
const QUIESCE_IDLE_RESET_MS = 30000;

function _resetQuiesceRetry() {
  _quiesceChatId = null;
  _quiesceStartedAt = 0;
  _quiesceAttempt = 0;
}

function _giveUpOnQuiesce(chatId) {
  _resetQuiesceRetry();
  _stopTurnWatcher();
  setTurnInFlight(false);
  onboardingNoteTurnEnded();
  _restoreUndeliveredSubmits(chatId);
  setStatus(WS_RECONNECT_FAILED_COPY, "error");
}

function _scheduleQuiesceRetry(chatId, reason) {
  const now = Date.now();
  if (_quiesceChatId !== chatId || now - _quiesceLastAt > QUIESCE_IDLE_RESET_MS) {
    _quiesceChatId = chatId;
    _quiesceStartedAt = now;
    _quiesceAttempt = 0;
  }
  const delay = quiesceRetryDelay(_quiesceStartedAt, now, _quiesceAttempt);
  if (delay === null) {
    _giveUpOnQuiesce(chatId);
    return;
  }
  _quiesceAttempt++;
  _quiesceLastAt = now;
  setStatus(QUIESCE_COPY[reason], "info");
  const gen = _wsReconnectGen;
  if (_wsReconnectTimer !== null) clearTimeout(_wsReconnectTimer);
  _wsReconnectTimer = setTimeout(async () => {
    _wsReconnectTimer = null;
    if (gen !== _wsReconnectGen || currentChatId !== chatId) return;
    if (ws && ws.readyState === 1) return;
    try {
      const t = await api(`/api/chat/sessions/${chatId}/ticket`, { method: "POST", headers: { "X-Turn-Ids": _turnWatcher.trackedIds(chatId).join(",") } });
      if (gen !== _wsReconnectGen || currentChatId !== chatId) return;
      await openSession(chatId, t.ws_url, {
        reconnecting: true,
        turnInFlight: !!(t && t.turn_in_flight),
        turnStatus: t && t.turn_status ? t.turn_status : null,
      });
    } catch (err) {
      if (gen !== _wsReconnectGen) return;
      if (err && WS_MINT_FATAL_STATUS.has(err.status)) {
        _giveUpOnQuiesce(chatId);
        return;
      }
      _scheduleQuiesceRetry(chatId, reason);
    }
  }, delay);
}

let _submitCounter = 0;

function applyTurnStateFrame(frame, attempt = 0) {
  if (frame.stop && currentChatId) {
    _noteStopTurns(currentChatId, [{ turn_id: frame.turn_id, stop: frame.stop, state: frame.outcome }]);
  } else {
    const copy = TURN_OUTCOME_COPY[frame.outcome];
    if (copy && currentChatId) setStatus(copy, "info");
  }
  if (frame.stop === "confirmed" && currentChatId) _turnWatcher.untrack(currentChatId, frame.turn_id);
  if (!currentChatId) return;
  const action = turnStateReconcileAction({
    outcome: frame.outcome,
    late: frame.late === true,
    turnInFlight: _turnInFlight,
    submitPending: _localSubmitPending,
  });
  if (action === "defer") {
    const chatId = currentChatId;
    setTimeout(() => {
      if (chatId === currentChatId) applyTurnStateFrame(frame, attempt + 1);
    }, 2000);
  }
  if (action === "now") Promise.resolve(reconcileHistory(currentChatId)).catch(() => {});
}

function _stopTurnWatcher() {
  _turnWatcher.stop();
  _turnWatchOwnsSpinner = false;
  if (_turnWatchCopyShown) {
    _turnWatchCopyShown = false;
    setStatus("");
  }
}

document.addEventListener("visibilitychange", () => _turnWatcher.visibilityChanged());

function _awaitingSubmitAnswer(chatId) {
  return _pendingSubmitsFor(chatId).some(([, p]) => !p.unsent);
}

let _paintGate = { chatId: null, promise: Promise.resolve() };

function _beginPaintGate(chatId) {
  let release = () => {};
  const promise = new Promise((resolve) => { release = resolve; });
  _paintGate = { chatId, promise };
  setTimeout(release, 8000);
  return release;
}

function _whenPainted(chatId) {
  return chatId === undefined || _paintGate.chatId === chatId ? _paintGate.promise : Promise.resolve();
}

/** Open (or resume) a chat session.
 *
 * For an existing ``chatId`` we POST ``/sessions/{id}/ticket`` to mint a
 * fresh WS ticket against the SAME session — preserves ``chat_id``,
 * history context, message threading. (``POST /sessions`` creates a NEW
 * session each time, which used to be the path here and caused "click
 * on old chat shows old history but routes new messages to a brand-new
 * session" confusion.)
 *
 * ``opts.restoring`` marks a RESTORE — a `?session=` deep link, which is what
 * a refresh of an open conversation is (#1973). Two things change: the
 * `?session=` param is left alone (the pre-#1973 code cleared it on entry and
 * only put it back once the history fetch confirmed turns, so a slow fetch
 * looked exactly like being dropped into a new chat), and a restore that
 * FAILS says so in the transcript instead of silently leaving the caller on
 * the pre-conversation hero with a dead id in hand.
 */
async function openSession(chatId, wsUrlOverride, { restoring = false, reconnecting = false, turnInFlight: turnInFlightHint = null, turnStatus: turnStatusHint = null } = {}) {
  if (currentChatId === chatId && _sessionReadOnlyNotice(chatId)) {
    _markSessionReadOnly(chatId, _sessionReadOnlyNotice(chatId));
    return;
  }
  _stopLines.delete(chatId);
  _threadWiped = false;
  _runCards.historyPending();
  if (!reconnecting) _agentAccessRevoked.delete(chatId);
  // Claim this open. Every await below is followed by a check that we are
  // still the newest one; a superseded call returns without touching the
  // transcript, `currentChatId` or `ws`.
  if (typeof _renderToolsNote === "function" && chatId !== currentChatId) {
    const toolsSnapshot = _toolsNoteByChat.get(chatId) || null;
    _renderToolsNote(toolsSnapshot, chatId, toolsSnapshot && toolsSnapshot.agent_id ? toolsSnapshot.agent_id : null);
  }
  _userNotesOnConversationChange(chatId, currentChatId);
  const openGen = ++_openGeneration;
  _stopTurnWatcher();
  _journeyClaimOpen(openGen);
  const prevSock = ws;
  if (ws) { ws.close(); ws = null; }
  // History and replay are one source or the other, never both — and this
  // function ALWAYS reloads history (`loadAndRenderHistory` below, which wipes
  // and re-renders every persisted message). A REST row carries no seq, so the
  // watermark left over from the previous socket still points at whatever we
  // last saw live; sending it as `last_seq` asks the server to replay every
  // frame of a turn that COMPLETED while we were away, and those tokens stream
  // into a brand-new bubble on top of the copy the reload just drew. Dropping
  // it here rather than at each call site is what makes that impossible: the
  // reconnect path used to do this for itself, and the paths that did not —
  // `ensureWsReady` after a drop, and switching to another chat and back —
  // are where the duplicated answer came from. Nothing is lost: an in-flight
  // turn is re-sent from `attach`'s own turn buffer regardless of `last_seq`,
  // and unanswered approval cards are replayed explicitly.
  lastSeenSeqByChat.delete(chatId);
  // The streaming pointers belong to the conversation being left: without
  // this, a pending 150 ms tick paints into a node the wipe below detaches,
  // and a token arriving on the new socket (no submit in between) appends
  // the OLD conversation's accumulated text into an invisible bubble.
  _resetStreamingState();
  // Unanswered cards belong to the conversation that raised them: this map
  // is re-drawn after every transcript reload, so carrying it across a
  // switch painted one conversation's card into another, where its buttons
  // did nothing (review finding on #1145). The server replays the pending
  // cards for whichever session we attach to, so dropping them here loses
  // nothing.
  pendingApprovalFrames.clear();
  answeredApprovalIds.clear();
  pendingQuestionFrames.clear();
  answeredQuestionIds.clear();
  _islandQuestionIds.clear();
  _islandApprovalIds.clear();
  _clearTranscriptItems();
  // Are we ATTACHING to a different conversation, or re-opening this one? Not
  // the same thing: submitUserMessage -> ensureWsReady re-enters openSession
  // for the CURRENT session whenever the socket is closed, so treating every
  // open as a fresh conversation re-showed the empty-state hero one tick
  // after the first message replaced it.
  const _switchingSession = currentChatId !== chatId;
  const releasePaintGate = _switchingSession ? _beginPaintGate(chatId) : () => {};
  // Which conversation a page opened from the citation panel's foot comes
  // Back to. Set here rather than read at click time so it follows the
  // session, including on the reconnects below that are NOT a switch.
  setCitationReturn(chatId);
  // An open citation panel belongs to the conversation being left. It is
  // pinned beside ONE answer, and the reload below wipes that answer — so a
  // definition from the previous conversation would sit next to a new one,
  // with the chip it came from gone.
  //
  // Gated on `_switchingSession` for exactly the reason the flag exists:
  // `ensureWsReady` re-enters this function for the CURRENT conversation
  // every time the socket drops, and closing on those took the panel away
  // mid-read on a reconnect the reader never saw.
  if (_switchingSession) closeCitationPanel(false);
  // A composer held for the conversation being left must not stay locked in
  // the next one; the held submit notices the switch and sends nothing.
  if (_switchingSession) _releaseComposer($("chat-input"), null);
  // The retry budget belongs to a conversation, the way kai-chat's lives in
  // one chat instance's hook state: a different conversation starts fresh,
  // and a reconnect of THIS one (currentChatId already equals chatId) keeps
  // spending the budget it is on.
  if (_switchingSession) _resetWsReconnect();
  if (_switchingSession) _switchComposerDraft(chatId);
  currentChatId = chatId;
  ChatAttachments.setChatId(currentChatId);
  _setAgentRefusal(false);
  if (_switchingSession) _clearPendingAgent();   // a reconnect keeps the pick — see `_clearPendingAgent`
  // The earliest point this page knows WHICH conversation a message would go
  // to — and for a brand-new chat the only one, since the composer was focused
  // before the session existed.
  if (_switchingSession) {
    _whenPainted(chatId).then(() => {
      if (currentChatId === chatId) prewarmSession(chatId);
    });
  } else {
    prewarmSession(chatId);
  }
  markActiveSidebar(chatId);
  // The session-files drawer keeps per-conversation state — the count badge,
  // the rendered rows (whose download links carry a chat id), and the
  // baseline of deliverables the auto-open compares against. Nothing else
  // told it the conversation changed, so it kept announcing the previous
  // chat's numbers until a turn landed here, and it had to guess its own
  // baseline lazily on the first turn-end — too late to notice that turn's
  // own deliverable. This is the only place a non-null currentChatId is
  // assigned, so it is the one honest signal. Fired for a re-open too: a
  // reconnect is not a new conversation, but the listing may have moved on.
  document.dispatchEvent(
    new CustomEvent("agnes:session-open", { detail: { chatId, switching: _switchingSession } })
  );
  // Opening a conversation IS having seen it: name it as the one on screen (so
  // the status module stops notifying about the very thing you are reading)
  // and clear whatever finished/failed marker its row was carrying. Sits with
  // the announcement above rather than up at the assignment, because it says
  // the same thing to a different listener — "the conversation changed, and
  // this is the one".
  if (window.agnesSessionStatus) {
    window.agnesSessionStatus.setCurrent(chatId);
    window.agnesSessionStatus.markSeen(chatId);
  }
  // Sidebar cache holds the title — look it up so the header reads
  // correctly the moment the session opens, before history hydrates.
  const meta = _sessionsCache.find(s => s.id === chatId);
  // A titled session is necessarily one with turns (titles are derived from
  // the conversation), so it can raise its header right away, before history
  // hydrates. An UNTITLED one cannot be judged yet — it is equally a thread
  // whose title never landed and a session created a moment ago by a starter
  // chip — so the chrome waits for `loadAndRenderHistory` to say which.
  setThreadTitle(meta && meta.title ? meta.title : null);
  // What it is about ("Discussing: <title> (vN)"), from the same cached row.
  _syncSubjectLine(meta && meta.subject);
  // The artifacts strip belongs to the history about to load; an opened
  // conversation starts with none rather than the previous one's.
  _syncArtifactsStrip(null);
  // Who this conversation runs as. Read from the sidebar row (agent_id is
  // projected by GET /api/chat/sessions) rather than a per-open round-trip;
  // newChat() puts the created row into that cache before calling us, so a
  // just-created session is present too. Set BEFORE loadAndRenderHistory so the empty-
  // transcript branch can render the agent's greeting.
  _currentAgentId = (meta && meta.agent_id) || null;
  void _syncAgentConversation(chatId);
  // Only a genuinely different conversation starts out "no turns yet";
  // loadAndRenderHistory raises the flag again if this one has messages.
  if (_switchingSession) _sessionHasTurns = false;
  // The Editor's suggested questions (issue #2983), for a conversation with
  // no turns yet. A re-open of the same conversation already knows whether
  // it has any (the flag above is untouched) and draws or clears them now; a
  // switch cannot know until the history fetch below answers, so it clears
  // them and leaves the answer to `loadAndRenderHistory` — its empty branch
  // draws them, `_markConversationStarted` clears them.
  _syncArtifactStarterChips(_switchingSession ? null : meta);
  // ...and nothing is known about the new conversation's emptiness until its
  // history request answers. Cleared on EVERY open, switch or not: a
  // `full_refresh` re-opens the same conversation and its fetch can fail too.
  _sessionEmptyConfirmed = false;
  // #1914: mirror `_sessionHasTurns` into the URL right away rather than
  // waiting on loadAndRenderHistory below — a history/sidebar/palette/
  // deep-link open of an ALREADY-started conversation (the common case,
  // `_sessionHasTurns` untouched because this wasn't a switch, or already
  // known true) gets its `?session=` immediately; a switch into an unknown
  // or genuinely empty one starts cleared and `_markConversationStarted`
  // (called from within loadAndRenderHistory) puts it back the moment the
  // fetch below confirms this session actually has messages.
  // #1973: a restore keeps the param it was opened FROM. Clearing it here and
  // restoring it a fetch later is what made a deep link look like a new chat
  // (the address bar lost the id before anything had failed).
  if (!restoring) _syncSessionUrl(_sessionHasTurns ? chatId : null);
  _syncAgentIdentity();
  if (!restoring) setStatus("");

  // Hydrate history. Show the capability/intro panel only when this
  // session has no messages yet — otherwise the chat-main area is a
  // blank rectangle and the user has no visual guidance about what
  // they can ask.
  let hydrated;
  try {
    hydrated = await loadAndRenderHistory(chatId, { switching: _switchingSession });
  } finally {
    releasePaintGate();
  }
  if (openGen !== _openGeneration) return;   // superseded while fetching
  // The history is on the page (or, for a fresh row, the empty landing): the
  // end of `chat_open` / `chat_new` once it paints. A failed load is no
  // conversation opened, so it cancels them instead.
  if (hydrated.ok) {
    _journeyEndAfterPaint("chat_open", openGen);
    _journeyEndAfterPaint("chat_new", openGen);
  } else {
    _journeyCancel("chat_open", openGen);
    _journeyCancel("chat_new", openGen);
  }
  // A restore whose history fetch failed has nothing to show and no honest
  // fallback: the id may be gone, archived, or someone else's. Say that,
  // rather than dropping the reader on the "Ask anything" hero with the
  // conversation they asked for silently missing (#1973).
  if (restoring && !hydrated.ok && !hydrated.retryOffered) {
    if (!hydrated.authHandled) {
      _renderRestoreFailure(hydrated.error);
    } else if (hydrated.authStatus !== 401) {
      // Handled, but nothing is coming to replace the page: a 403 is the
      // reader's final state here, so it needs the cleanup too or the
      // inaccessible session stays current over an empty transcript.
      _renderAccessDeniedRestore();
    }
    return;
  }
  // A recovery nobody asked for must not cost the reader their transcript.
  // The wipe already happened inside loadAndRenderHistory, so attaching a
  // socket now would leave a healthy-looking session over an empty panel;
  // failing the attempt hands it back to the retry, which re-fetches.
  if (reconnecting && !hydrated.ok) {
    throw new Error(hydrated.error || "history reload failed");
  }
  // Gap A (TEAG-126): the reload above just wiped #chat-messages and redrew
  // it from what is actually persisted; whether a submit already on the wire
  // landed is settled against the server's own tail (see
  // `_reconcilePendingSubmitsAfterReload`), not this page. Runs on every
  // open, not only a reconnecting one, so an entry left behind when the
  // reader switched chats is settled when they come back. The failure, if
  // any, goes in the transcript, not the status bar — the new socket's own
  // `ready` clears that bar.
  _rehydratePendingSubmits(chatId);
  void _reconcilePendingSubmitsAfterReload(chatId);
  // The restore got its transcript — nothing about the load is worth a line
  // any more, so make sure none is left over from before it.
  if (restoring) setStatus("");

  if (_sessionReadOnlyNotice(chatId)) {
    _markSessionReadOnly(chatId, _sessionReadOnlyNotice(chatId));
    renderSystemNote(_sessionReadOnlyNotice(chatId), "warn");
    return;
  }

  // Mint a fresh WS ticket for THIS chat_id (unless caller already has one).
  let wsUrl = wsUrlOverride;
  // A caller that brought its own ws_url skipped the mint, so it has to bring
  // the ticket's `turn_in_flight` too — there is nothing else to read it from
  // before the socket exists.
  let turnInFlight = turnInFlightHint === true;
  let turnStatus = turnStatusHint || (turnInFlightHint === true ? { state: "running" } : null);
  if (!wsUrl) {
    try {
      const t = await api(`/api/chat/sessions/${chatId}/ticket`, { method: "POST", headers: { "X-Turn-Ids": _turnWatcher.trackedIds(chatId).join(",") } });
      if (openGen !== _openGeneration) return; // superseded while minting
      wsUrl = t.ws_url;
      // #1973: the server knows whether an answer is being written right now.
      // Absent on an older server — falsy, i.e. today's behavior.
      turnInFlight = !!(t && t.turn_in_flight);
      turnStatus = t && t.turn_status && t.turn_status.state
        ? t.turn_status
        : { state: turnInFlight ? "running" : "idle" };
    } catch (err) {
      if (openGen !== _openGeneration) return;
      // NOT `_renderRestoreFailure`, even while restoring: the transcript
      // above loaded fine, so the session is real and readable and only the
      // socket could not be armed — usually transient. Erasing a transcript
      // we just proved good, and telling the reader the conversation may
      // belong to someone else, would be wrong on both counts (#1973
      // review). Keep the transcript, the id and the URL, and say it is
      // retryable: sending a message re-mints a ticket via ensureWsReady,
      // and so does a reload of this same URL.
      // An expired login cannot be retried by sending another message, which
      // is what the resume copy tells the reader to do — so it is handled
      // first and the retryable-failure panel is skipped.
      if (handleExpiredSession(err)) return;
      _renderResumeFailure(err.message);
      return;
    }
  }
  if (_sessionReadOnlyNotice(chatId)) {
    _markSessionReadOnly(chatId, _sessionReadOnlyNotice(chatId));
    renderSystemNote(_sessionReadOnlyNotice(chatId), "warn");
    return;
  }
  // Set the working state BEFORE the socket: attaching can take seconds (a
  // paused sandbox has to resume), and for that whole window a reload
  // mid-answer used to show no spinner and no Stop button — the silence that
  // invited the second reload behind the duplicated questions in #1973. The
  // signal is about the ANSWER, not the socket: the reattach itself gets no
  // status line. The replayed turn frames land in this same bubble.
  // Unconditional, both ways: attaching to a conversation whose turn has
  // already finished has to take DOWN a Stop button left over from the
  // conversation being switched away from, which the old `if (turnInFlight)`
  // guard could not do (#2156).
  _reattachGuessedTurn = !!turnInFlight;
  setTurnInFlight(!!turnInFlight, { immediate: true });
  _turnWatchOwnsSpinner = !!turnInFlight;
  // Arms the reconciliation check in handleFrame's `ready`/`runner_ready`
  // case — see `_historyRecheckPending`'s own comment.
  _historyRecheckPending = true;

  // Reconnect replay (wave-2F task 3): tell the server the highest seq we
  // already saw for this chat so it can resend anything we missed (or
  // signal full_refresh) before resuming live delivery. Omitted/0 for a
  // chat we've never received a frame for yet — see
  // app.chat.replay.replay_since for why that's the correct no-op case,
  // not a gap.
  const lastSeq = lastSeenSeqByChat.get(chatId);
  if (typeof lastSeq === "number" && lastSeq > 0) {
    wsUrl += (wsUrl.includes("?") ? "&" : "?") + `last_seq=${lastSeq}`;
  }

  const proto = location.protocol === "https:" ? "wss" : "ws";
  resetServerReady(chatId);
  // No "Resuming session…" line, and no pill of any kind for the connect: a
  // fresh spawn, a paused sandbox resuming (~1–2 s) and a reconnect after a
  // drop are all the same thing to the reader — the answer is coming. The
  // status bar is for what they can act on. Cleared rather than left as-is so
  // a line from the state being left cannot linger.
  // Not while reattaching to a live answer: the spinner and Stop button
  // painted above are that turn's signal and must not be disturbed (#1973).
  if (!turnInFlight) setStatus("");
  if (openGen !== _openGeneration) return;   // last check before claiming `ws`
  ws = new WebSocket(`${proto}://${location.host}${wsUrl}`);
  // THIS socket, captured for the handlers below: `ws` is a module global that
  // the next open — or any deliberate close — reassigns out from under them.
  const sock = ws;
  _journeySocketChat.set(sock, chatId);
  // A reopen of the same conversation (a reconnect after a drop) is where a
  // submitted turn's answer now arrives: its first-token wait moves over.
  if (prevSock && _journeySocketChat.get(prevSock) === chatId) {
    _journeyRetag("chat_first_token", prevSock, sock);
  }
  const dropSocket = () => {
    const reportClose = sock.onclose;
    sock.onmessage = null;
    sock.onclose = null;
    try { sock.close(); } catch (_) {}
    if (reportClose) reportClose({ code: 1006, reason: "" });
  };
  const heartbeat = _armWsHeartbeat(sock, dropSocket);
  let idlePongs = 0;
  sock.onmessage = (ev) => {
    if (ws !== sock) return;
    const frame = JSON.parse(ev.data);
    heartbeat.heard(frame);
    if (frame && frame.type === "pong") {
      idlePongs = frame.turn_in_flight === false && _turnInFlight && !_awaitingSubmitAnswer(chatId) ? idlePongs + 1 : 0;
      if (idlePongs >= WS_HEARTBEAT_IDLE_PONGS) dropSocket();
      return;
    }
    idlePongs = 0;
    handleFrame(frame);
  };
  sock.onclose = (ev) => {
    // Only the socket that is STILL the current one may act here. `close()`
    // fires its event a task later, so every deliberate drop — openSession
    // switching conversations, _renderRestoreFailure, deleteChat,
    // startNewChatFromGesture's catch — runs this handler after the caller
    // has already set its own status and possibly armed a replacement
    // socket. A superseded socket acting then would erase that caller's
    // error line, re-arm serverReadyPromise behind a live socket (so the next
    // submit waits out its 30 s timeout for a `ready` frame that already
    // arrived), and reconnect a conversation nobody is looking at.
    if (ws !== sock) return;
    if (_sessionReadOnlyNotice(chatId) || _isSessionReadOnlyKind(ev.reason)) {
      _markSessionReadOnly(chatId, _sessionReadOnlyNotice(chatId), ev.reason);
      return;
    }
    // Re-arm so the next openSession starts with an unresolved promise —
    // and, for a reconnect of this same conversation, so that whoever is
    // already awaiting the current one is bridged onto the new attach rather
    // than left to time out (see resetServerReady).
    resetServerReady(chatId);
    if (_agentAccessRevoked.has(chatId)) {
      _stopTurnWatcher();
      setStatus("");
      return;
    }
    // A rejection is not a dropped connection — a new socket would be turned
    // away identically, so skip the retries and say so now.
    const closeAction = wsCloseAction(ev.code, ev.reason, {
      rejected: WS_CLOSE_REJECTED,
      shuttingDown: WS_CLOSE_SHUTTING_DOWN,
      quiesce: QUIESCE_COPY,
    });
    if (closeAction === "rejected") {
      _stopTurnWatcher();
      setStatus(WS_RECONNECT_FAILED_COPY, "error");
      return;
    }
    if (closeAction === "shutting_down") {
      _stopTurnWatcher();
      _restoreUndeliveredSubmits(currentChatId);
      return;
    }
    if (closeAction === "quiesce_retry") {
      _scheduleQuiesceRetry(chatId, ev.reason);
      return;
    }
    setStatus("");
    if (closeAction === "final") return;
    _scheduleWsReconnect(chatId);
  };
  _noteDurable(chatId, turnStatus);
  _turnWatcher.observe(chatId, openGen, turnStatus);
}

function handleFrame(frame) {
  // Track last-seen seq per session (wave-2F task 2/3 — see
  // lastSeenSeqByChat above). Additive/back-compat: a frame with no `seq`
  // (rollout window, or a frame kind the server doesn't stamp) just isn't
  // tracked — every other code path below is unaffected either way.
  //
  // Dedup guard (wave-2F task 3): a frame whose seq is <= the highest
  // we've already applied is a duplicate we must NOT re-render — it would
  // double-append a token, re-fire a tool-call-start, etc. This can
  // legitimately happen at the seam between the reconnect replay stream
  // and the manager's own mid-turn turn_buffer resend (both can cover the
  // same in-flight turn), so silently dropping is the correct behavior,
  // not a bug signal.
  if (currentChatId && typeof frame.seq === "number") {
    const seen = lastSeenSeqByChat.get(currentChatId);
    const alreadySeen = seen !== undefined && frame.seq <= seen;
    // Approval frames are exempt: a reconnect wipes and re-draws the
    // conversation, so dropping the re-sent request would leave the user
    // with no Allow/Deny buttons and the command stalled until the gate's
    // own timeout denies it. Both handlers are keyed by request_id and
    // already no-op on a card that exists / is gone, so re-delivery cannot
    // double-render (review finding on #1145).
    if (alreadySeen && !REPLAYABLE_FRAME_TYPES.has(frame.type)) {
      return;
    }
    if (!alreadySeen) {
      lastSeenSeqByChat.set(currentChatId, frame.seq);
    }
  }
  // TEAG-126: the pending-submit tracker is cleared ONLY by the server's
  // own answer to that submit — `user_message_ack` (persisted) or an `error`
  // frame (refused / failed) — never by a frame that merely proves the
  // server is alive: a late `runner_ready`, another turn's tokens or a
  // co-driver's frames say nothing about THIS submit (Devin Review on
  // #2701; clearing on them lost the draft when the failure came later).
  if (_HINT_ENDING_FRAME_TYPES.has(frame.type)) clearActivityHint();
  if (SOCKET_STOP_SETTLING_FRAMES.has(frame.type)) _clearSocketStopWait();
  switch (frame.type) {
    case "cancel_result":
      _settleSocketStop(frame.outcome);
      break;
    case "ready":
    case "runner_ready":
      _stopTurnWatcher();
      if (typeof _resetQuiesceRetry === "function") _resetQuiesceRetry();
      // Connected is the NORMAL state, and so is having reconnected — the
      // permanent "Connected." pill, the "Disconnected" one and the transient
      // "Resuming session…" line all told the reader about infrastructure
      // they never asked about. Clear whatever is up instead; the status
      // surfaces only when there is something for them to do about it.
      setStatus("");
      // #1973: the attach's own verdict on whether a turn is running. The
      // ticket's flag is a pre-socket guess (and is always false on a replica
      // with no ChatManager) — this corrects it, in both directions, but only
      // for a turn the REATTACH guessed at: a submit's own turn is waiting on
      // a message the server has not received yet.
      if (_reattachGuessedTurn && frame.turn_in_flight === false) {
        setTurnInFlight(false);
      } else if (frame.turn_in_flight === true && !_turnInFlight) {
        _reattachGuessedTurn = true;
        setTurnInFlight(true, { immediate: true });
      }
      // Reconcile the REST-fetch-to-attach gap (see `_historyRecheckPending`).
      // Consumed on the first ready/runner_ready after every open, whichever
      // it is — a later `ready` broadcast this tab was never gated for (a
      // resume-from-pause, e.g.) must not retrigger this.
      if (_historyRecheckPending) {
        _historyRecheckPending = false;
        // `_turnInFlight` (read AFTER the reattach-guess correction above, so
        // a guess this frame just proved wrong doesn't count) catches a
        // submit whose turn has already started; `_localSubmitPending`
        // catches one that hasn't yet — a fresh chat's own first send draws
        // its bubble right after `ensureWsReady()` resolves, but settling any
        // attachments and the (network-round-trip) onboarding check both run
        // BEFORE `_turnInFlight` goes true, and either can let this exact
        // `ready` land first with the server's honest "nothing running yet".
        // Every other case this reconciles — reopening a chat, reconnecting
        // mid-idle — has no submit of its own in flight, so both flags are
        // already false and this still fires.
        if (frame.turn_in_flight === false && currentChatId && !_turnInFlight && !_localSubmitPending) {
          // Recorded (not just fired) so a submit that reaches its own render
          // point while this is still in flight can wait its turn — see
          // `_historyRecheckInFlight`'s own comment.
          const chatId = currentChatId;
          const promise = reconcileHistory(chatId).finally(() => {
            if (_historyRecheckInFlight && _historyRecheckInFlight.promise === promise) {
              _historyRecheckInFlight = null;
            }
          });
          _historyRecheckInFlight = { chatId, promise };
        }
      }
      // Unblock any in-flight ``submitUserMessage`` that's awaiting the
      // server's confirmation that the runner is alive. Two frames fire
      // (``ready`` once after WS open, ``runner_ready`` after subprocess
      // boot) but the first one is enough — manager.attach has populated
      // self._live by the time ``ready`` goes out.
      // Settled BEFORE the call, so a resetServerReady() reached from
      // anything this unblocks cannot mistake a resolved promise for a
      // pending one and keep waiters on a gate that will never re-open.
      _serverReadySettled = true;
      if (resolveServerReady) resolveServerReady();
      break;
    case "user_message_ack": {
      // The one frame that proves THIS submit was persisted (server:
      // `_deliver_user_msg`); matched by the id the submit sent. A
      // `duplicate` ack means the server already had it — a resend of a
      // restored draft whose original landed after all. That original landed
      // AFTER this tab's last history load (or the lookup would have found
      // it and nothing would have been restored), and no frame ever draws a
      // late user row, so the resend's own bubble is the only thing on
      // screen standing for the message: it stays (review on #2701,
      // round 5 — taking it down left the message with no trace until the
      // next reload).
      _stampSubmittedMessage(frame);
      _settlePendingSubmit(currentChatId, frame.client_msg_id);
      break;
    }
    case "user_message_nack":
      _handleUserMessageNack(frame);
      break;
    case "token":
      _noteIncomingActivity();
      appendToken(frame.text);
      break;
    case "activity":
      _noteIncomingActivity();
      if (frame.kind === "tool_input") _sealStreamingSegment();
      noteActivityHint(frame);
      setTurnInFlight(true);
      break;
    case "attachment_progress":
      if (frame.message) renderSystemNote(frame.message, "warn");
      break;
    case "tool_call":
      _noteIncomingActivity();
      // Data-app preview/refresh/close/credentials tools drive the split
      // pane instead of the generic "running…" tool block — suppress the
      // usual start-render for them (see handlePreviewDirective below), and
      // remember the call id so a result frame from before results named
      // their tool can still be recognized as a preview result.
      if (_isPreviewTool(frame.tool)) {
        if (frame.tool_use_id) _previewToolCallIds.set(frame.tool_use_id, _bareToolName(frame.tool));
        clearThinkingPlaceholder();
        // No card, but still an inline block boundary: the text streamed
        // before this call is finished, and whatever the agent says after it
        // (or the credentials block its result renders) belongs below. Without
        // the seal the next delta landed mid-paragraph — "Let me refresh
        // it:The preview should be refreshing now."
        _sealStreamingSegment();
        break;
      }
      if (_userNoteToolCall(frame)) break;
      if (_standingToolCall(frame)) break;
      if (frame.tool === "AskUserQuestion") {
        // The question card (question_request frame) IS this tool's UI —
        // the generic "running…" block would just duplicate it. Its
        // tool_result no-ops in renderToolCallEnd (no card was started).
        clearThinkingPlaceholder();
        break;
      }
      renderToolCallStart(frame);
      break;
    case "tool_result": {
      // MCP tool results arrive as a list of text blocks that the runner
      // collapses into a joined string (runner._emit_tool_result), so the
      // directive is often a JSON *string*, not a parsed object — and the
      // engine provider forwards kai-agent's raw MCP envelope
      // ({content:[{type:"text",text:"<json>"}]}) json.dumps'd, which puts
      // the directive one level down. Resolve every shape before the check:
      // an enveloped directive used to miss it and render the "Preview
      // unavailable." fallback — twice per turn (refresh + credentials),
      // with the shareable URL dropped on the floor.
      if (_userNoteToolResult(frame)) break;
      if (_standingToolResult(frame)) break;
      const result = _unwrapPreviewToolResult(frame.result);
      const trackedPreviewCall = !!frame.tool_use_id && _previewToolCallIds.has(frame.tool_use_id);
      if (trackedPreviewCall && _isPreviewDirective(result)) {
        handlePreviewDirective(result);
        _previewToolCallIds.delete(frame.tool_use_id);
        break;
      }
      // A preview tool whose result isn't a directive (a raised error, or the
      // friendly `data_apps_disabled` payload) — matched by the tool name the
      // result frame carries, or, for an older frame whose `tool` is the call
      // id, by the id tracked from the suppressed tool_call. Without this the
      // pane spinner runs forever (the tool_call start was suppressed, so
      // renderToolCallEnd has no card to finish).
      const trackedTool = frame.tool_use_id ? _previewToolCallIds.get(frame.tool_use_id) : undefined;
      if (trackedTool !== undefined || _isPreviewTool(frame.tool)) {
        if (frame.tool_use_id) _previewToolCallIds.delete(frame.tool_use_id);
        const erroredTool = trackedTool !== undefined ? trackedTool : _bareToolName(frame.tool);
        // Route by WHICH tool errored, not merely whether a pane is open:
        // the credentials tool drives no pane, so its failure must render
        // inline — otherwise it would clobber a live preview the user is
        // watching (pane placeholder re-shown, iframe hidden).
        if (erroredTool !== "agnes_data_app_credentials" && previewPaneEl) {
          _previewPaneError(result);
        } else {
          _renderPreviewToolError(result);
        }
        break;
      }
      renderToolCallEnd(frame);
      break;
    }
    case "assistant_message":
      _noteIncomingActivity();
      // A turn that COMPLETED proves the connection, so the next drop starts
      // with a full retry budget again. Deliberately not the `ready` frame: a
      // socket that merely opened proves nothing, and refilling on it would
      // let a flapping connection retry forever (kai-chat resets on the same
      // completed-turn signal, for the same reason).
      _wsReconnectAttempts = 0;
      finalizeAssistantMessage(frame);
      _renderTurnUserNotes();
      break;
    case "session_renamed":
      applySessionRename(frame);
      break;
    case "turn_state":
      applyTurnStateFrame(frame);
      break;
    case "approval_request":
      renderApprovalRequest(frame);
      break;
    case "approval_resolved":
      resolveApprovalCard(frame);
      break;
    case "question_request":
      renderQuestionRequest(frame);
      break;
    case "question_resolved":
      resolveQuestionCard(frame);
      break;
    case "question_answer_refused":
      reopenQuestionCard(frame);
      break;
    // The terminal frames below all disarm the long-run notification nudge —
    // a turn that has stopped is no longer worth offering to be pinged about
    // — and collapse this turn's tool-call cards down to their header line.
    case "cancelled":
      _resetTurnUserNotes();
      // A turn that stopped before any answer text painted has no first-token
      // time to report; one that stopped after keeps its mark (see `done`).
      _journeyCancel("chat_first_token", ws, { unlessMarked: true });
      _flushStreamingTail();
      renderSystemNote("This answer was stopped.", "info");
      setTurnInFlight(false);
      onboardingNoteTurnEnded();
      _collapseFinishedToolCalls();
      break;
    case "confirmation_required":
      // The runner stopped the turn at the per-turn tool budget — often no
      // assistant_message follows, so without this note the turn just froze
      // with zero explanation (the frame used to be silently dropped).
      _journeyCancel("chat_first_token", ws, { unlessMarked: true });
      _flushStreamingTail();
      renderSystemNote(
        `Stopped early: this turn hit its tool-call budget${frame.budget ? ` (${frame.budget})` : ""}. Send a message to continue where it left off.`,
        "warn",
      );
      setStatus("Tool budget reached.", "warn");
      setTurnInFlight(false);
      onboardingNoteTurnEnded();
      _collapseFinishedToolCalls();
      break;
    case "error": {
      if (_isSessionReadOnlyKind(frame.kind)) _markSessionReadOnly(currentChatId, frame.message, frame.kind);
      _journeyCancel("chat_first_token", ws, { unlessMarked: true });
      _flushStreamingTail();
      if (currentAssistantArticle) currentAssistantArticle.classList.remove("is-streaming", "is-trailing");
      // TEAG-126 / gap B: an error frame that NAMES a submit is the server's
      // answer to it — `delivery_failed` (an exception `reader_loop` used to
      // let unwind the WS handler, closing the socket silently, now answered
      // on the SAME socket) or `runner_not_ready` (the sandbox never came up
      // for it; review on #2701, round 5). `chatErrorCopy` below still
      // renders the note; this puts the text back where the reader can send
      // it again. An older server's `delivery_failed` carries no id and
      // answers every outstanding submit of the chat.
      const answersSubmit = frame.kind === "delivery_failed" || !!frame.client_msg_id;
      // A refusal for the message's artifacts (#2983 PR D) takes the whole
      // submit back — text to the composer, chips re-staged — instead of
      // marking it "not sent" with a Resend that would carry the same
      // unreadable reference again.
      if (answersSubmit && !frame.persisted && (_isSessionReadOnlyKind(frame.kind) || /^(artifact|selection_)/.test(String(frame.kind || "")))) {
        _takeBackRefusedArtifacts(currentChatId, frame.client_msg_id);
      }
      if (answersSubmit) {
        if (frame.persisted) {
          // The row exists (the hand-off failed after the persist): a retry
          // would land a second copy, so the bubble stays and the text does
          // not come back; the note below says what happened.
          _settlePendingSubmit(currentChatId, frame.client_msg_id);
        } else {
          _restoreUndeliveredSubmits(currentChatId, { note: false, only: frame.client_msg_id || null });
        }
      }
      // Any OTHER error frame is a broadcast about the turn, not an answer
      // to a submit (review on #2701): it leaves the tracker alone.
      // A turn stopped because nobody answered resumes on the single word
      // "continue" — so the word goes behind a button rather than being
      // dictated to the reader, who is looking straight at a composer and a
      // sentence telling them what to type into it.
      //
      // `resumable` is the runner's own claim that the stop LANDED (see the
      // note beside TURN_STOPPED_NO_ANSWER). The other variant of this same
      // kind says the turn may still be running, and offering to start a
      // second one on top of it is the one thing that must not happen here.
      // An older server sends no flag at all, which reads as false and
      // leaves the sentence that tells them to type it.
      const canResume = /human_input_timeout|turn_paused/i.test(String(frame.kind || "")) && frame.resumable === true;
      if (frame.kind === "agent_access") {
        _agentAccessRevoked.add(currentChatId);
        renderSystemNote("You no longer have access to this agent, so it cannot answer here.", "warn");
        setTurnInFlight(false);
        onboardingNoteTurnEnded();
        _collapseFinishedToolCalls();
        break;
      }
      if (frame.kind === "companion_access" && _boundDiscussMeta() && window.ArtifactDock) {
        _renderArtifactChatClosed(frame.reason);
        setTurnInFlight(false);
        onboardingNoteTurnEnded();
        _collapseFinishedToolCalls();
        break;
      }
      renderSystemNote(
        chatErrorCopy(frame.message, frame.kind, {
          canResume,
          persisted: !!frame.persisted,
          retryAfterSeconds: frame.retry_after_seconds,
        }),
        chatErrorTone(frame.message, frame.kind),
        {
          action: canResume ? { label: "Continue", onClick: () => submitUserMessage("continue") } : undefined,
          detail: chatErrorDetail(frame.message, frame.kind),
        },
      );
      setTurnInFlight(false);
      onboardingNoteTurnEnded();
      _collapseFinishedToolCalls();
      break;
    }
    case "done":
      // A turn that stopped without ever finalizing (interrupt surfaced as
      // an exception — no trailing assistant_message) must not leave the
      // stream pointers armed, or the next turn appends into this bubble.
      _resetStreamingState();
      _resetTurnUserNotes();
      // The turn terminator closes `chat_first_token`'s long-task window —
      // its duration was fixed at the first paint. Never marked = cancelled.
      _journeyEndAfterPaint("chat_first_token", ws);
      setTurnInFlight(false);
      onboardingNoteTurnEnded();
      _collapseFinishedToolCalls();
      // A conversation gets its history row only once it has a message
      // (`_showsInRail`). Normally the auto-title frame brings it in, but a
      // title can fail or arrive late, and a finished turn is proof enough.
      if (currentChatId && !_sidebarRows().some(li => li.dataset.id === currentChatId)) {
        loadSidebar().catch(() => {});
      }
      // The session-files block listens for this to refresh its count and to
      // surface a deliverable the turn just wrote (see §6). A CustomEvent
      // rather than a direct call: that block is a separate IIFE with no
      // exported handle, and the frame switch should not grow a dependency
      // on it.
      document.dispatchEvent(new CustomEvent("agnes:turn-end"));
      break;
    case "standing_instruction":
      _showStandingChanges(frame.changes);
      break;
    case "session_participants":
      // §5.3 Co-presence: full re-render of the participant roster.
      // Co fields are optional — an older server that never sends this frame
      // degrades gracefully (renderParticipants with empty list is a no-op).
      renderParticipants(frame.participants || []);
      // A co-session runs in an EPHEMERAL sandbox with no link to anyone's
      // personal workspace (SR-6, prepare_ephemeral_session_dir) — so an
      // upload has no path there. ``participant_emails`` is empty for a solo
      // session, which makes a non-empty roster the co-drive signal.
      ChatAttachments.setCoDrive((frame.participants || []).length > 0);
      break;
    case "full_refresh":
      // wave-2F task 3: the server couldn't confidently replay everything
      // since our last-seen seq (coordination-backend reset, or the
      // replay stream's MAXLEN evicted past our watermark) — reload
      // persisted history from REST instead of risking a silently
      // incomplete transcript. Drop our seq watermark for this chat too:
      // reloaded history carries no seq (see app.chat.frame_seq's
      // docstring on unstamped historical messages), so the next
      // reconnect must start fresh (last_seq omitted) rather than ask for
      // a replay window we have no way to reason about anymore.
      lastSeenSeqByChat.delete(currentChatId);
      if (currentChatId) {
        const refreshed = currentChatId;
        Promise.resolve(loadAndRenderHistory(refreshed))
          // The reload wiped the transcript, not-sent bubbles included.
          .then(() => _redrawUnsentSubmits(refreshed))
          .catch(() => {});
      }
      break;
  }
  // Every state the indicator derives from changes on a frame, so re-deriving
  // once here — after the case has done its work, never inside it — is what
  // makes the signal outlive the first frame (#2156). Doing it per-case is
  // what the old code effectively did, and it is how the eight clears and one
  // show drifted apart. Placed after the switch so no half-applied state (a
  // segment sealed, its tool card not yet appended) is ever painted.
  syncActivityIndicator();
  _hideCapabilitiesUnderTranscript();
  _retryHistoryAfterTurn(frame);
}

/** Apply a server-pushed title update for a session — fires when the
 *  Haiku auto-title (or any future inline rename) lands. We update:
 *
 *  - the in-memory sidebar cache so Cmd+K picks up the new title;
 *  - the sidebar <li>'s visible label + aria/title attributes;
 *  - the main-panel thread header, if the renamed session is active.
 *
 *  No-op if the frame is malformed or for a session we don't know
 *  about (e.g. the user already deleted it). */
function applySessionRename(frame) {
  const { chat_id: id, title } = frame || {};
  if (!id || !title) return;
  // Cache update — Cmd+K palette reads from here.
  const cached = _sessionsCache.find(s => s.id === id);
  if (cached) cached.title = title;
  // Live sidebar item — in either list (a pinned conversation lives in the
  // rail's Pinned section, not in #chat-list).
  const li = _sidebarRows().find(row => row.dataset.id === id);
  if (li) {
    const label = li.querySelector(".cloud-chat-list-label");
    if (label) {
      // When the sidebar is collapsed, the visible content is the
      // initial — store the new full title in data-full-title so the
      // expand-back round-trip is lossless. Otherwise just paint the
      // new title in directly.
      if (typeof isSidebarCollapsed === "function" && isSidebarCollapsed()) {
        label.dataset.fullTitle = title;
        label.textContent = _firstInitial({ title });
      } else {
        label.textContent = title;
      }
    }
    const link = li.querySelector(".cloud-chat-list-link");
    if (link) {
      const describe = (window.agentMark && window.agentMark.describe) || ((_s, t) => t);
      link.title = describe(cached || {}, title);
      link.setAttribute("aria-label", link.title);
    }
    // The row menu's trigger names the conversation in its accessible label.
    // (Its menu ITEMS don't — they're generic verbs inside a panel already
    // scoped to this row — so there is nothing else here to re-label.)
    const kebab = li.querySelector(".chat-rowmenu-btn");
    if (kebab) kebab.setAttribute("aria-label", `More actions for ${title}`);
  }
  // No row yet: an empty session has none (`_showsInRail`), and this title is
  // the first sign it has a message. Draw the list again so the conversation
  // appears — titled, in one step — rather than at the next full page load.
  // Only for the conversation on screen; another one without a row is one the
  // rail's cap already left out.
  if (!li && id === currentChatId) loadSidebar().catch(() => {});
  // Main-panel header.
  if (id === currentChatId) setThreadTitle(title);
}

// ---------- Bubble + avatar + actions ------------------------------------
// Each turn renders as a <article class="msg msg-<role>"> with an
// avatar, a bubble (body + optional tool details + hover actions row).
// Streaming uses the same shell — appendToken appends to the body,
// finalize re-renders it through marked.parse and attaches the
// actions row (timestamp + copy button) once the content is stable.

function userInitial() {
  const email = document.body.dataset.userEmail || "";
  return (email[0] || "?").toUpperCase();
}

function formatTime(d) {
  return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

/** Build the empty bubble shell — avatar + bubble + body, no content
 *  yet. ``createdAt`` accepts an ISO string or a Date; falls back to
 *  ``new Date()`` for live turns. The article is NOT yet attached to
 *  the DOM. */
function createMessageShell({ role, createdAt }) {
  const article = document.createElement("article");
  article.className = `msg msg-${role}`;
  const ts = createdAt
    ? (createdAt instanceof Date ? createdAt : new Date(createdAt))
    : new Date();
  article.dataset.createdAt = ts.toISOString();

  const avatar = document.createElement("div");
  avatar.className = "msg-avatar";
  avatar.setAttribute("aria-hidden", "true");
  if (role === "assistant") {
    avatar.classList.add("msg-agent-avatar");
    avatar.dataset.agentAvatarSize = "28";
    avatar.dataset.agentAvatarFace = "always";
    _paintAgentAvatarHost(avatar, _threadAgentIdentity());
  } else {
    avatar.textContent = role === "user" ? userInitial() : "A";
  }
  article.appendChild(avatar);

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  const body = document.createElement("div");
  body.className = "msg-body";
  bubble.appendChild(body);
  article.appendChild(bubble);
  return article;
}

const _COPY_ICON_SVG =
  '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">' +
  '<rect x="4.25" y="4.25" width="9" height="9" rx="1.5"/>' +
  '<path d="M2.75 11V3.25C2.75 2.7 3.2 2.25 3.75 2.25H10"/>' +
  "</svg>";

// Copy text to the clipboard, resolving true on success. The async
// Clipboard API is the preferred path but is unavailable or rejects in
// several deployed setups even over HTTPS — a restrictive
// Permissions-Policy, an <iframe> without `clipboard-write`, a
// not-fully-trusted cert behind a TLS-terminating proxy, or simply a
// browser that gates it. When it's missing or throws, fall back to a
// throwaway off-screen <textarea> + document.execCommand("copy"), which
// works synchronously from the click gesture in those contexts. Without
// this fallback the copy buttons just showed "Couldn't copy to clipboard".
async function copyTextToClipboard(text) {
  const value = text || "";
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch (_) {
      /* blocked despite a secure context — fall through to execCommand */
    }
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    // Off-screen but still rendered — execCommand("copy") can't read from a
    // display:none element, so park it out of view instead of hiding it.
    ta.style.position = "fixed";
    ta.style.top = "-9999px";
    ta.style.left = "0";
    document.body.appendChild(ta);
    const sel = document.getSelection();
    const prevRange = sel && sel.rangeCount ? sel.getRangeAt(0) : null;
    ta.select();
    ta.setSelectionRange(0, value.length);
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    // Restore any pre-existing user selection we clobbered.
    if (prevRange && sel) {
      sel.removeAllRanges();
      sel.addRange(prevRange);
    }
    return ok;
  } catch (_) {
    return false;
  }
}

// Tracks the most recent user message text so the "↻ Ask again"
// button on the latest assistant turn can re-fire it. Updated by
// submitUserMessage() on every send.
let lastUserText = "";

// ArrowUp/ArrowDown recall of this chat's own sent messages, shell-history
// style. _promptHistory is seeded from persisted history on load/reconnect
// (loadAndRenderHistory) and appended to on every send (submitUserMessage).
// _historyPos indexes into it; _promptHistory.length means "not browsing,
// show the live draft". _historyDraft holds that draft so ArrowDown past
// the newest entry restores whatever the user was mid-typing.
let _promptHistory = [];
let _historyPos = 0;
let _historyDraft = "";
let _historyBrowsing = false;

// Tracks the most recent assistant message so the "Ask again"
// affordance + any other "latest only" UI can be moved as the
// conversation progresses. _markLatestAssistant clears the prior
// .is-latest-assistant marker before applying the new one — CSS
// hides ".msg-regenerate" outside the latest article so we don't
// have to scrub the button from old turns.
let lastAssistantArticle = null;
function _markLatestAssistant(article) {
  if (lastAssistantArticle && lastAssistantArticle !== article) {
    lastAssistantArticle.classList.remove("is-latest-assistant");
  }
  lastAssistantArticle = article;
  if (article) article.classList.add("is-latest-assistant");
}

/** Attach (or replace) the actions row on an existing message
 *  article. ``copyText`` is the raw text the copy button writes to
 *  the clipboard — usually the same markdown that built the body. */
function attachMessageActions(article, copyText) {
  const bubble = article.querySelector(".msg-bubble");
  if (!bubble) return;
  const existing = bubble.querySelector(".msg-actions");
  if (existing) existing.remove();

  const wrap = document.createElement("div");
  wrap.className = "msg-actions";
  // This row belongs to the MESSAGE, so it sits above any follow-up
  // suggestions rather than below them — see `_BUBBLE_TAIL_ORDER`, which is
  // where that order is declared for every piece of the tail.
  const appendRow = () => _placeInTail(bubble, wrap, ".msg-actions");

  const ts = article.dataset.createdAt
    ? new Date(article.dataset.createdAt)
    : new Date();
  const time = document.createElement("time");
  time.className = "msg-time";
  time.dateTime = ts.toISOString();
  time.textContent = formatTime(ts);
  time.title = ts.toLocaleString();
  wrap.appendChild(time);

  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "msg-copy";
  copy.title = "Copy message";
  copy.setAttribute("aria-label", "Copy message");
  copy.innerHTML = _COPY_ICON_SVG;
  copy.onclick = async (e) => {
    e.stopPropagation();
    if (await copyTextToClipboard(copyText || "")) {
      copy.classList.add("is-copied");
      setTimeout(() => copy.classList.remove("is-copied"), 1400);
      showToast("Message copied", "ok");
    } else {
      showToast("Couldn't copy to clipboard", "warn");
    }
  };
  wrap.appendChild(copy);

  // Thumbs up/down on a completed assistant turn (LLM observability design
  // §3.5) — only when the article carries the turn id the client learns
  // from the WS frames (finalizeAssistantMessage / renderMessage stamp it
  // onto `article.dataset.turnId`). A row with no turn id (a synthetic
  // system card, an orphaned/interrupted turn) gets no thumbs — there is
  // nothing to key the rating on.
  if (article.classList.contains("msg-assistant") && article.dataset.turnId) {
    wrap.appendChild(buildFeedbackControls(article.dataset.turnId));
  }

  // "↻ Ask again" — only meaningful on assistant turns; CSS keeps
  // it hidden on every assistant message except .is-latest-assistant
  // so the user sees one button at a time at the bottom of the
  // thread (ChatGPT pattern). Re-fires lastUserText via the same
  // submitUserMessage path so streaming, status, and toast logic
  // all run identically.
  if (article.classList.contains("msg-assistant")) {
    const regen = document.createElement("button");
    regen.type = "button";
    regen.className = "msg-regenerate";
    regen.title = "Ask the same question again";
    regen.setAttribute("aria-label", "Ask the same question again");
    regen.innerHTML =
      '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<path d="M2 8a6 6 0 1 1 1.76 4.24"/>' +
      '<path d="M2 12V8h4"/>' +
      "</svg>" +
      '<span>Ask again</span>';
    regen.onclick = (e) => {
      e.stopPropagation();
      if (!lastUserText) return;
      submitUserMessage(lastUserText);
    };
    wrap.appendChild(regen);
  }

  appendRow();
}

/** Build the thumbs up/down control for one completed assistant turn (LLM
 *  observability design §3.5). Verdict POSTs on click; a thumbs-down also
 *  reveals a one-line optional comment box whose Enter/blur re-submits WITH
 *  the comment — server-side this is the SAME `(turn_id, user_id)` row,
 *  upserted, never a second opinion. */
function buildFeedbackControls(turnId) {
  const wrap = document.createElement("div");
  wrap.className = "msg-feedback";
  let commentInput = null;

  const removeComment = () => {
    if (commentInput) {
      commentInput.remove();
      commentInput = null;
    }
  };
  const select = (verdict) => {
    up.classList.toggle("is-selected", verdict === "up");
    down.classList.toggle("is-selected", verdict === "down");
  };

  const up = document.createElement("button");
  up.type = "button";
  up.className = "msg-feedback-btn";
  up.dataset.verdict = "up";
  up.title = "Good answer";
  up.setAttribute("aria-label", "Good answer");
  up.innerHTML =
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M2 14h2.5V6.5H2V14Z"/>' +
    '<path d="M6 6.5l1-4a1.4 1.4 0 0 1 2.75.4V6H12a1.5 1.5 0 0 1 1.46 1.82l-.9 4.5A2 2 0 0 1 10.6 14H6V6.5Z"/>' +
    "</svg>";
  up.onclick = async (e) => {
    e.stopPropagation();
    removeComment();
    if (await submitFeedback(turnId, "up")) select("up");
  };
  wrap.appendChild(up);

  const down = document.createElement("button");
  down.type = "button";
  down.className = "msg-feedback-btn";
  down.dataset.verdict = "down";
  down.title = "Bad answer";
  down.setAttribute("aria-label", "Bad answer");
  down.innerHTML =
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M14 2h-2.5v7.5H14V2Z"/>' +
    '<path d="M10 9.5l-1 4a1.4 1.4 0 0 1-2.75-.4V10H4a1.5 1.5 0 0 1-1.46-1.82l.9-4.5A2 2 0 0 1 5.4 2H10v7.5Z"/>' +
    "</svg>";
  down.onclick = async (e) => {
    e.stopPropagation();
    if (!(await submitFeedback(turnId, "down"))) return;
    select("down");
    if (commentInput) return;
    commentInput = document.createElement("input");
    commentInput.type = "text";
    commentInput.className = "msg-feedback-comment";
    commentInput.maxLength = 2000;
    commentInput.placeholder = "What was wrong? (optional)";
    const resend = () => {
      const comment = commentInput.value.trim();
      if (comment) submitFeedback(turnId, "down", comment);
    };
    commentInput.addEventListener("click", (ev) => ev.stopPropagation());
    commentInput.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        commentInput.blur();
      }
    });
    commentInput.addEventListener("blur", resend);
    wrap.appendChild(commentInput);
    commentInput.focus();
  };
  wrap.appendChild(down);

  return wrap;
}

/** POST one turn's verdict (LLM observability design §3.5). Resolves true on
 *  success — callers gate the ``is-selected`` state on it so a failed submit
 *  never shows a rating that did not actually land. */
async function submitFeedback(turnId, verdict, comment) {
  const body = { turn_id: turnId, verdict };
  if (comment) body.comment = comment;
  try {
    await api(`/api/chat/sessions/${currentChatId}/feedback`, {
      method: "POST",
      body: JSON.stringify(body),
    });
    return true;
  } catch (err) {
    showToast(
      err.status === 501 ? "Feedback needs the Postgres app-state backend." : "Couldn't send feedback.",
      "warn",
    );
    return false;
  }
}

/** Whether a persisted assistant row is a partial-save of an interrupted turn
 *  — the `{interrupted: true, reason}` marker `ChatManager._partial_save`
 *  stores in `tool_calls` ahead of whatever calls did run (#1973). */
function _isInterruptedRow(m) {
  return Array.isArray(m.tool_calls) && m.tool_calls.some(tc => tc && tc.interrupted === true);
}

/** The `reason` on an interrupted row's marker (see `_isInterruptedRow`), or
 *  `undefined` for a row with no marker. `"human_input_timeout"` is the ONE
 *  reason with its own reload copy (a question/approval nobody answered) —
 *  every other reason ("idle_ttl", "ws_disconnect", a server restart, ...)
 *  is an ordinary forced teardown and keeps the generic note (#2834 /
 *  TEAG-215). */
function _interruptedReason(m) {
  const marker = Array.isArray(m.tool_calls) ? m.tool_calls.find(tc => tc && tc.interrupted === true) : null;
  return marker ? marker.reason : undefined;
}

/** A message from history.
 *
 *  An assistant turn is a SEQUENCE — prose, a tool call, more prose about what
 *  came back — and `m.parts` is that sequence (schema v123, see
 *  app/chat/message_parts.py). This walks it in ORDER and emits one node per
 *  part, so a reload puts every tool card back where it actually ran (#1504).
 *
 *  Nothing is hoisted. An earlier version painted the first TEXT part into the
 *  message bubble regardless of its position, which silently reversed a turn
 *  that OPENS with a tool call (an agent calling a tool before saying
 *  anything): the prose came out above the card that ran first, while the live
 *  stream renders card-then-text for the same turn. Order is array order, and
 *  the only way to guarantee that is to never reorder.
 *
 *  The first text bubble is the PRIMARY article — it owns the avatar and the
 *  sender attribution. The turn's LAST text bubble carries the tail: sources
 *  chips, the copy/actions row, latest-assistant marking and the collapse cap
 *  — exactly where finalizeAssistantMessage puts them on the live turn, so a
 *  reload doesn't move the copy row from the end of the answer to the middle.
 *  Text parts between the two are continuation bubbles under the card above
 *  them, which is what a sealed live segment looks like.
 *
 *  A row written before v123 has no `parts`; it falls back to `content` plus
 *  the positionless `tool_calls` after it. That is not a degraded choice but
 *  the only honest one — the ordering those rows lost is not in the data, and
 *  placing cards by guess would show tool calls where they never ran.
 */
/** Quote a value for use inside a `[attr="…"]` CSS selector. Row ids are
 *  server-minted (`msg_<hex>`) and would need no escaping today; doing it
 *  anyway costs one line and means a future id shape cannot turn a lookup
 *  into a selector-syntax error. */
function _attrValue(v) {
  return String(v).replace(/["\\]/g, "\\$&");
}

function renderMessage(m) {
  // One persisted row, one bubble. The transcript is drawn from two sources
  // that can overlap — the REST history reload and whatever the socket
  // replays — and every append path below is unconditional, so a row that
  // arrives twice was simply drawn twice. The server has always sent the row
  // id (`app/api/chat.py`'s history payload); nothing read it.
  //
  // This is a backstop, not the fix for any one bug: a bubble with NO id (the
  // optimistic echo of a submit, a streaming answer) cannot be recognised
  // here and still must not be drawn twice in the first place.
  if (m.id && $("chat-messages").querySelector(`[data-message-id="${_attrValue(m.id)}"]`)) return;
  // Someone said something, so any "pick up from this point" offer standing
  // above is about a tail that no longer exists. Placed AFTER the duplicate
  // guard above — a row drawn twice must not count as a second message.
  if (m.role === "user") _retireNoteAction();
  const parts = Array.isArray(m.parts) && m.parts.length ? m.parts : null;
  //: DOM nodes in the order they will be appended. Built first, appended
  //: after, so the collapse cap can measure a node that is already in the
  //: document.
  const nodes = [];
  const reloadedNotes = [];
  let primary = null;
  let tailArticle = null;

  const pushTextBubble = (text) => {
    // Every shell gets the row's created_at: whichever bubble ends up
    // carrying the actions row reads its timestamp from dataset.createdAt,
    // and the tail of a segmented turn is a continuation, not the primary.
    const article = createMessageShell({ role: m.role, createdAt: m.created_at });
    const body = article.querySelector(".msg-body");
    body.innerHTML = renderAnswerMarkdown(text || "");
    enhanceCodeBlocks(body);
    enhanceTables(body);
    renderMermaidBlocks(body);
    if (primary === null) {
      primary = article;
    } else {
      // A continuation is the same speaker mid-answer: no second avatar.
      article.classList.add("is-continuation");
    }
    tailArticle = article;
    nodes.push(article);
    return article;
  };

  // A user row that carries the server's grounded selection block (a
  // companion's question, copied here by "Open in full chat"): the quote as
  // a text-only chip and the reader's own words, the way the companion page
  // shows it — never the raw fenced block, and never through the Markdown
  // renderer (the quote is author-controlled document text).
  // A user row that carries the server's attached-artifacts block ("+ →
  // Artifact", #2983 PR D): the artifacts as text-only chips (title · vN,
  // the way the composer showed them) and the sender's own words, never the
  // raw block. (The optimistic echo is drawn from the bare text — a pinned
  // call — and gets the same chips from `_decorateArtifactChips`.)
  // The words may themselves be a grounded selection block on a companion
  // turn, so that parser runs on the remainder.
  let attachedItems = null;
  let attachedRest = m.content || "";
  let attachedFromContent = false;
  if (m.role === "user" && !parts) {
    const attached = window.GroundedSelection ? window.GroundedSelection.splitAttached(m.content || "") : null;
    if (attached) {
      attachedItems = attached.artifacts;
      attachedRest = attached.question;
      attachedFromContent = true;
    } else if (Array.isArray(m.attached_artifacts) && m.attached_artifacts.length) {
      // A re-draw of a tracked submit from its bare text (`_markUnsent`):
      // the chips it carried ride on the row object.
      attachedItems = m.attached_artifacts;
    }
  }
  let runAbout = null;
  if (m.role === "user" && !parts && window.GroundedSelection && window.GroundedSelection.splitRunContext) {
    const aboutRun = window.GroundedSelection.splitRunContext(attachedRest);
    if (aboutRun) {
      runAbout = aboutRun.run;
      attachedRest = aboutRun.question;
      attachedFromContent = true;
    }
  }
  let uploadFiles = [];
  if (m.role === "user" && !parts) {
    const uploads = ChatAttachments.splitUploadLines(attachedRest);
    uploadFiles = uploads.files;
    if (uploadFiles.length) attachedRest = uploads.rest;
  }
  const grounded =
    m.role === "user" && !parts && window.GroundedSelection ? window.GroundedSelection.split(attachedRest) : null;
  if ((attachedItems && window.ChatArtifactPicker) || uploadFiles.length || runAbout) {
    const article = createMessageShell({ role: m.role, createdAt: m.created_at });
    const body = article.querySelector(".msg-body");
    if (runAbout) body.appendChild(_runCards.aboutNode(runAbout.headline || runAbout.run_id));
    if (attachedItems && window.ChatArtifactPicker) body.appendChild(_artifactChipsNode(attachedItems));
    if (uploadFiles.length) body.appendChild(_uploadChipsNode(uploadFiles, m.created_at));
    if (grounded) {
      const quote = document.createElement("span");
      quote.className = "msg-selection-quote";
      quote.textContent = grounded.quote;
      body.appendChild(quote);
    }
    const questionText = grounded ? grounded.question : attachedRest;
    if (questionText) {
      const question = document.createElement("div");
      question.className = "msg-selection-question";
      question.textContent = questionText;
      body.appendChild(question);
    }
    if (attachedFromContent || uploadFiles.length) body.appendChild(_originalTextDisclosure(m.content));
    primary = article;
    tailArticle = article;
    nodes.push(article);
  } else if (grounded) {
    const article = createMessageShell({ role: m.role, createdAt: m.created_at });
    const body = article.querySelector(".msg-body");
    const quote = document.createElement("span");
    quote.className = "msg-selection-quote";
    quote.textContent = grounded.quote;
    body.appendChild(quote);
    const question = document.createElement("div");
    question.className = "msg-selection-question";
    question.textContent = grounded.question;
    body.appendChild(question);
    primary = article;
    tailArticle = article;
    nodes.push(article);
  } else if (!parts) {
    pushTextBubble(_interruptedReason(m) === "human_input_timeout" ? "" : m.content);
    let legacyRun = null;
    for (const tc of (m.tool_calls && m.tool_calls.length ? m.tool_calls : [])) {
      // A row can carry no `tool` name at all — the cancelled/interrupted
      // markers manager.py stores in place of a real call. Rendering those
      // unconditionally produced `tool: undefined` and an empty fence.
      if (!formatToolCall(tc)) continue;
      if (_isUserNoteTool(tc.tool)) continue;
      if (_isStandingTool(tc.tool)) continue;
      if (_islandStepsReady()) {
        if (!legacyRun) {
          legacyRun = _islandOpenRun({ live: false });
          if (legacyRun) nodes.push(legacyRun.slot);
        }
        if (legacyRun) {
          _islandRecordStep(legacyRun.id, { tool: tc.tool, args: tc.args || {} });
          continue;
        }
      }
      nodes.push(_buildToolCard({ tool: tc.tool, args: tc.args || {}, status: "replayed" }));
    }
  } else {
    let historyRun = null;
    const endHistoryRun = (recovered) => {
      if (historyRun && recovered) {
        document.dispatchEvent(new CustomEvent("agnes:transcript-run-update", { detail: { id: historyRun.id, recovered: true } }));
      }
      historyRun = null;
    };
    for (const part of parts) {
      if (!part) continue;
      if (part.type === "text") {
        endHistoryRun(true);
        pushTextBubble(part.text);
        continue;
      }
      if (part.type === "tool" && _isStandingTool(part.tool)) continue;
      if (part.type === "tool" && part.tool && !_isUserNoteTool(part.tool) && _islandStepsReady()) {
        if (!historyRun) {
          historyRun = _islandOpenRun({ live: false });
          if (historyRun) nodes.push(historyRun.slot);
        }
        if (historyRun) {
          _islandRecordStep(historyRun.id, part);
          const artifact = part.is_error === true ? null : _artifactResultOf(part.tool, part.args, part.result);
          if (artifact) {
            endHistoryRun(true);
            nodes.push(_buildArtifactResultCard(artifact));
          }
          continue;
        }
      }
      if (part.type === "tool" && _isUserNoteTool(part.tool)) {
        _collectUserNoteFromPart(part, reloadedNotes);
        continue;
      }
      if (part.type === "tool" && part.tool) {
        nodes.push(
          _buildToolCard({
            tool: part.tool,
            args: part.args || {},
            // The persisted state IS the outcome, so a replayed card no
            // longer has to omit the icon and edge to avoid claiming one.
            status: "replayed",
            state: part.state,
            result: Object.prototype.hasOwnProperty.call(part, "result") ? part.result : undefined,
            isError: part.is_error === true,
            approval: typeof part.approval === "string" ? part.approval : undefined,
          }),
        );
        const artifact =
          part.is_error === true ? null : _artifactResultOf(part.tool, part.args, part.result);
        if (artifact) nodes.push(_buildArtifactResultCard(artifact));
      }
    }
    // Degenerate row: tools but no text at all. The message still needs a
    // primary article to carry the copy row — appended LAST so the cards keep
    // the positions they actually had. An interrupted row's `m.content` IS
    // the timeout notice, and the `_isInterruptedRow` branch below already
    // renders it (via `chatErrorCopy`) in the warning note under this
    // bubble — passing it here too would show the identical sentence twice
    // on reload (#2834 / TEAG-215). The bubble itself still must exist (code
    // right after this block dereferences `primary` unconditionally), so it
    // is pushed empty instead of skipped.
    if (primary === null) pushTextBubble(_isInterruptedRow(m) ? "" : m.content);
  }

  const bubble = primary.querySelector(".msg-bubble");

  // §5.3 Co-presence: per-message sender attribution for foreign senders.
  // sender_email is an optional co-drive field — single-user sessions never
  // populate it, so this is a no-op for ordinary sessions.
  if (m.sender_email && m.sender_email !== currentUserEmail) {
    const who = document.createElement("div");
    who.className = "msg-sender-attr";
    who.textContent = m.sender_email;
    who.style.cssText = "font-size:var(--ds-text-xs,0.75rem);color:var(--ds-text-secondary);margin-bottom:2px;";
    bubble.insertBefore(who, bubble.querySelector(".msg-body"));
  }

  // Chips and the actions row belong to the turn's LAST bubble — where the
  // live path (finalizeAssistantMessage) puts them — so they read as the end
  // of the answer on reload too, not a tail stapled after its first segment.
  const tailBubble = tailArticle.querySelector(".msg-bubble");
  if (m.role === "assistant") renderSourcesChips(tailBubble, m.sources);

  // The feedback thumbs (attachMessageActions, below) key off this — a
  // history row from GET /sessions/{id}/messages carries the same `turn_id`
  // the live frame does (§3.2), NULL for a pre-migration row or the frozen
  // DuckDB backend, in which case the thumbs simply don't render.
  if (m.role === "assistant" && m.turn_id) tailArticle.dataset.turnId = m.turn_id;

  if (m.role === "assistant" && Array.isArray(m.files) && m.files.length && window.__agnesAttachFileChipsToBubble) {
    window.__agnesAttachFileChipsToBubble(tailBubble, currentChatId, m.files);
  }

  // Copy keeps the sources fence — provenance is record, hidden from the eye
  // only (see the note on stripSourcesFence) — but drops the next_actions
  // trailer: suggestions are chrome, and a copied transcript loses nothing
  // without them. It carries the WHOLE answer, not just this bubble's segment.
  attachMessageActions(tailArticle, stripNextActionsFence(m.content || ""));

  // #1973: an assistant row the server wrote for a turn that was CUT OFF
  // (ChatManager._partial_save). A reload has to be able to tell "this is all
  // Agnes managed to write" from a finished answer — and the case that used to
  // persist nothing at all, a turn interrupted before its first token, now
  // leaves a row whose whole content is this line.
  if (m.role === "assistant" && _isInterruptedRow(m)) {
    const text = _interruptedReason(m) === "human_input_timeout"
      ? chatErrorCopy(m.content, "human_input_timeout")
      : _interruptedReason(m) === "turn_paused"
      ? chatErrorCopy("", "turn_paused")
      : _interruptedReason(m) === "subprocess_crashed"
      ? _TRANSCRIPT_INTERRUPTION_NOTICES.subprocess_crashed
      : (m.content || "").trim()
        ? "This answer was interrupted before it finished."
        : `This answer was interrupted before ${_speakerName()} wrote anything — ask again to retry.`;
    nodes.push(_historyNoteNode(text));
  }
  // Runs of consecutive cards fold into groups here exactly as they do live,
  // so a reload renders the same compact trail the turn settled into rather
  // than the wall it was built from. Applied AFTER the interrupted-turn note
  // is pushed, so the note lands where it belongs — outside the run, under it,
  // which is also what its position in `nodes` already says.
  // Stamp the row id on the bubble that carries it, so a second delivery of
  // the same row is recognisable at the top of this function. Grouping wraps
  // nodes rather than replacing them, so the marker survives into the DOM.
  const idCarrier = primary || nodes[0] || null;
  if (m.id && idCarrier && idCarrier.dataset) idCarrier.dataset.messageId = String(m.id);
  if (m.role === "user") _pushStandingEvents(nodes, m.standing_instruction_events, m.id);
  if (m.role === "assistant") _pushQuestionCard(nodes, m.agent_question);
  for (const node of _groupConsecutiveToolCards(nodes)) $("chat-messages").appendChild(node);
  _renderReloadedUserNotes(tailBubble, reloadedNotes);
  if (m.role === "assistant") _markLatestAssistant(tailArticle);
  // Measured after insertion, and against the tail article only: the cards
  // and earlier segments are siblings, not part of the answer's height —
  // same as the live turn, which caps only its final segment.
  maybeMakeCollapsible(tailArticle);
  maybeScrollToBottom();
}

// ---------- Result table enhancement -------------------------------------
// marked.parse() produces a vanilla <table> for every markdown table
// the agent writes. We post-process: wrap in a horizontal-scroll
// container so wide tables don't blow up the bubble width, mark the
// table so chat.css applies the sticky-header styling, and add a
// click-to-sort handler on each <th>.
//
// Sort is column-local: clicking cycles between asc / desc, with the
// other <th>s reset. Numeric columns are sorted as numbers (parsed
// from the cell's text); everything else falls back to a
// localeCompare so accented strings sort correctly. aria-sort + a
// visual indicator (↑/↓) mirror the state so screen readers and
// sighted users agree on what's sorted.

function enhanceTables(root, { scrollCue = true } = {}) {
  if (!root) return;
  for (const table of root.querySelectorAll("table")) {
    if (table.dataset.tblEnhanced === "1") continue;
    table.dataset.tblEnhanced = "1";
    // ``.ds-table`` is the canonical Agnes table family (sticky header,
    // surface-dim row hover, tabular-nums, --text-xs UPPERCASE header
    // type per system.md). The ``.cloud-chat-table`` class only
    // forwards the sort-arrow + click-to-sort styling on top.
    table.classList.add("ds-table", "cloud-chat-table");

    // Wrap for horizontal scroll on narrow viewports.
    if (!table.parentElement.classList.contains("cloud-chat-table-wrap")) {
      const wrap = document.createElement("div");
      wrap.className = "cloud-chat-table-wrap";
      table.parentNode.insertBefore(wrap, table);
      wrap.appendChild(table);
    }
    if (scrollCue) {
      table.parentElement.classList.add("data-table-wrap");
      if (window.AgnesTableScrollCue && window.AgnesTableScrollCue.watch) {
        window.AgnesTableScrollCue.watch(table.parentElement);
      }
    }

    const thead = table.querySelector("thead");
    const tbody = table.querySelector("tbody");
    if (!thead || !tbody) continue;

    const headers = [...thead.querySelectorAll("th")];
    headers.forEach((th, idx) => {
      th.setAttribute("role", "button");
      th.setAttribute("tabindex", "0");
      th.setAttribute("aria-sort", "none");
      const label = th.textContent;
      // Wrap the text + indicator so the indicator stays anchored
      // right while the label can ellipsis if a column is narrow.
      // `label` is untrusted (agent- or peer-authored markdown table
      // header) — build the label span via textContent, never
      // interpolate it into an innerHTML template (F3, security.md).
      th.textContent = "";
      const labelSpan = document.createElement("span");
      labelSpan.className = "cloud-chat-th-label";
      labelSpan.textContent = label;
      const arrowSpan = document.createElement("span");
      arrowSpan.className = "cloud-chat-th-arrow";
      arrowSpan.setAttribute("aria-hidden", "true");
      th.appendChild(labelSpan);
      th.appendChild(arrowSpan);
      const sortRows = () => _sortTableByColumn(table, headers, idx);
      th.addEventListener("click", sortRows);
      th.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          sortRows();
        }
      });
    });
  }
}

function _sortTableByColumn(table, headers, columnIdx) {
  const tbody = table.querySelector("tbody");
  if (!tbody) return;
  const th = headers[columnIdx];
  const currentDir = th.getAttribute("aria-sort");
  const nextDir = currentDir === "ascending" ? "descending" : "ascending";
  // Reset every other column's state, set this column's.
  headers.forEach(h => h.setAttribute("aria-sort", "none"));
  th.setAttribute("aria-sort", nextDir);

  const rows = [...tbody.querySelectorAll("tr")];
  // Detect numeric column — if every non-empty cell parses as a
  // finite number, sort numerically.
  const cells = rows.map(r => (r.children[columnIdx]?.textContent ?? "").trim());
  const numericVals = cells.map(s => parseFloat(s.replace(/,/g, "")));
  const isNumeric = cells.length > 0 &&
    cells.every((s, i) => s === "" || Number.isFinite(numericVals[i]));
  const cmp = (a, b) => {
    if (isNumeric) {
      const av = parseFloat((a.cellText || "").replace(/,/g, ""));
      const bv = parseFloat((b.cellText || "").replace(/,/g, ""));
      const ax = Number.isFinite(av) ? av : Infinity;
      const bx = Number.isFinite(bv) ? bv : Infinity;
      return ax - bx;
    }
    return (a.cellText || "").localeCompare(b.cellText || "", undefined, { sensitivity: "base" });
  };
  const tagged = rows.map(row => ({
    row,
    cellText: (row.children[columnIdx]?.textContent ?? "").trim(),
  }));
  tagged.sort(cmp);
  if (nextDir === "descending") tagged.reverse();
  // Re-attach in new order — DOM appendChild moves existing nodes.
  for (const { row } of tagged) tbody.appendChild(row);
}

// ---------- Collapsible long messages ------------------------------------
// When an assistant turn renders content taller than COLLAPSE_THRESHOLD
// pixels (typically a long code block or a wide table), we cap the
// body height with a fade-out gradient and surface a "Show more"
// toggle. Keeps the scroll feed scannable; expanded state is per-
// message-element so it doesn't bleed across re-renders.
//
// Why the threshold is this high. The collapse runs at FINALIZE, never
// mid-stream (_renderStreamingMarkdown paints uncapped) — so a body over
// the threshold streams in fully and then snaps shut under a reader who
// was mid-sentence. At the original 480px (~20 lines) that fired on
// nearly every real answer, which made the toggle a "Show more" whose
// only job was to undo a limit we had imposed ourselves — the pattern
// the rail retired on purpose (see rail_history.js). The cap is kept for
// genuine extremes, where an unbounded body would swallow the whole
// viewport and bury the composer, and moved far above the height of an
// ordinary answer.
//
// Must stay equal to the `max-height` on `.msg-bubble.is-collapsible
// .msg-body` in chat.css: this constant decides WHETHER to collapse,
// that declaration decides WHERE the cut lands, and a mismatch clamps a
// body at a height it was never judged against. Pinned by
// tests/test_chat_tool_rendering_ui.py.

const COLLAPSE_THRESHOLD_PX = 2500;

function maybeMakeCollapsible(article) {
  if (!article) return;
  const body = article.querySelector(".msg-body");
  if (!body) return;
  const bubble = article.querySelector(".msg-bubble");
  if (!bubble) return;
  _collapseQueue.push({ body, bubble });
  if (_collapseQueue.length === 1) requestAnimationFrame(_flushCollapseQueue);
}

let _collapseQueue = [];

function _flushCollapseQueue() {
  const items = _collapseQueue;
  _collapseQueue = [];
  const tall = items.filter(({ body }) => body.scrollHeight > COLLAPSE_THRESHOLD_PX);
  for (const { body, bubble } of tall) {
    bubble.classList.add("is-collapsible");
    if (bubble.querySelector(".msg-toggle-collapse")) continue;

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "msg-toggle-collapse";
    toggle.textContent = "Show more";
    toggle.setAttribute("aria-expanded", "false");
    toggle.onclick = (e) => {
      e.stopPropagation();
      const expanded = bubble.classList.toggle("is-expanded");
      toggle.textContent = expanded ? "Show less" : "Show more";
      toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
    };
    body.insertAdjacentElement("afterend", toggle);
  }
}

// ---------- Code-block enhancement ---------------------------------------
// Two improvements baked into the same pass over `<pre><code>` blocks:
//
//   1. syntax highlighting via the already-vendored highlight.js — the
//      <link rel="stylesheet" href="/static/vendor/highlight.min.css">
//      in chat.html ships its CSS, and the bundled JS attaches `hljs`
//      on window. We just call `highlightElement` per block after
//      marked.parse() drops the raw HTML in.
//   2. per-block copy buttons — a tiny `.code-block-copy` ghost
//      button absolutely positioned in the top-right of each <pre>,
//      with hover-reveal so it doesn't compete with the code itself.
//
// Safe to call repeatedly: bails out if the block has already been
// processed (data-cb-enhanced attribute).

function enhanceCodeBlocks(root) {
  if (!root) return;
  for (const code of root.querySelectorAll("pre > code")) {
    const pre = code.parentElement;
    if (!pre || pre.dataset.cbEnhanced === "1") continue;
    pre.dataset.cbEnhanced = "1";
    pre.classList.add("code-block-wrap");

    if (window.hljs) {
      try { window.hljs.highlightElement(code); }
      catch (_) { /* unknown language / corrupted markup — fall through */ }
    }

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "code-block-copy";
    btn.title = "Copy code";
    btn.setAttribute("aria-label", "Copy code block");
    btn.innerHTML = _COPY_ICON_SVG;
    btn.onclick = async (e) => {
      e.stopPropagation();
      if (await copyTextToClipboard(code.innerText)) {
        btn.classList.add("is-copied");
        setTimeout(() => btn.classList.remove("is-copied"), 1400);
        showToast("Code copied", "ok");
      } else {
        showToast("Couldn't copy code", "warn");
      }
    };
    pre.appendChild(btn);
  }
}

// ---------- Smart auto-scroll --------------------------------------------
// A turn writes continuously — a token every few milliseconds, then a tool
// card, then a table — and every one of those appends asks to be brought into
// view. That is right until the reader scrolls UP, at which point following is
// the one thing they cannot out-argue: the next token puts them back at the
// floor, and a turn is unreadable while it is being written.
//
// So the stream carries an explicit verdict, `_stickToBottom`, and the
// appenders scroll only while it holds. It is deliberately NOT re-derived from
// the scroll position on every append: the position moves under the reader as
// content grows below them, so a distance-only rule cannot tell "they are
// 300px up because they scrolled there" from "they are 300px up because the
// agent just wrote 300px". Only the reader's own scrolling changes it.
//
//   scrolled UP, by any amount   → stop following. Any amount on purpose: one
//                                  wheel notch is ~100px, and the old 320px
//                                  slack zone swallowed every one of them,
//                                  which is what made scrolling up during a
//                                  turn feel broken.
//   back down to the floor       → follow again.
//
// The load-bearing detector is the DRIFT CHECK in `maybeScrollToBottom`, not
// the scroll listener. Scroll events are dispatched once per frame carrying
// the position as it is THEN — so a token that arrives in the same frame as
// the reader's wheel, and scrolls back to the floor, leaves a single event
// reporting the floor: the reader's scroll is undone and no event ever says it
// happened. (Measured against the kai-agent stub: a 150px scroll during a
// streaming answer was silently reverted, every time.) Appending below the
// viewport never moves `scrollTop`, so reading it back before we overwrite it
// is the one observation that cannot be raced — any drift from the value we
// last wrote is the reader.
//
// The `wheel` / `touchmove` handlers add nothing to that; they only make the
// button appear on the first notch instead of on the next append, because a
// gesture handler runs before the scroll it causes. Being an optimisation and
// not the contract is exactly why they must not fire on a gesture that moves
// nothing — see `gestureCanScrollTranscriptUp`.
//
// `SCROLL_STICK_PX` is what counts as "at the floor" on the way back down — a
// rounding zone for fractional scroll heights and for the last line of a turn
// that is still growing, not a place to read from.

const SCROLL_STICK_PX = 120;
/** `scrollTop` is fractional on a scaled display, so "unchanged" is a range. */
const SCROLL_DRIFT_PX = 1;

/** Does the stream follow new content? Starts true — a conversation with
 *  nothing in it has no reading position to protect. */
let _stickToBottom = true;
/** The last scroll offset we saw, so the next event yields a direction. */
let _lastScrollTop = 0;
/** The offset this file last WROTE, and the baseline the drift check measures
 *  against. -1 means we own no position (nothing written yet), which disables
 *  the check rather than reading every offset as drift. */
let _selfScrollTop = -1;
/** Where a touch started, to tell a drag down the screen (which scrolls the
 *  transcript up) from a tap or a drag the other way. */
let _touchStartY = null;

function isNearBottom(el) {
  if (!el) return true;
  return el.scrollHeight - el.scrollTop - el.clientHeight <= SCROLL_STICK_PX;
}

/** Exactly at the floor, to `SCROLL_DRIFT_PX` — the resolution an
 *  unowned `scrollTop` decrease lands on when content beneath the reader
 *  shrinks (a collapsed tool card, a withheld trailer, the finalize clamp)
 *  and the browser re-clamps the value down. A genuine scroll-up moves AWAY
 *  from the floor, never exactly onto it, which is what tells the two apart. */
function isAtFloor(el) {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= SCROLL_DRIFT_PX;
}

/** Take ownership of the container's current offset. Call after EVERY direct
 *  `scrollTop` write on it, and whenever following resumes — the drift check
 *  compares against this, and a stale baseline would read as the reader
 *  moving the moment the next token landed. */
function noteSelfScroll(el) {
  if (!el) return;
  _selfScrollTop = el.scrollTop;
  _lastScrollTop = _selfScrollTop;
}

/** Drop to the floor and keep ownership of where that put us. */
function scrollToFloor(el) {
  el.scrollTop = el.scrollHeight;
  noteSelfScroll(el);
}

/** Stop following. Synchronous by design: a gesture handler runs before the
 *  scroll it causes, so an append in the same frame already sees this. */
function stopFollowingStream() {
  if (!_stickToBottom) return;
  _stickToBottom = false;
  syncJumpToLatest();
}

/** Follow again. Sending a message is an explicit "show me what comes back",
 *  whatever the previous turn left the scroll position as; so is opening a
 *  transcript, and so is arriving back at the floor. */
function resumeFollowingStream(el) {
  _stickToBottom = true;
  noteSelfScroll(el || $("chat-messages"));
  syncJumpToLatest();
}

/** Direction and re-arming. Covers the gestures that emit no wheel or touch
 *  event of their own — dragging the scrollbar, a trackpad fling's inertia. */
function onMessagesScroll() {
  const el = $("chat-messages");
  if (!el) return;
  const top = el.scrollTop;
  const ours = Math.abs(top - _selfScrollTop) <= SCROLL_DRIFT_PX;
  if (!ours && top < _lastScrollTop - SCROLL_DRIFT_PX) {
    if (isAtFloor(el)) {
      // The browser clamped scrollTop because content under the reader
      // shrank, not because they scrolled — a scroll-up moves AWAY from the
      // floor, never exactly onto it (see isAtFloor). Adopt the new position
      // as ours instead of reading it as the reader leaving.
      noteSelfScroll(el);
    } else {
      stopFollowingStream();
    }
  } else if (isNearBottom(el)) {
    // Standing still or heading down, and back at the floor. Following resumes
    // without a click — arriving at the bottom IS the request to follow.
    resumeFollowingStream(el);
  }
  _lastScrollTop = top;
  syncJumpToLatest();
}

/** Follow the newest content — unless the reader has scrolled off it. */
let _autoScrollSuppressed = false;

function maybeScrollToBottom() {
  if (_autoScrollSuppressed) return;
  const el = $("chat-messages");
  if (!el) return;
  // The drift check. See the section comment: this, and not the scroll event,
  // is what makes a scroll during a live turn survive.
  if (_stickToBottom && _selfScrollTop >= 0 && Math.abs(el.scrollTop - _selfScrollTop) > SCROLL_DRIFT_PX) {
    if (el.scrollTop < _selfScrollTop && isAtFloor(el)) {
      // Same clamp signature as onMessagesScroll: content shrank under the
      // reader and this drift check saw it before the scroll event did (the
      // event is dispatched once per frame; this check runs synchronously on
      // the next append, which can land first). Adopt the new position.
      noteSelfScroll(el);
    } else {
      stopFollowingStream();
    }
  }
  if (!_stickToBottom) {
    // Not a failure: they are above, on purpose. What staying there costs them
    // is knowing the turn moved on, so the button says it instead.
    syncJumpToLatest();
    return;
  }
  scrollToFloor(el);
}

/** Would an UPWARD gesture on `target` actually move the transcript?
 *
 *  The fast path below is only allowed to pre-disarm following for a gesture
 *  that can. Two kinds cannot, and both used to disarm it (Devin review on
 *  #2083) — leaving a reader who is still at the floor not following, with the
 *  recovery button correctly hidden because there is nothing above them to go
 *  back from, so new tokens simply walked off the bottom of the screen:
 *
 *    - the transcript has nothing to give: already at the top, or not
 *      overflowing at all (a short thread, the first tokens of a turn);
 *    - a nested scroller eats the gesture. A tool console or a code block
 *      scrolled down consumes an upward wheel entirely; the event still
 *      bubbles here, but the transcript never moved. Chained gestures — a
 *      nested scroller already AT its own top — do move the transcript, and
 *      `scrollTop > 0` is what tells the two apart.
 *
 *  The drift check in `maybeScrollToBottom` is unaffected either way: it
 *  measures what the container actually did, so a gesture this predicate turns
 *  away is still caught by the next append if it did move the transcript. */
function gestureCanScrollTranscriptUp(el, target) {
  if (!el || el.scrollTop <= 0) return false;
  for (let n = target instanceof Element ? target : null; n && n !== el; n = n.parentElement) {
    if (n.scrollTop > 0 && n.scrollHeight - n.clientHeight > 1) {
      const overflowY = getComputedStyle(n).overflowY;
      if (overflowY === "auto" || overflowY === "scroll") return false;
    }
  }
  return true;
}

function revealWaitingCard(card) {
  const el = $("chat-messages");
  if (!el) return;
  const showCardTop = () => {
    const overflow = card.getBoundingClientRect().top - el.getBoundingClientRect().top - _messagesTopInset(el);
    if (overflow < 0) {
      el.scrollTop += overflow;
      noteSelfScroll(el);
    }
  };
  resumeFollowingStream(el);
  scrollToFloor(el);
  showCardTop();
  if (typeof globalThis.ResizeObserver === "undefined") return;
  const observer = new ResizeObserver(() => {
    if (!card.isConnected || !card.classList.contains("is-running")) {
      observer.disconnect();
      return;
    }
    if (_stickToBottom) {
      scrollToFloor(el);
      showCardTop();
    }
  });
  observer.observe(card);
}

function _messagesTopInset(el) {
  return parseFloat(getComputedStyle(el).paddingTop) || 0;
}

/** The way back. Shown only while the reader is off the floor, because that is
 *  the only state it can fix — a button that is always up is chrome. */
function syncJumpToLatest() {
  const btn = $("chat-jump-latest");
  if (!btn) return;
  const el = $("chat-messages");
  const off = !!el && !_stickToBottom && !isNearBottom(el);
  btn.hidden = !off;
}

(function wireStreamFollow() {
  const el = $("chat-messages");
  if (!el) return;
  _lastScrollTop = el.scrollTop;
  // Passive throughout: none of these call preventDefault, and saying so keeps
  // them off the critical path of the very gestures they exist to honour.
  el.addEventListener("scroll", onMessagesScroll, { passive: true });
  el.addEventListener("wheel", (e) => {
    if (e.deltaY < 0 && gestureCanScrollTranscriptUp(el, e.target)) stopFollowingStream();
  }, { passive: true });
  el.addEventListener("touchstart", (e) => {
    _touchStartY = e.touches && e.touches[0] ? e.touches[0].clientY : null;
  }, { passive: true });
  el.addEventListener("touchmove", (e) => {
    const y = e.touches && e.touches[0] ? e.touches[0].clientY : null;
    // A finger travelling DOWN the screen drags the transcript down, which
    // uncovers what is above it — that is scrolling up. 4px of slack so a tap
    // that wobbles is not a scroll.
    if (_touchStartY !== null && y !== null && y > _touchStartY + 4 &&
        gestureCanScrollTranscriptUp(el, e.target)) {
      stopFollowingStream();
    }
  }, { passive: true });
  const btn = $("chat-jump-latest");
  if (btn) {
    btn.addEventListener("click", () => {
      resumeFollowingStream(el);
      scrollToFloor(el);
      syncJumpToLatest();
      // The floor is where new content lands; hand focus to the composer so a
      // reader who came back to reply does not have to reach for it.
      if (!_composerFocusRaisesKeyboard()) $("chat-input")?.focus();
    });
  }
})();

// ---------- Turn activity: one state, two surfaces -----------------------
// The dots used to be a SUBMIT-only affordance: painted on send, removed by
// the first server frame, never rendered again. The Stop button meanwhile
// lived until a terminal frame, off twelve separate `hidden` assignments. So
// for the whole body of a multi-tool turn — which on a research question is
// the whole turn — the only thing on screen disagreeing with "this answer is
// finished" was a button down in the composer that nobody watches while they
// read (#2156). A partial answer read as final is the text people quote
// onward, so this is a correctness problem, not a comfort one.
//
// Both surfaces now DERIVE from `_turnInFlight`, whose only writer is
// `setTurnInFlight`, called where a turn starts and where one stops. They
// cannot contradict each other by construction.

let thinkingEl = null;
/** True while the in-flight turn is one a REATTACH guessed at (#1973 —
 *  openSession found `turn_in_flight` on the ticket) rather than one this tab
 *  submitted. Only such a turn may be called off by the `ready` frame's own
 *  verdict; a submit's turn must survive a `ready` that arrives before the
 *  server has even received the message. */
let _reattachGuessedTurn = false;
let _turnInFlight = false;
/** Armed on every `openSession` open, consumed by the very first `ready`/
 *  `runner_ready` frame that follows. `openSession` always reloads history
 *  from REST BEFORE the replacement socket attaches, and a turn that
 *  completes (and persists) in exactly that gap is invisible to both
 *  recovery paths: the REST snapshot already ran, and `last_seq`-based
 *  replay is deliberately dropped for every open (see the comment above
 *  `lastSeenSeqByChat.delete(chatId)`), so only a turn STILL in flight at
 *  attach time is covered — by `_seat_sink`'s unconditional turn-buffer
 *  resend, not by this flag. When the attach's own verdict (the `ready`
 *  frame's `turn_in_flight`) says nothing is running, that gap might have
 *  swallowed exactly such a turn, so the transcript is fetched once more
 *  to reconcile (`reconcileHistory`) — and redrawn only when it differs
 *  from what is on screen, since a wipe-and-rebuild of an identical
 *  transcript was a visible flicker on every open. Left alone when a turn IS
 *  running: the turn buffer already covers that case, and reloading now
 *  would wipe the streaming bubble it just started painting. */
let _historyRecheckPending = false;
/** `{ chatId, promise }` while the reconciliation reload above is actually
 *  running, else `null`. That reload isn't awaited where it's kicked off —
 *  the `ready` handler isn't async-aware of the render it might race — so
 *  without this, a submit whose own `ensureWsReady()`/attachment wait was
 *  already past the point `_historyRecheckPending` got consumed could reach
 *  its render while the reconciliation's fetch is still in flight: a
 *  reconciliation that finds the transcript changed redraws `#chat-messages`
 *  from scratch, so a bubble drawn meanwhile would be wiped — or, for an
 *  empty chat, replaced by the dashboard. `submitUserMessage` awaits this,
 *  for the SAME chat, right before drawing its bubble, so the reconciled
 *  transcript is always fully settled first — never the other way round. */
let _historyRecheckInFlight = null;
/** True from the moment `submitUserMessage` draws its (unpersisted)
 *  optimistic bubble until that submit's turn is genuinely tracked — set
 *  right before the render, cleared alongside the real `setTurnInFlight
 *  (true, ...)`. `_turnInFlight` alone arrives too late to guard the
 *  reconciliation above: the render happens before the onboarding check
 *  (a network round trip) that precedes `_turnInFlight` going true, and a
 *  `ready` landing in that gap would otherwise see `_turnInFlight` still
 *  false. Deliberately NOT armed any earlier (before `ensureWsReady`,
 *  during attachment settlement) — nothing of THIS submit is on screen yet
 *  at that point, so the reconciliation must stay free to recover a turn
 *  that finished while this chat was disconnected, which is exactly what a
 *  reconnecting submit's own `ready` is there to do. Never cleared on the
 *  onboarding-takeover return: that path's card is just as unpersisted as
 *  the bubble above it, and the one-shot reconciliation this guards has
 *  nothing left to protect against by the next open regardless. */
let _localSubmitPending = false;

/** Every `user_msg` this client has put on the wire and not yet heard back
 *  about, keyed by the submit's own `client_msg_id` (insertion order = send
 *  order): `{ chatId, text, el, afterMessageId, unsent }` — the bubble that
 *  stands for it, the id of the last persisted message this tab had on
 *  screen when it sent, and whether it is currently shown as NOT SENT.
 *
 *  TEAG-126 ("submitted prompts silently disappear"): the server answers
 *  every submit — `user_message_ack` once the row is persisted,
 *  `user_message_nack` for a refusal, an `error` frame naming it for a
 *  failure — and ONLY those answers, matched by id, take an entry out
 *  (review on #2701: a late `runner_ready`, another turn's tokens or a
 *  co-driver's frames say nothing about THIS submit, and clearing on them
 *  lost the draft when the failure came later). An entry still here when
 *  the socket is lost is settled by `_reconcilePendingSubmitsAfterReload`
 *  (asks the server what it persisted after `afterMessageId`) or, once the
 *  reconnect budget is spent, shown as not sent by
 *  `_restoreUndeliveredSubmits`: the bubble stays where the reader put it,
 *  with a Resend that keeps the ORIGINAL id — so a late landing of the
 *  original makes the resend a dropped duplicate, never a second row — and
 *  a Discard. The composer is never touched (round 6): text put back there
 *  merged with whatever the reader had typed since, and the merged send
 *  matched no restored unit, so it went out under a NEW id — the very
 *  duplicate the id was meant to prevent. */
const _pendingUndeliveredSubmits = new Map();

/** The tracker's entries for one conversation, kept in `sessionStorage` so a
 *  page refresh does not lose them (review on #2701, round 10): the
 *  next open of that conversation rehydrates them
 *  (`_rehydratePendingSubmits`) and the reconciliation that follows settles
 *  the ones whose rows landed and marks the rest "Not sent" again — under
 *  their original ids, so a Resend after the refresh still cannot land a
 *  second row. Per tab (sessionStorage), so two tabs never trade submits.
 *  Bubbles are not stored; a rehydrated entry is drawn afresh. */
const _PENDING_SUBMITS_KEY = "agnes-chat-pending:";

function _persistPendingSubmits(chatId) {
  if (!chatId) return;
  try {
    const key = `${_PENDING_SUBMITS_KEY}${chatId}`;
    const rows = _pendingSubmitsFor(chatId).map(([id, p]) => ({
      id,
      text: p.text || "",
      afterMessageId: p.afterMessageId || null,
      unsent: !!p.unsent,
      ...(p.refused ? { refused: true } : {}),
      ...(Array.isArray(p.artifacts) && p.artifacts.length ? { artifacts: p.artifacts } : {}),
      ...(p.selection && p.selection.wire ? { selection: _persistableSelection(p.selection) } : {}),
      ...(_persistableAttachments(p.attachments).length ? { attachments: _persistableAttachments(p.attachments) } : {}),
    }));
    if (rows.length) sessionStorage.setItem(key, JSON.stringify(rows));
    else sessionStorage.removeItem(key);
  } catch (_) {
    /* storage unavailable (private browsing, quota) — the tracker still works for this page's life */
  }
}

function _withoutImageData(sel) {
  if (!sel || typeof sel !== "object") return sel;
  const out = { ...sel };
  const lost = (out.image ? 1 : 0) + (Array.isArray(out.images) ? out.images.length : 0);
  delete out.image;
  delete out.images;
  if (!lost) return out;
  if (out.kind === "pick") {
    out.image_error = "failed";
  } else {
    out.image_errors = [...(Array.isArray(out.image_errors) ? out.image_errors : []), ...Array(lost).fill("failed")].slice(0, 3);
  }
  return out;
}

function _persistableSelection(selection) {
  return { ...selection, staged: _withoutImageData(selection.staged), wire: _withoutImageData(selection.wire) };
}

/** The files a row can carry across a refresh: the ones that finished
 *  uploading (a path in the workspace). */
function _persistableAttachments(items) {
  return (Array.isArray(items) ? items : [])
    .filter((a) => a && a.status === "ready" && a.path)
    .map((a) => ({ uploadName: a.uploadName, path: a.path, kind: a.kind, uploadId: a.uploadId || null, uploadChatId: a.uploadChatId || null }));
}

function _rehydratePendingSubmits(chatId) {
  if (!chatId) return;
  let rows = null;
  try {
    const raw = sessionStorage.getItem(`${_PENDING_SUBMITS_KEY}${chatId}`);
    rows = raw ? JSON.parse(raw) : null;
  } catch (_) {
    rows = null;
  }
  if (!Array.isArray(rows)) return;
  for (const r of rows) {
    if (!r || !r.id || _pendingUndeliveredSubmits.has(r.id)) continue;
    _pendingUndeliveredSubmits.set(r.id, {
      chatId,
      text: String(r.text || ""),
      el: null,
      afterMessageId: r.afterMessageId || null,
      unsent: !!r.unsent,
      ...(r.refused ? { refused: true } : {}),
      ...(Array.isArray(r.artifacts) && r.artifacts.length ? { artifacts: r.artifacts } : {}),
      ...(Array.isArray(r.attachments) && r.attachments.length ? { attachments: r.attachments.map((a) => ({ ...a, status: "ready" })) } : {}),
      ...(r.selection && typeof r.selection === "object" && r.selection.wire && r.selection.staged ? { selection: r.selection } : {}),
    });
  }
}

/** Keep drafts across the sign-in a 401 is about to force: merged into the
 *  per-conversation stash the boot block reads back once for the same
 *  `?session=` id `/login`'s `next=` round-trips to (`agnes-chat-draft:<id>`).
 *  Chronological, the order a restore uses: `lost` (submits that were on the
 *  wire before anything else) first, then what was stashed already, then
 *  `typed` (the message a 401 just refused). Stashed attachments survive;
 *  `attachments` adds the ones that finished uploading. Silent when storage
 *  is unavailable (private browsing, quota) — the draft is simply not
 *  recovered after sign-in; nothing else depends on it. */
function _stashDraftForSignIn(chatId, { lost = [], typed = "", attachments = [], artifacts = [] } = {}) {
  const key = `agnes-chat-draft:${chatId}`;
  try {
    let prior = { text: "", attachments: [], artifacts: [] };
    const raw = sessionStorage.getItem(key);
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          prior = {
            text: String(parsed.text || ""),
            attachments: Array.isArray(parsed.attachments) ? parsed.attachments : [],
            artifacts: Array.isArray(parsed.artifacts) ? parsed.artifacts : [],
          };
        } else if (typeof parsed === "string") {
          prior.text = parsed;
        }
      } catch (_) {
        prior.text = raw; // a plain-text stash from an older build
      }
    }
    const text = [...lost, prior.text, typed].filter(Boolean).join("\n\n");
    // The staged artifact chips ride too (Devin on #3021): they are refs,
    // not bytes, so they survive the navigation like the uploaded files do.
    // Written only when there are any, so the stash keeps its old shape.
    const stash = { text, attachments: [...prior.attachments, ...attachments] };
    const arts = [...prior.artifacts, ...artifacts];
    if (arts.length) stash.artifacts = arts;
    sessionStorage.setItem(key, JSON.stringify(stash));
  } catch (_) {
    /* storage unavailable — see above */
  }
}

function _pendingSubmitsFor(chatId) {
  return [..._pendingUndeliveredSubmits.entries()].filter(([, p]) => p.chatId === chatId);
}

/** Show one tracked submit as NOT SENT: its bubble (the optimistic echo, or
 *  a fresh one when a reload wiped the transcript) gets a "Not sent" row
 *  with Resend and Discard. Idempotent — a bubble already marked is left
 *  alone. The entry stays in the tracker, flagged, so a later
 *  reconciliation can still find that its row landed after all. A submit
 *  with neither text nor a bubble (an attachment-only prompt whose chips
 *  died with the transcript) has nothing left to resend and is dropped. */
function _markUnsent(id, p) {
  if (!(p.el && p.el.isConnected)) {
    // Nothing to show and nothing to resend — unless the submit carried
    // artifact chips, which are a message on their own ("read this").
    if (!p.text && !(Array.isArray(p.artifacts) && p.artifacts.length)) {
      _pendingUndeliveredSubmits.delete(id);
      _persistPendingSubmits(p.chatId);
      return;
    }
    renderMessage({ role: "user", content: p.text, attached_artifacts: p.artifacts || [] });
    p.el = [...$("chat-messages").querySelectorAll(".msg.msg-user")].pop() || null;
  }
  p.unsent = true;
  _persistPendingSubmits(p.chatId);
  const el = p.el;
  if (!el || el.querySelector(".msg-unsent")) return;
  el.classList.add("is-unsent");
  const row = document.createElement("div");
  row.className = "msg-unsent";
  const label = document.createElement("span");
  label.className = "msg-unsent__label";
  label.textContent = "Not sent";
  const resend = document.createElement("button");
  resend.type = "button";
  resend.className = "btn btn-primary btn-sm msg-unsent__resend";
  // A submit the server REFUSED for its artifacts is not resent as it is —
  // the same unreadable reference would only be refused again — it is
  // restored into the composer, chips and all, to be edited and sent anew
  // (`_takeBackRefusedArtifacts`).
  resend.textContent = p.refused ? "Restore" : "Resend";
  resend.addEventListener("click", () => {
    // Disabled at once: the send takes an await or two, and a double-click
    // is faster than that.
    resend.disabled = true;
    if (p.refused) {
      // A Restore that could not go through (the chips or files would not
      // fit beside the staged ones) leaves the row, and the button, in play.
      if (!_restoreRefusedSubmit(id)) resend.disabled = false;
    } else {
      void _resendUnsentSubmit(id);
    }
  });
  const discard = document.createElement("button");
  discard.type = "button";
  discard.className = "btn btn-sm msg-unsent__discard";
  discard.textContent = "Discard";
  discard.addEventListener("click", () => _discardUnsentSubmit(id));
  row.append(label, resend, discard);
  (el.querySelector(".msg-bubble") || el).appendChild(row);
}

function _unmarkUnsent(p) {
  p.unsent = false;
  _persistPendingSubmits(p.chatId);
  if (!p.el) return;
  p.el.classList.remove("is-unsent");
  const row = p.el.querySelector(".msg-unsent");
  if (row) row.remove();
}

/** This reader's own user rows persisted after `afterId` — what the
 *  reconciliation and the post-wipe redraw both judge tracked submits by.
 *  Throws what `api()` throws (the reconciliation reads the status). */
function _ownRowsAfter(chatId, afterId) {
  const qs = afterId ? `?after_id=${encodeURIComponent(afterId)}` : "";
  return api(`/api/chat/sessions/${encodeURIComponent(chatId)}/messages${qs}`);
}

/** Settle the tracked submits `entries` against `rows`: an entry whose row
 *  is among them is done (dropped from the tracker; a not-sent bubble it
 *  still had comes down, the row itself is what the transcript shows).
 *
 *  Only this reader's own rows can be this tab's submits: a co-driver's
 *  identical prompt must not settle them (review on #2701). A row
 *  with no sender (an older server) is taken at face value. Exact where
 *  the server kept the submit id (`client_msg_id`, migration 0133): a row
 *  naming THIS id is this submit whatever its text, and a row naming
 *  another id is another tab's whatever its text — two tabs of one reader
 *  sending the same words used to settle each other's loss (round 6).
 *  Text, in send order, judges only the rows that carry no id: an older
 *  server's, or the frozen DuckDB backend's. */
function _settleSubmitsAgainstRows(entries, rows) {
  const mine = (m) => !m.sender_email || !currentUserEmail || m.sender_email === currentUserEmail;
  const own = rows.filter((m) => m && m.role === "user" && mine(m));
  const byId = new Map(own.filter((m) => m.client_msg_id).map((m) => [m.client_msg_id, m]));
  const unnamed = own.filter((m) => !m.client_msg_id);
  let cursor = 0;
  for (const [id, p] of entries) {
    let row = byId.get(id) || null;
    if (!row) {
      const at = unnamed.findIndex((m, i) => i >= cursor && (m.content || "") === p.text);
      if (at >= 0) {
        cursor = at + 1;
        row = unnamed[at];
      }
    }
    if (!row) continue;
    _pendingUndeliveredSubmits.delete(id);
    _persistPendingSubmits(p.chatId);
    _showLandedRow(p, row);
  }
}

/** The row a settled submit landed as must be on screen before its bubble
 *  can go: the transcript was drawn from an EARLIER snapshot than the
 *  lookup that found the row, and a row persisted between the two is in
 *  neither the transcript nor any frame (no frame draws a user row) —
 *  dropping the bubble made the message vanish until the next reload
 *  (review on #2701, round 8). Where the optimistic bubble is still
 *  on screen it becomes the row's representation (unmarked, stamped with
 *  the row id so a later draw of the same row is the duplicate
 *  `renderMessage` already skips); otherwise the row is drawn where the
 *  lookup put it, at the end. A row the transcript already shows changes
 *  nothing, except that a leftover bubble for it comes down. */
function _showLandedRow(p, row) {
  const onScreen = row.id ? $("chat-messages").querySelector(`[data-message-id="${_attrValue(row.id)}"]`) : null;
  if (onScreen) {
    if (p.el && p.el.isConnected && p.el !== onScreen) p.el.remove();
    return;
  }
  if (p.el && p.el.isConnected) {
    _unmarkUnsent(p);
    if (row.id) p.el.dataset.messageId = row.id;
    return;
  }
  renderMessage(row);
}

/** Draw the not-sent rows again after something wiped the transcript (a
 *  `full_refresh` reload) — but first ask the server whether any of them
 *  landed after all: an original the client had given up on can still
 *  commit, and the reload then shows its row, so a stale "Not sent" bubble
 *  under that row would be a duplicate (review on #2701, round 7).
 *  Only the submits already waiting on the reader: one still in flight is
 *  never given up on by a refresh. A failed lookup redraws them all — a
 *  bubble the reader can discard beats a submit that vanished. */
async function _redrawUnsentSubmits(chatId) {
  if (chatId !== currentChatId) return;
  const entries = _pendingSubmitsFor(chatId).filter(([, p]) => p.unsent);
  if (!entries.length) return;
  let rows = null;
  try {
    rows = await _ownRowsAfter(chatId, entries[0][1].afterMessageId);
  } catch (_) {
    rows = null;
  }
  if (chatId !== currentChatId) return;
  if (Array.isArray(rows)) _settleSubmitsAgainstRows(entries, rows);
  for (const [id, p] of entries) if (_pendingUndeliveredSubmits.get(id) === p) _markUnsent(id, p);
}

/** Send a not-sent submit again under its ORIGINAL id, so a server that
 *  persisted the original after this tab gave up on it drops the resend as
 *  the duplicate it is. The bubble is handed to the send as its echo; the
 *  composer, and whatever the reader has typed into it, is left alone. A
 *  send that never left (no socket, a refused ticket) goes back to not
 *  sent: `submitUserMessage` replaces the entry only after `ws.send`, so
 *  the same object still in the tracker means nothing went out. */
async function _resendUnsentSubmit(id) {
  const p = _pendingUndeliveredSubmits.get(id);
  if (!p || !p.unsent || p.chatId !== currentChatId) return;
  if (p.refused) {
    // Refused for its artifacts: back into the composer, not onto the wire.
    _restoreRefusedSubmit(id);
    return;
  }
  _unmarkUnsent(p);
  if (Array.isArray(p.artifacts) && p.artifacts.length) _resendArtifacts.set(id, p.artifacts);
  if (Array.isArray(p.attachments) && p.attachments.length) _resendAttachments.set(id, p.attachments);
  if (p.selection) _resendSelections.set(id, p.selection);
  await submitUserMessage(p.text, { echo: false, submitId: id, el: p.el, keepComposer: true });
  if (_pendingUndeliveredSubmits.get(id) === p) _markUnsent(id, p);
}

function _discardUnsentSubmit(id) {
  const p = _pendingUndeliveredSubmits.get(id);
  if (!p || !p.unsent) return;
  _pendingUndeliveredSubmits.delete(id);
  _persistPendingSubmits(p.chatId);
  if (p.el && p.el.isConnected) p.el.remove();
}

/** Give up waiting on submits and show them as not sent, saying so once
 *  (for the ones not already shown that way). `only` narrows it to one
 *  submit (an error frame that names it) or to the ids a reconciliation
 *  snapshotted; `note: false` is for the caller that renders the server's
 *  own sentence instead. Only into the conversation on screen: entries for
 *  another chat keep waiting for that chat's next open, which reconciles
 *  them. */
function _restoreUndeliveredSubmits(chatId, { note = true, only = null } = {}) {
  if (chatId !== currentChatId) return;
  const wanted = only == null ? null : new Set(Array.isArray(only) ? only : [only]);
  const entries = _pendingSubmitsFor(chatId).filter(([id]) => !wanted || wanted.has(id));
  if (!entries.length) return;
  const fresh = entries.filter(([, p]) => !p.unsent).length;
  for (const [id, p] of entries) _markUnsent(id, p);
  if (note && fresh) renderSystemNote(SAY.undeliveredSubmit, "warn");
}

/** Forget a submit the server answered without a resend being wanted: an
 *  ack (persisted), a nack (refused — its note is already on screen), a
 *  persisted-but-undelivered failure (the bubble stays; a resend would land
 *  a second copy). Without an id — an older server — every submit of the
 *  chat still IN FLIGHT is taken as answered; one shown as not sent is
 *  waiting on the reader, not on the server. */
function _stampSubmittedMessage(frame) {
  const p = frame && frame.client_msg_id ? _pendingUndeliveredSubmits.get(frame.client_msg_id) : null;
  if (p && p.el && p.el.dataset && frame.message_id && !p.el.dataset.messageId) {
    p.el.dataset.messageId = String(frame.message_id);
  }
}

function _settlePendingSubmit(chatId, clientMsgId) {
  if (clientMsgId) {
    const p = _pendingUndeliveredSubmits.get(clientMsgId);
    // A refused submit KEPT for its Restore (`_takeBackRefusedArtifacts`)
    // is the reader's to settle; the nack that follows the error frame is
    // not news about it.
    if (p && p.refused) return;
    _pendingUndeliveredSubmits.delete(clientMsgId);
    _persistPendingSubmits(p ? p.chatId : chatId);
    return;
  }
  for (const [id, p] of _pendingSubmitsFor(chatId)) if (!p.unsent) _pendingUndeliveredSubmits.delete(id);
  _persistPendingSubmits(chatId);
}

function _handleUserMessageNack(frame) {
  const p = frame && frame.client_msg_id ? _pendingUndeliveredSubmits.get(frame.client_msg_id) : null;
  if (p && !p.refused && p.selection && window.ArtifactDock && window.ArtifactDock.isSelectionRefusal(frame.reason)) {
    _takeBackRefusedArtifacts(currentChatId, frame.client_msg_id);
    renderSystemNote(window.ArtifactDock.selectionRefusalCopy(frame.reason), "warn");
    return;
  }
  if (frame && frame.reason === "agent_access") {
    renderSystemNote("You no longer have access to this agent, so it cannot answer here.", "warn");
  }
  if (frame && frame.reason === "topic_closed") {
    if (_openTopic) _openTopic = { ..._openTopic, closed_at: _openTopic.closed_at || new Date().toISOString() };
    _paintTopicBanner(true);
  }
  _settlePendingSubmit(currentChatId, frame && frame.client_msg_id);
}

/** Gap A (TEAG-126): after a reconnect — or any open of a chat with
 *  outstanding submits — ask the server what it persisted after the last
 *  message this tab had seen when the oldest of them was sent. The bounded
 *  history page cannot answer that past 500 rows, and text equality alone
 *  mistakes an older identical prompt ("continue") for this one (Devin
 *  Review on #2701). Submits found among those rows, in order, are done;
 *  the rest come back. A failed lookup restores everything: a resend the
 *  reader controls beats a silent loss. */
async function _reconcilePendingSubmitsAfterReload(chatId) {
  const entries = _pendingSubmitsFor(chatId);
  if (!entries.length) return;
  let rows = null;
  let signedOut = false;
  try {
    rows = await _ownRowsAfter(chatId, entries[0][1].afterMessageId);
  } catch (err) {
    rows = null;
    // An expired sign-in answers this lookup and the ticket fetch beside it
    // alike, and the ticket's `handleExpiredSession` is a full navigation to
    // /login a beat from now, which the in-memory restore below does not
    // survive: stash the texts for the boot after sign-in first, and treat
    // the 401 here the same way in case this lookup was the one to see it
    // (review on #2701, round 5).
    if (err && err.status === 401) {
      signedOut = true;
      _stashDraftForSignIn(chatId, { lost: entries.map(([, p]) => p.text).filter(Boolean) });
      handleExpiredSession(err);
    }
  }
  // The reader may have opened another conversation while the lookup was
  // out: settling draws into the transcript on screen, so it must be THIS
  // chat's — the entries keep waiting for this chat's next open otherwise
  // (review on #2701, round 10).
  if (chatId !== currentChatId) return;
  if (Array.isArray(rows)) _settleSubmitsAgainstRows(entries, rows);
  // Only the entries this run snapshotted: a submit sent while the lookup
  // was in flight is the new socket's business, and its ack is still coming.
  // Silently on the way out to sign-in: the stash carries the text, and the
  // expiry sentence is already on the status line.
  _restoreUndeliveredSubmits(chatId, { only: entries.map(([id]) => id), note: !signedOut });
}

/** The turn's running/stopped state, and the ONLY writer of it.
 *
 *  `immediate` skips the settle delay on the way up: a submit has to
 *  acknowledge the keypress on the same tick, and so does a reattach that
 *  already knows a turn is running. Taking the signal down is never delayed.
 */
function setTurnInFlight(on, { immediate = false } = {}) {
  _turnInFlight = !!on;
  const cancelBtn = $("cancel-btn");
  if (cancelBtn) cancelBtn.hidden = !_turnInFlight;
  // A turn that has stopped is no longer a turn a reattach is guessing about
  // (#1973). This reset lived in `clearThinkingPlaceholder`, which is exactly
  // where it stopped being correct once the placeholder became a thing that
  // comes and goes many times inside one live turn: clearing the flag on any
  // of those would let a late `ready` frame call off a running turn.
  if (!_turnInFlight) _reattachGuessedTurn = false;
  if (!_turnInFlight) clearActivityHint();
  if (!_turnInFlight && typeof _voiceRefresh !== "undefined") _voiceRefresh.onTurnEnd();
  syncActivityIndicator({ immediate });
  // Complaint 2 on #2156: the indicator at the foot of the transcript is
  // invisible to the one reader who most needs it — whoever scrolled up to
  // read the partial answer. The way back is already on their screen, so it
  // carries a pulse for as long as the turn runs. Marked here rather than in
  // `syncJumpToLatest`, which stays a pure function of scroll position: the
  // class rides the element whether or not the button is currently shown, so
  // scrolling up mid-turn reveals a button already carrying it.
  const jumpBtn = $("chat-jump-latest");
  if (jumpBtn) jumpBtn.classList.toggle("is-working", _turnInFlight);
  _syncThreadAgentState();
}

//: How long the transcript may sit still before it owes the reader a signal.
//: Most of the gaps this bridges are short — a settled tool result to the
//: next token is often tens of ms — and painting a bubble into the foot of
//: the transcript for that long is a flicker that also nudges the scroll.
//: Long enough to swallow those hops, short enough that a reader waiting on a
//: thinking agent is never the one waiting on this.
const _ACTIVITY_SETTLE_MS = 400;
let _activitySettleTimer = null;

/** Is something OTHER than the dots already telling the reader the turn is
 *  moving — or that it is waiting on them?
 *
 *  Ordered cheapest-first on purpose: a `token` frame arrives many times a
 *  second and must settle on the first term without touching the DOM.
 */
function _turnShowsItsOwnActivity() {
  if (currentAssistantArticle) return true;     // its own caret, or "Finishing…"
  if (inFlightToolCalls.size > 0) return true;  // a card animating in place
  // An open approval or question card is the turn waiting on THIS READER,
  // which must never be dressed up as the agent making progress. Read off the
  // DOM rather than pendingApprovalFrames/pendingQuestionFrames: a turn that
  // died with a card still open leaves those maps holding an entry nobody will
  // ever resolve, and would suppress the indicator for every later turn in the
  // conversation. The class is on the card actually on screen, so this
  // self-heals where the maps do not.
  if (_islandQuestionIds.size > 0 || _islandApprovalIds.size > 0) return true;
  return !!document.querySelector(".cloud-chat-approval.is-running, .cloud-chat-question.is-running");
}

/** Re-derive the activity indicator from the turn state.
 *
 *  Idempotent, and cheap enough to call after every frame — which is how it
 *  is driven (see the tail of `handleFrame`), so no state transition can
 *  leave the screen claiming the turn ended when it has not, or the reverse.
 */
function syncActivityIndicator({ immediate = false } = {}) {
  if (_activitySettleTimer) {
    clearTimeout(_activitySettleTimer);
    _activitySettleTimer = null;
  }
  if (!_turnInFlight || _turnShowsItsOwnActivity()) {
    clearThinkingPlaceholder();
    return;
  }
  if (immediate) {
    showThinkingPlaceholder();
    return;
  }
  _activitySettleTimer = setTimeout(() => {
    _activitySettleTimer = null;
    // Re-ask rather than trust the reading that armed the timer: 400 ms is
    // long enough for the very frame that makes this wrong to have landed.
    if (_turnInFlight && !_turnShowsItsOwnActivity()) showThinkingPlaceholder();
  }, _ACTIVITY_SETTLE_MS);
}

function showThinkingPlaceholder() {
  if (thinkingEl) return;
  thinkingEl = createMessageShell({ role: "assistant" });
  thinkingEl.classList.add("is-thinking");
  const body = thinkingEl.querySelector(".msg-body");
  body.innerHTML =
    '<span class="msg-thinking-dot"></span>' +
    '<span class="msg-thinking-dot"></span>' +
    '<span class="msg-thinking-dot"></span>' +
    '<span class="msg-thinking-label"></span>';
  $("chat-messages").appendChild(thinkingEl);
  _syncThinkingLabel();
  maybeScrollToBottom();
}

function clearThinkingPlaceholder() {
  if (!thinkingEl) return;
  thinkingEl.remove();
  thinkingEl = null;
}


let _activityHint = null;

function _becomesAToolCard(tool) {
  return tool !== "AskUserQuestion" && !_isPreviewTool(tool);
}

const _ACTIVITY_LABELS = {
  starting: () => "Getting the agent ready…",
  thinking: () => "Thinking…",
  tool_input: (tool) => `${_toolLabel(tool, null)}…`,
  compacting: () => "Compacting the conversation…",
};

function noteActivityHint(frame) {
  const kind = frame && Object.hasOwn(_ACTIVITY_LABELS, frame.kind) ? frame.kind : null;
  const tool = frame && typeof frame.tool === "string" ? frame.tool : "";
  const announced = kind === "tool_input" ? Boolean(tool) && _becomesAToolCard(tool) : kind !== null;
  _activityHint = announced ? { kind, tool } : null;
  _syncThinkingLabel();
}

function clearActivityHint() {
  if (_activityHint === null) return;
  _activityHint = null;
  _syncThinkingLabel();
}

function _activityLabel() {
  return _activityHint ? _ACTIVITY_LABELS[_activityHint.kind](_activityHint.tool) : "Thinking…";
}

function _syncThinkingLabel() {
  if (!thinkingEl) return;
  const label = thinkingEl.querySelector(".msg-thinking-label");
  if (label) label.textContent = _activityLabel();
  _paintMessageAvatars();
}

// Streaming state — captured per turn so finalize knows what to
// re-render and what raw text to hand the copy button.
// `currentAssistantText` holds the CURRENT SEGMENT only: a tool/approval/
// question block seals the streaming bubble (#1504 — the transcript must
// keep the frame order, text → block → text, instead of one pre-block
// bubble swallowing everything), and the sealed segments accumulate in
// `_turnSealedText` so finalize can subtract what is already on screen.
let currentAssistantArticle = null;
let currentAssistantBody = null;
let currentAssistantText = "";
let _turnSealedText = "";
let _turnSealedArticles = [];

// ---------- Streaming markdown ---------------------------------------------
// Tokens used to append as plain textContent, so the reader watched raw
// `**bold**` and `|table|` source until turn end. Now the accumulated text is
// re-rendered through renderAnswerMarkdown at most once per _STREAM_RENDER_MS.
// Cheap by construction: marked on a few KB of text; the heavy enhancement
// passes (highlight.js, mermaid, sort, copy buttons) still run only at
// finalize, on the final content.
const _STREAM_RENDER_MS = 150;
let _streamRenderTimer = null;
let _streamLastRender = 0;

/** What of the accumulated text is safe to paint mid-stream. A trailing fence
 *  that is still open is hidden while (a) its language id is still being
 *  typed (no newline yet), or (b) the id is a prefix of a wire trailer
 *  (`sources` / `next_actions`) — those are lifted out at finalize and must
 *  never flash on screen. An open fence with a real language and a body keeps
 *  rendering: marked shows it as a growing code block, which is the desired
 *  behavior for streaming code. */
function _streamingSafeText(text) {
  const t = text || "";
  // Walk the ``` delimiters from the START, pairing openers with closers —
  // fence parity. Reading only the LAST ``` mistook a trailer's just-arrived
  // CLOSING fence for a fresh opener: the chop at that point handed the
  // renderer an UNTERMINATED trailer, which the strip helpers deliberately
  // keep (an unterminated opener is not a block), so the wire format flashed
  // on screen until the next repaint. With parity, a closed trailer passes
  // through whole and renderAnswerMarkdown strips the complete block; an
  // OPEN trailer is withheld from its own opener.
  let i = 0;
  let openAt = -1; // index of the currently-open fence's ```; -1 = none open
  let openLang = null; // its language id; null = id still streaming (no newline yet)
  for (;;) {
    const f = t.indexOf("```", i);
    if (f === -1) break;
    if (openAt === -1) {
      openAt = f;
      const nl = t.indexOf("\n", f + 3);
      openLang = nl === -1 ? null : t.slice(f + 3, nl).trim().toLowerCase();
    } else {
      openAt = -1;
      openLang = null;
    }
    i = f + 3;
  }
  if (openAt === -1) return _withholdOpenTableHead(t); // every fence is closed
  if (openLang === null) return _withholdOpenTableHead(t.slice(0, openAt)); // language id still streaming
  if (openLang && ("sources".startsWith(openLang) || "next_actions".startsWith(openLang))) {
    return _withholdOpenTableHead(t.slice(0, openAt));
  }
  // An open code fence with a language and a body: the trailing lines are
  // CODE, so a pipe there is not a table head — nothing to withhold.
  return t;
}

/** A line that can only be a GFM table row: it opens with a pipe. GFM also
 *  accepts a header without a leading pipe, and a table nested in a
 *  blockquote or list item (`> | a |`, `- | a |`); models rarely write either,
 *  and a false negative here costs a brief raw-pipes flash, nothing more. */
const _TABLE_ROW_RE = /^ {0,3}\|/;
/** The other direction — prose that happens to open with a pipe — would be
 *  hidden until its newline. A header row's FIRST cell is never this long, so
 *  a lone pipe line that has run this far without a second pipe is released
 *  as prose; the worst case is that many characters withheld, not a line. */
const _TABLE_HEAD_FIRST_CELL_MAX = 80;
/** A delimiter row that may still be streaming: pipes, dashes, colons and
 *  spaces only — `|`, `|-`, `|---|:--`, and the empty string right after the
 *  header's newline all match; a data row (`| Acme |`) does not. */
const _TABLE_DELIMITER_PARTIAL_RE = /^ {0,3}\|?[ :|-]*$/;

/** Hold back a table head that marked cannot render as a table yet
 *  (TCRD-288). A GFM table exists only once its delimiter row carries one
 *  cell per header cell; until then marked emits the header line — and then
 *  the growing delimiter row — as a paragraph of raw `| Client | Sponsor |`
 *  pipes, which is what the reader saw for every table while it streamed.
 *  Two shapes are withheld, both at the very end of the text:
 *
 *    - a lone pipe line with no table row above it — a header waiting for
 *      its delimiter;
 *    - that header plus a second line that is still a delimiter in progress.
 *
 *  The newline that ends the delimiter row releases both: from there marked
 *  renders a table, and every later token lands in a cell. A data row is
 *  never withheld (it has table rows above it), so a table already on screen
 *  keeps growing row by row. */
function _withholdOpenTableHead(text) {
  const t = text || "";
  const lastNl = t.lastIndexOf("\n");
  const last = t.slice(lastNl + 1);
  const prevNl = lastNl === -1 ? -1 : t.lastIndexOf("\n", lastNl - 1);
  const prev = lastNl === -1 ? null : t.slice(prevNl + 1, lastNl);
  const prevIsRow = prev !== null && _TABLE_ROW_RE.test(prev);
  if (_TABLE_ROW_RE.test(last) && !prevIsRow) {
    const firstPipe = last.indexOf("|");
    const secondPipe = last.indexOf("|", firstPipe + 1);
    if (secondPipe === -1 && last.length > _TABLE_HEAD_FIRST_CELL_MAX) return t; // prose, not a head
    return t.slice(0, lastNl + 1); // header candidate, no delimiter yet
  }
  if (prevIsRow && _TABLE_DELIMITER_PARTIAL_RE.test(last)) {
    const prev2Nl = prevNl === -1 ? -1 : t.lastIndexOf("\n", prevNl - 1);
    const prev2 = prevNl === -1 ? null : t.slice(prev2Nl + 1, prevNl);
    if (prev2 === null || !_TABLE_ROW_RE.test(prev2)) {
      return t.slice(0, prevNl + 1); // header + delimiter still streaming
    }
  }
  return t;
}

// ---------- Block sealing ------------------------------------------------------
// Re-rendering the WHOLE accumulated text every tick made a long answer cost
// O(n²) parse work and rebuilt every node of the bubble ~7×/s for its entire
// stream (#2951). A markdown block that has closed cannot change any more —
// block structure ends at a blank line outside a fence — so closed blocks are
// parsed and painted ONCE and kept; each tick re-parses only the open tail
// and replaces only the tail's nodes. web/gates/chat-stream.spec.ts is the
// ratchet on both counts. Finalize still repaints the whole answer from the
// server's content, so a boundary this splitter gets wrong (a reference-style
// link defined below the block that uses it, a raw <pre> spanning blank
// lines) shows for the stream only, never in the finished bubble.
//
// The cache is keyed on the body ELEMENT: every path that opens a fresh
// bubble makes a new one, so a stale entry can never describe the wrong
// bubble; the full repaints (flush, finalize) drop the key explicitly.
let _sealBody = null; // the .msg-body the two counters below describe
let _sealedLen = 0; // chars of the visible text painted as sealed blocks
let _sealedNodes = 0; // leading childNodes of _sealBody that ARE those blocks

/** Server-stamped kill switch (`features.chat_stream_block_sealing`), read
 *  per paint so the page needs no reload to honour a flip on next stream. */
function _streamSealingEnabled() {
  return document.body.dataset.streamBlockSealing !== "0";
}

/** A fence delimiter line as marked reads it: up to three spaces, then a run
 *  of three or more backticks or tildes at the START of the line. Not the
 *  anywhere-in-text ``` that _streamingSafeText pairs — that one guards the
 *  wire trailers and errs towards withholding; this one must match marked,
 *  or a blank line inside a code block would seal half of it. */
const _FENCE_LINE_RE = /^ {0,3}(`{3,}|~{3,})/;
/** A list-item marker at up to three spaces of indentation, as marked
 *  reads one: a bullet or a `1.`/`1)` ordinal, then a space or the line end. */
const _LIST_MARKER_RE = /^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:\s|$)/;
/** A line that CONTINUES the block above a blank line whatever that block
 *  is: indented to column four (indented code, or content of a nested item).
 *  A tab reaches the next multiple of four, so up to three spaces then a tab
 *  is as deep as four spaces — marked expands it that way. */
const _INDENTED_RE = /^(?: {4}| {0,3}\t)/;
/** A line that continues a LIST above a blank line: one to three spaces, or
 *  another marker. Only non-blank lines reach this test, so "one to three
 *  spaces" is enough: whatever follows them — text, a tab, a marker — the
 *  line sits inside the item.
 *
 *  A list item's next paragraph continues at the item's content column —
 *  two spaces under `- `, three under `1. ` — so what counts as "indented
 *  enough" depends on the open list, which this splitter does not track. It
 *  does not have to: the two errors are not symmetric. Reading an indented
 *  line as a continuation when it was a fresh paragraph only DEFERS the seal
 *  to the next boundary (the sealed chunk is parsed whole, as the full render
 *  parses it). Reading a continuation as a fresh block seals the list without
 *  it and paints the item's paragraph OUTSIDE its list for the rest of the
 *  stream (review on #2951). A marker is the next item of a loose list —
 *  splitting there would restart the numbering and drop the `loose` spacing.
 *
 *  Only while a list IS open, though: a one-to-three-space line under plain
 *  prose is a fresh paragraph, and reading it as a continuation would hold
 *  the whole answer open — an answer written entirely as indented paragraphs
 *  would never seal at all (review on #2999). */
const _CONTINUES_LIST_RE = /^(?: {1,3}|(?:[-*+]|\d{1,9}[.)])(?:\s|$))/;

/** The furthest offset in `text` at or after `from` where every block before
 *  it is closed: the end of a blank line outside a fence whose next non-blank
 *  line opens a fresh block. `from` is always a line start (a previous cut
 *  or 0). The last line is never classified — it is still streaming. */
function _lastSealableBoundary(text, from) {
  let cut = from;
  let pos = from;
  let fence = null; // the opener's delimiter run while inside a fence
  let pendingBlank = -1; // end offset of the latest blank line, awaiting its next line
  let listOpen = false; // a marker line has been seen since the last cut
  while (pos < text.length) {
    const nl = text.indexOf("\n", pos);
    if (nl === -1) break;
    const line = text.slice(pos, nl);
    pos = nl + 1;
    if (fence) {
      const m = _FENCE_LINE_RE.exec(line);
      if (m && m[1][0] === fence[0] && m[1].length >= fence.length && !line.slice(m[0].length).trim()) {
        fence = null;
      }
      continue;
    }
    const opener = _FENCE_LINE_RE.exec(line);
    if (opener) {
      fence = opener[1];
      if (pendingBlank !== -1) {
        cut = pendingBlank; // a fence opens a new block
        listOpen = false;
      }
      pendingBlank = -1;
    } else if (!line.trim()) {
      pendingBlank = pos; // consecutive blanks: the cut moves to after the last
    } else {
      if (pendingBlank !== -1 && !_INDENTED_RE.test(line) && !(listOpen && _CONTINUES_LIST_RE.test(line))) {
        cut = pendingBlank;
        listOpen = false;
      }
      pendingBlank = -1;
      if (_LIST_MARKER_RE.test(line)) listOpen = true;
    }
  }
  return cut;
}

/** Render `markdown` through the one sanitizing path and append its nodes.
 *  A detached <div> rather than a <template>: enhanceTables wraps each table
 *  in a scroll container via parentElement, which a fragment's children lack. */
function _appendRenderedBlocks(body, markdown) {
  if (!markdown) return;
  const box = document.createElement("div");
  box.innerHTML = renderAnswerMarkdown(markdown);
  // Tables are part of the answer's SHAPE, not a finishing touch: marked's
  // bare <table> has no border, no padding and a centered bold header, so
  // until finalize a streamed table looked like a different widget from
  // the one the turn ends with (TCRD-288). The pass is cheap — a wrap, a
  // class, a click handler per header cell — and idempotent; the heavy
  // passes (highlight.js, mermaid) still wait for the final content. A sort
  // or a horizontal scroll made while a table is still growing lasts until
  // the next tick — the table settles at finalize, which is when those are
  // worth doing anyway.
  enhanceTables(box);
  body.append(...box.childNodes);
}

/** Paint `visible` into `body`: sealed blocks stay, the open tail is redrawn. */
function _paintStreamingBody(body, visible) {
  if (!_streamSealingEnabled()) {
    _sealBody = null;
    body.innerHTML = renderAnswerMarkdown(visible);
    enhanceTables(body);
    return;
  }
  // `visible` is a prefix of the append-only accumulated text, so a sealed
  // prefix is stable — unless the safe-text guard withheld MORE than last tick
  // (it withholds at most the trailing partial block, which is never sealed;
  // the check is a belt for a future guard that holds back more).
  if (_sealBody !== body || visible.length < _sealedLen) {
    _sealBody = body;
    _sealedLen = 0;
    _sealedNodes = 0;
    body.replaceChildren();
  }
  while (body.childNodes.length > _sealedNodes) body.lastChild.remove();
  const cut = _lastSealableBoundary(visible, _sealedLen);
  if (cut > _sealedLen) {
    _appendRenderedBlocks(body, visible.slice(_sealedLen, cut));
    _sealedLen = cut;
    _sealedNodes = body.childNodes.length;
  }
  _appendRenderedBlocks(body, visible.slice(_sealedLen));
}

function _scheduleStreamRender() {
  const now = performance.now();
  const since = now - _streamLastRender;
  if (since >= _STREAM_RENDER_MS) {
    _renderStreamingMarkdown();
    return;
  }
  if (_streamRenderTimer) return;
  _streamRenderTimer = setTimeout(_renderStreamingMarkdown, _STREAM_RENDER_MS - since);
}

function _renderStreamingMarkdown() {
  if (_streamRenderTimer) {
    clearTimeout(_streamRenderTimer);
    _streamRenderTimer = null;
  }
  _streamLastRender = performance.now();
  if (!currentAssistantBody) return; // finalized (or never started) — nothing to paint
  const visible = _streamingSafeText(currentAssistantText);
  if (currentAssistantArticle) {
    currentAssistantArticle.classList.toggle("is-trailing", _inWithheldTrailer(currentAssistantText));
  }
  try {
    _paintStreamingBody(currentAssistantBody, visible);
  } catch (_e) {
    _sealBody = null;
    currentAssistantBody.textContent = visible;
  }
  // The first tick that paints readable answer text ends the submit's wait —
  // not the token frame's arrival, which can sit behind the throttle or a
  // withheld trailer. Bound to the socket the submit went down, so a paint
  // from a conversation switched to meanwhile is never taken for it.
  _journeyMark("chat_first_token", ws, _answerDisplayText(visible));
  // The chips do not have to wait for the turn to end. The trailer streams
  // inside THIS answer, so the moment its closing fence arrives the buttons
  // are already knowable — and what sits between that moment and the
  // `assistant_message` frame is the entire turn close: whatever the model
  // still has to write, the SDK's ResultMessage, the manager's persist and
  // fan-out. That was seconds of a blinking caret with nothing to show for
  // it. Drawing here is what the kai-agent turn engine's own client does:
  // it reads next_actions off the streaming message, not off a finished one.
  //
  // Idempotent by construction: renderNextActions clears the existing row
  // before it draws, and finalize renders the identical row from the
  // server's content — so a repaint, a seal, and the final frame all
  // converge on one row. Guarded on a non-empty list so a paint mid-trailer
  // (nothing parseable yet) never clears a row that is already up.
  const streamedActions = extractNextActions(currentAssistantText).actions;
  if (streamedActions.length) {
    renderNextActions(currentAssistantBody.closest(".msg-bubble"), streamedActions, true);
  }
  maybeScrollToBottom();
}

/** Repaint the streaming bubble with the FULL accumulated text. The live
 *  painter withholds a trailing half-fence (_streamingSafeText); that is only
 *  correct while more of the stream is coming, and a half-open fence shown
 *  raw is honest about where the turn died. The turn-stopping frames
 *  (cancelled / confirmation_required / error) may be the turn's last word —
 *  a trailing assistant_message is common (graceful interrupt, the watchdog's
 *  partial-save emits error THEN the partial assistant_message, the budget
 *  stop breaks out into the turn's trailing emit) but NOT guaranteed — so
 *  each flushes the withheld tail here. The stream pointers stay set on
 *  purpose: when the trailing assistant_message DOES arrive,
 *  finalizeAssistantMessage must land in this same bubble, not render a
 *  duplicate next to it. */
function _flushStreamingTail() {
  if (_streamRenderTimer) {
    clearTimeout(_streamRenderTimer);
    _streamRenderTimer = null;
  }
  if (!currentAssistantBody) return;
  _sealBody = null; // a full repaint below; the sealed-node count no longer holds
  try {
    currentAssistantBody.innerHTML = renderAnswerMarkdown(currentAssistantText);
    // Same light table pass as the live painter: this repaint replaces the
    // DOM, and a cancelled/error frame that is the turn's last word must not
    // leave the table LESS finished than it was a tick earlier.
    enhanceTables(currentAssistantBody);
  } catch (_e) {
    currentAssistantBody.textContent = currentAssistantText;
  }
  // A seal (a tool frame arriving before the painter's tick) paints the
  // first text HERE, not in the painter — the mark is idempotent across both.
  _journeyMark("chat_first_token", ws, _answerDisplayText(currentAssistantText));
}

/** Close out a streamed bubble that never got its assistant_message — flush
 *  the tail, drop the pointers (so the NEXT turn's tokens start a fresh
 *  bubble instead of appending into this one after its stale text), and give
 *  the orphan the same finishing tail finalize gives a normal answer:
 *  highlighted code, sortable tables, mermaid, chips from a completed
 *  trailer, the copy/actions row, latest-assistant marking. Sources chips
 *  are deliberately absent — they render the SERVER's verdict, and a turn
 *  that never finalized has none. Runs on `done` (the turn terminator,
 *  always after any assistant_message), on a conversation switch
 *  (openSession), and again defensively on the next submit (a hard-crashed
 *  turn may never even get a done); all are no-ops after a normal finalize
 *  because the pointers are already null, so nothing double-attaches. */
function _resetStreamingState() {
  clearActivityHint();
  _flushStreamingTail();
  const article = currentAssistantArticle;
  const body = currentAssistantBody;
  const text = currentAssistantText;
  currentAssistantArticle = null;
  currentAssistantBody = null;
  currentAssistantText = "";
  // Sealed segments are already finished on screen — an orphan turn keeps
  // them as they stand; only the bookkeeping resets so the next turn's
  // finalize doesn't subtract THIS turn's text.
  _turnSealedText = "";
  _turnSealedArticles = [];
  if (!article || !body) return;
  article.classList.remove("is-streaming", "is-trailing");
  if (!text.trim()) return; // an empty bubble has nothing to finish
  enhanceCodeBlocks(body);
  enhanceTables(body);
  renderMermaidBlocks(body);
  const modelActions = extractNextActions(text).actions;
  renderNextActions(body.closest(".msg-bubble"), modelActions);
  attachMessageActions(article, stripNextActionsFence(text));
  _markLatestAssistant(article);
  maybeMakeCollapsible(article);
}

/** Seal the streaming bubble at an inline block boundary (tool card,
 *  approval card, question card). The block is about to be appended AFTER
 *  the bubble, and any text still to come belongs BELOW the block — so the
 *  bubble is finished as it stands (full segment flush + the light
 *  enhancement passes; no actions row, chips or latest-marking — those
 *  belong to the turn's LAST bubble, at finalize) and the pointers drop so
 *  the next token opens a fresh bubble under the block. Frame order IS the
 *  turn order (#1504); this keeps the transcript telling it. No-op when
 *  nothing has streamed yet, so back-to-back tool calls seal once. */
function _sealStreamingSegment() {
  if (!currentAssistantArticle || !currentAssistantBody) return;
  if (!currentAssistantText.trim()) {
    // An empty bubble (token frame raced ahead with only whitespace) —
    // drop it rather than sealing a blank paragraph above the block.
    currentAssistantArticle.remove();
  } else {
    _flushStreamingTail();
    currentAssistantArticle.classList.remove("is-streaming", "is-trailing");
    enhanceCodeBlocks(currentAssistantBody);
    enhanceTables(currentAssistantBody);
    renderMermaidBlocks(currentAssistantBody);
    // Exact concatenation, no separator: finalize's content is the plain
    // join of every streamed delta, and the subtraction below relies on it.
    _turnSealedText += currentAssistantText;
    _turnSealedArticles.push(currentAssistantArticle);
  }
  currentAssistantArticle = null;
  currentAssistantBody = null;
  currentAssistantText = "";
}

function appendToken(text) {
  clearThinkingPlaceholder();
  if (!currentAssistantArticle) {
    // Prose after a run of tool calls closes that run: the next card belongs
    // to whatever the agent does AFTER this sentence, not before it. It also
    // settles whether the run's failures were fatal — they were not, the
    // agent is answering.
    _endToolGroup("answered");
    currentAssistantArticle = createMessageShell({ role: "assistant" });
    currentAssistantArticle.classList.add("is-streaming");
    currentAssistantBody = currentAssistantArticle.querySelector(".msg-body");
    currentAssistantText = "";
    $("chat-messages").appendChild(currentAssistantArticle);
    _paintMessageAvatars();
  }
  currentAssistantText += text;
  _scheduleStreamRender();
}

function finalizeAssistantMessage(frame) {
  // A tick scheduled mid-stream must not fire after the final render below —
  // clear it first; _renderStreamingMarkdown's currentAssistantBody guard is
  // the second line of defense.
  if (_streamRenderTimer) {
    clearTimeout(_streamRenderTimer);
    _streamRenderTimer = null;
  }
  clearThinkingPlaceholder();
  // A completed assistant message is a successful answer — advance the
  // journey counter (errors arrive on the separate "error" frame).
  onboardingNoteAnswered();
  // "Artifacts in this conversation", as of this answer — the server's list
  // (see _syncArtifactsStrip); a frame without one leaves the strip alone.
  if (frame && Array.isArray(frame.artifacts)) _adoptPublishedVersion(frame.artifacts, _lastArtifactsStrip);
  if (frame && Array.isArray(frame.artifacts)) _syncArtifactsStrip(frame.artifacts);
  const content = (frame && frame.content) || _turnSealedText + currentAssistantText;
  // A turn short enough to finish before the painter's first tick paints its
  // first text HERE; no-op when a streamed tick already marked it.
  _journeyMark("chat_first_token", ws, _answerDisplayText(content));
  // Which text this bubble paints depends on whether the turn was SEGMENTED
  // (#1504 — an inline block sealed at least one earlier bubble).
  //
  // Unsegmented: repaint from the server's `content`. It is the authoritative
  // record (a partial-save or a rewrite lands there) and there is nothing on
  // screen it could contradict.
  //
  // Segmented: paint the locally accumulated tail instead, and leave the
  // sealed bubbles alone. `content` is NOT a concatenation of the deltas —
  // the engine provider builds it as `"\n\n".join(part.strip() …)` over text
  // parts (`_TurnState.text`), and the native runner likewise consolidates
  // TextBlocks — so subtracting a "sealed prefix" from it only works while a
  // turn happens to have a single text part. On a real multi-part turn the
  // arithmetic misses, and any fallback that then re-renders `content` whole
  // resurrects the exact bug this segmentation fixes: all the text below all
  // the cards. The deltas the client actually displayed are the one source
  // that is guaranteed ordered and complete, so display is derived from them
  // and `content` is used only as the RECORD — the copy row and the
  // next-actions/sources trailers below all still read from it.
  const segmented = _turnSealedArticles.length > 0;
  const tail = segmented ? currentAssistantText : content;
  // No trailing text after the last block: the last sealed bubble is the
  // answer's end — chips, sources and the copy row (carrying the FULL
  // content) land there instead of on a phantom empty bubble.
  if (!currentAssistantArticle && !tail.trim() && segmented) {
    const article = _turnSealedArticles[_turnSealedArticles.length - 1];
    const bubble = article.querySelector(".msg-bubble");
    renderSourcesChips(bubble, frame && frame.sources);
    const modelActions = extractNextActions(content).actions;
    renderNextActions(bubble, modelActions);
    renderFactsScopeLine(bubble);
    // Before attachMessageActions renders the feedback thumbs off it (§3.5).
    if (frame && frame.turn_id) article.dataset.turnId = frame.turn_id;
    attachMessageActions(article, stripNextActionsFence(content));
    _markLatestAssistant(article);
    // Every other finish path caps an over-long answer; this one must too, or
    // a turn that ends on a tool card leaves its final segment uncapped.
    maybeMakeCollapsible(article);
    _turnSealedText = "";
    _turnSealedArticles = [];
    maybeScrollToBottom();
    return;
  }
  _turnSealedText = "";
  _turnSealedArticles = [];
  if (currentAssistantArticle && currentAssistantBody) {
    currentAssistantArticle.classList.remove("is-streaming", "is-trailing");
    _sealBody = null;
    currentAssistantBody.innerHTML = renderAnswerMarkdown(tail);
    enhanceCodeBlocks(currentAssistantBody);
    enhanceTables(currentAssistantBody);
    renderMermaidBlocks(currentAssistantBody);
    // The live turn and a later reload must agree, so both read the SERVER's
    // verdict — stamped onto this frame before the fan-out and recomputed
    // identically by GET /sessions/{id}/messages.
    renderSourcesChips(currentAssistantBody.closest(".msg-bubble"), frame && frame.sources);
    const modelActions = extractNextActions(content).actions;
    renderNextActions(currentAssistantBody.closest(".msg-bubble"), modelActions);
    renderFactsScopeLine(currentAssistantBody.closest(".msg-bubble"));
    // Before attachMessageActions renders the feedback thumbs off it (§3.5).
    if (frame && frame.turn_id) currentAssistantArticle.dataset.turnId = frame.turn_id;
    // The copy row hands over the WHOLE answer — the bubble shows the tail,
    // but nobody copying "the answer" wants it cut at the last tool card.
    attachMessageActions(currentAssistantArticle, stripNextActionsFence(content));
    _markLatestAssistant(currentAssistantArticle);
    maybeMakeCollapsible(currentAssistantArticle);
    currentAssistantArticle = null;
    currentAssistantBody = null;
    currentAssistantText = "";
    maybeScrollToBottom();
  } else {
    renderMessage({
      role: "assistant",
      // `tail`, not `content` — with sealed segments on screen the full
      // content would render them a second time (tail === content otherwise).
      content: tail,
      tool_calls: frame && frame.tool_calls,
      sources: frame && frame.sources,
      created_at: new Date().toISOString(),
      // renderMessage stamps this onto the article for the feedback thumbs.
      turn_id: frame && frame.turn_id,
    });
    // This fallback path (no streamed article — e.g. a tokenless turn) must
    // end in the same state as the streamed one: chips under the answer.
    // renderMessage marked it latest-assistant and stripped the trailer.
    if (lastAssistantArticle) {
      const bubble = lastAssistantArticle.querySelector(".msg-bubble");
      const modelActions = extractNextActions(content).actions;
      renderNextActions(bubble, modelActions);
      renderFactsScopeLine(bubble);
    } else {
      // No bubble to attach the line to (renderMessage found nothing) — the
      // tally must still not bleed into the next turn.
      _resetFactsTurnEvidence();
    }
  }
}

// ---------- Inline tool-call blocks --------------------------------------
// Each tool call renders as a self-contained block in the message stream,
// COLLAPSED to its header line by default:
//
//   ┌─ ⏳ run_query ························ args · running… ›┐   header only
//   ┌─ ✓ run_query ····························· args · 1.2s ›┐   header only
//
// Clicking the header expands the card:
//
//   ├─ ✓ run_query · 1.2s ······································┤
//   │   ARGS    <formatted, highlighted JSON>                   │
//   │   RESULT  <first N rows as a real table, markdown, or     │
//   │            formatted, highlighted JSON>                   │
//   └────────────────────────────────────────────────────────────┘
//
// The card header is the one click — args and result render directly in
// the body, no nested toggles (only oversize payloads keep a "show all"
// route). Tabular results (`agnes catalog`, `agnes query`,
// `agnes describe`) get a real <table>; markdown-ish strings render as
// markdown; everything else is pretty-printed JSON. A FAILED call stays
// collapsed like any other, with its diagnosis in the body one click away —
// auto-opening put the ARGS dump on screen instead (#1974).
//
// Consecutive cards fold into one group; see "Tool-call groups" below.
//
// Status icons (Lucide sprite, see chat_icons.js): hourglass = running,
// check = done, circle-alert = error — a circle rather than the hazard
// triangle it used to be, which was the loudest graphic in the set aimed at
// the mildest thing in the transcript, a step the agent went on to fix. The
// status class on the wrapper
// tints the left border accordingly so a failed tool call is unmistakable
// at a glance.

const _TOOL_RESULT_PREVIEW_ROWS = 5;
const _TOOL_RESULT_TEXT_PREVIEW_CHARS = 280;
const _TOOL_JSON_PREVIEW_CHARS = 4000;

const _HEADER_CONTAINER_RE = /headers$/i;
const _SENSITIVE_HEADER_RE = /(^|[-_])(authorization|cookie|set-cookie|token|secret|api[-_]?key|password|signature|payment)($|[-_])/i;
const _MASKED_HEADER_VALUE = "••••••••";
const _HEADER_LINE_RE = /^([ \t]*(?:[<>*][ \t]*)?)([A-Za-z0-9][A-Za-z0-9_-]*)([ \t]*:[ \t]*)([^\n]+)$/;
const _CREDENTIAL_HEADER_RE = /^(?:(proxy-)?authorization|(set-)?cookie|(x[-_])?api[-_]?key|x-payment(-response)?|payment-signature|token|secret|password|passwd)$/i;
const _CREDENTIAL_SUFFIX_RE = /^.+[-_](token|secret|key|password|signature)$/i;

const _CLI_HEADER_START_RE = /(?:^|[ \t])(?:-H|--header)[ \t]*(?:=[ \t]*)?/gm;
const _AUTH_SCHEME_RE = /^(?:bearer|basic|token|digest|negotiate|bot)$/i;
const _HEADER_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_-]*$/;

function _isCredentialName(name) {
  return _CREDENTIAL_HEADER_RE.test(name) || _CREDENTIAL_SUFFIX_RE.test(name);
}

function _isBreak(ch) {
  return ch === "\n" || ch === "\r";
}

function _continuationLength(text, i) {
  if (text[i + 1] === "\n") return 2;
  return text[i + 1] === "\r" && text[i + 2] === "\n" ? 3 : 0;
}

const _QUOTE_MAX_LINES = 4;
const _QUOTE_MAX_CHARS = 4096;

function _quoteCloses(text, from, quote, escapes) {
  const limit = Math.min(text.length, from + _QUOTE_MAX_CHARS);
  let lines = 0;
  let j = from;
  while (j < limit) {
    const ch = text[j];
    if (ch === "\n") {
      lines += 1;
      if (lines > _QUOTE_MAX_LINES) return false;
    }
    if (ch === "\\" && escapes) {
      j += 2;
    } else if (ch === quote) {
      return true;
    } else {
      j += 1;
    }
  }
  return false;
}

function _scanShellArg(text, from) {
  const n = text.length;
  let i = from;
  let quote = "";
  let ansi = false;
  let name = "";
  let value = "";
  let colonAt = -1;
  let quoteAtColon = "";
  const take = (ch, next) => {
    if (colonAt >= 0) {
      value += ch;
    } else if (ch === ":") {
      colonAt = next;
      quoteAtColon = quote;
    } else {
      name += ch;
    }
  };
  while (i < n) {
    const c = text[i];
    if (quote) {
      if (c === quote) {
        quote = "";
        ansi = false;
        i += 1;
      } else if (c === "\\" && (quote === '"' || ansi) && i + 1 < n) {
        const skip = _continuationLength(text, i);
        if (!skip) take(text[i + 1], i + 2);
        i += skip || 2;
      } else {
        if (c === "\n" && !_quoteCloses(text, i, quote, quote === '"' || ansi)) break;
        take(c, i + 1);
        i += 1;
      }
    } else if (c === " " || c === "\t" || _isBreak(c)) {
      break;
    } else if (c === "\\" && i + 1 < n) {
      const skip = _continuationLength(text, i);
      if (!skip) take(text[i + 1], i + 2);
      i += skip || 2;
    } else if (c === "$" && text[i + 1] === "'") {
      quote = "'";
      ansi = true;
      i += 2;
    } else if (c === '"' || c === "'") {
      quote = c;
      i += 1;
    } else {
      take(c, i + 1);
      i += 1;
    }
  }
  return { end: i, name, value, colonAt, quoteAtColon };
}

function _skipBlanks(text, from) {
  let i = from;
  while (i < text.length && (text[i] === " " || text[i] === "\t")) i += 1;
  return i;
}

function _maskCliHeaderArg(line, start) {
  const arg = _scanShellArg(line, start);
  const raw = line.slice(start, arg.end);
  if (arg.colonAt < 0 || !_HEADER_NAME_RE.test(arg.name) || !_isCredentialName(arg.name)) {
    return { end: arg.end, text: raw };
  }
  if (arg.value.trim()) {
    let valueStart = _skipBlanks(line, arg.colonAt);
    if (valueStart > arg.end) valueStart = arg.end;
    let closer = arg.quoteAtColon;
    if (!closer && valueStart < arg.end && (line[valueStart] === '"' || line[valueStart] === "'")) {
      closer = line[valueStart];
      valueStart += 1;
    }
    const breaks = line.slice(valueStart, arg.end).replace(/[^\r\n]/g, "");
    return { end: arg.end, text: line.slice(start, valueStart) + _MASKED_HEADER_VALUE + breaks + closer };
  }
  if (arg.value !== "" || arg.quoteAtColon || arg.colonAt !== arg.end) return { end: arg.end, text: raw };
  const next = _skipBlanks(line, arg.end);
  if (next >= line.length || _isBreak(line[next])) return { end: arg.end, text: raw };
  const schemeEnd = _scanShellArg(line, next).end;
  if (!_AUTH_SCHEME_RE.test(line.slice(next, schemeEnd))) return { end: arg.end, text: raw };
  const credential = _skipBlanks(line, schemeEnd);
  const hasCredential = credential < line.length && line[credential] !== "-" && !_isBreak(line[credential]);
  const end = hasCredential ? _scanShellArg(line, credential).end : schemeEnd;
  return { end, text: raw + line.slice(arg.end, next) + _MASKED_HEADER_VALUE };
}

function _maskCliHeaders(line) {
  if (!line.includes("-H") && !line.includes("--header")) return line;
  let out = "";
  let pos = 0;
  _CLI_HEADER_START_RE.lastIndex = 0;
  let match;
  while ((match = _CLI_HEADER_START_RE.exec(line))) {
    const start = match.index + match[0].length;
    const masked = _maskCliHeaderArg(line, start);
    out += line.slice(pos, start) + masked.text;
    pos = masked.end;
    _CLI_HEADER_START_RE.lastIndex = masked.end;
  }
  return out + line.slice(pos);
}

function _maskHeaderLine(line) {
  const ending = line.endsWith("\r") ? "\r" : "";
  const body = ending ? line.slice(0, -1) : line;
  const match = _HEADER_LINE_RE.exec(body);
  if (!match || !match[4].trim()) return line;
  if (!_isCredentialName(match[2])) return line;
  return `${match[1]}${match[2]}${match[3]}${_MASKED_HEADER_VALUE}${ending}`;
}

function _maskHeaderLines(text) {
  const joined = _maskCliHeaders(text).split("\n").map(_maskHeaderLine).join("\n");
  return joined === text ? text : joined;
}

function _maskHeaderMap(headers) {
  let out = headers;
  for (const [name, value] of Object.entries(headers)) {
    if (!_SENSITIVE_HEADER_RE.test(name) || value == null || value === "") continue;
    if (out === headers) out = { ...headers };
    out[name] = _MASKED_HEADER_VALUE;
  }
  return out;
}

function _maskHeaderPairs(list) {
  let out = list;
  list.forEach((item, i) => {
    const isPair = item && typeof item === "object" && !Array.isArray(item)
      && typeof item.name === "string" && typeof item.value === "string"
      && item.value !== "" && _isCredentialName(item.name);
    if (!isPair) return;
    if (out === list) out = list.slice();
    out[i] = { ...item, value: _MASKED_HEADER_VALUE };
  });
  return out;
}

function _maskSecretHeaders(value) {
  if (typeof value === "string") {
    const head = value.trimStart()[0];
    if (head !== "{" && head !== "[") return _maskHeaderLines(value);
    let parsed;
    try {
      parsed = JSON.parse(value);
    } catch (_e) {
      return _maskHeaderLines(value);
    }
    const masked = _maskSecretHeaders(parsed);
    return masked === parsed ? value : JSON.stringify(masked, null, 2);
  }
  if (Array.isArray(value)) {
    let out = value;
    value.forEach((item, i) => {
      const next = _maskSecretHeaders(item);
      if (next === item) return;
      if (out === value) out = value.slice();
      out[i] = next;
    });
    return out;
  }
  if (!value || typeof value !== "object") return value;
  let out = value;
  for (const [key, item] of Object.entries(value)) {
    const inHeaderKey = _HEADER_CONTAINER_RE.test(key);
    const isHeaderMap = inHeaderKey && item && typeof item === "object" && !Array.isArray(item);
    const next = isHeaderMap
      ? _maskHeaderMap(item)
      : inHeaderKey && Array.isArray(item) ? _maskSecretHeaders(_maskHeaderPairs(item)) : _maskSecretHeaders(item);
    if (next === item) continue;
    if (out === value) out = { ...value };
    out[key] = next;
  }
  return out;
}

/** A labeled, syntax-highlighted JSON block for a card body. `language-json`
 *  pins hljs's detection — auto-detect misreads short payloads — and the
 *  shared enhanceCodeBlocks pass adds the dark chrome + copy button.
 *  Payloads over _TOOL_JSON_PREVIEW_CHARS render capped, with the whole
 *  thing one toggle away, filled lazily on first open (same idiom as the
 *  table preview's raw-JSON route). */
function _jsonPanel(label, value, className) {
  const panel = document.createElement("div");
  panel.className = className;
  const lab = document.createElement("div");
  lab.className = "cloud-chat-tool-panel-label";
  lab.textContent = label;
  panel.appendChild(lab);
  const text = JSON.stringify(value, null, 2) ?? String(value);
  const pre = document.createElement("pre");
  const code = document.createElement("code");
  code.className = "language-json";
  code.textContent = text.length > _TOOL_JSON_PREVIEW_CHARS
    ? text.slice(0, _TOOL_JSON_PREVIEW_CHARS) + "\n…"
    : text;
  pre.appendChild(code);
  panel.appendChild(pre);
  if (text.length > _TOOL_JSON_PREVIEW_CHARS) {
    const det = document.createElement("details");
    det.className = "cloud-chat-tool-result-full";
    const sum = document.createElement("summary");
    sum.textContent = `Show all (${text.length.toLocaleString()} chars)`;
    det.appendChild(sum);
    const fullPre = document.createElement("pre");
    const fullCode = document.createElement("code");
    fullPre.appendChild(fullCode);
    det.appendChild(fullPre);
    let filled = false;
    det.addEventListener("toggle", () => {
      if (!det.open || filled) return;
      filled = true;
      fullCode.textContent = text;
    });
    panel.appendChild(det);
  }
  enhanceCodeBlocks(panel);
  return panel;
}

/** A code panel for one arg that IS a language — a shell command line, a SQL
 *  statement — in its own language, at full length, with the shared copy
 *  button. */
function _codePanel(label, text, language, className) {
  const panel = document.createElement("div");
  panel.className = className;
  const lab = document.createElement("div");
  lab.className = "cloud-chat-tool-panel-label";
  lab.textContent = label;
  panel.appendChild(lab);
  const pre = document.createElement("pre");
  const code = document.createElement("code");
  code.className = `language-${language}`;
  code.textContent = text;
  pre.appendChild(code);
  panel.appendChild(pre);
  enhanceCodeBlocks(panel);
  return panel;
}

//: The args a tool takes that are a LANGUAGE rather than a value, and the
//: language each one is. These two are what a reader opens a step FOR, so they
//: get a code panel of their own; everything else is a value and stays JSON.
const _ARG_LANGUAGES = { command: ["Command", "bash"], sql: ["SQL", "sql"] };

/** The card body's account of what the tool was ASKED to do, as one or two
 *  panels.
 *
 *  Nearly every call in this product is a command line — the agent does its
 *  data work through the agnes CLI inside Bash — and a command line inside a
 *  JSON object is the worst of both: `{"command": "agnes query \"SELECT *
 *  FROM orders\""}` makes the reader undo the escaping in their head to read
 *  the SQL they opened the card for. So `command` / `sql` render as a code
 *  block in their own language, unescaped and untruncated (the header shows
 *  the same string, but clipped to a line — this is where the rest of a long
 *  statement actually becomes readable).
 *
 *  Any REMAINING args still get the formatted-JSON panel, so nothing the tool
 *  was passed is dropped from the record; a call with no language arg is
 *  entirely unchanged. Still one click total either way — no nested toggle. */
function _argsPanels(args) {
  args = _maskSecretHeaders(args);
  const panels = [];
  const rest = { ...args };
  for (const [key, [label, language]] of Object.entries(_ARG_LANGUAGES)) {
    const value = args[key];
    if (typeof value !== "string" || value.trim() === "") continue;
    panels.push(_codePanel(label, value, language, "cloud-chat-tool-args"));
    delete rest[key];
  }
  if (panels.length === 0 || Object.keys(rest).length > 0) {
    panels.push(_jsonPanel(panels.length ? "Other args" : "Args", rest, "cloud-chat-tool-args"));
  }
  return panels;
}

function _toolCallId(frame) {
  // Pair tool_call ↔ tool_result via the runner's dedicated tool_use_id:
  // frame.id is NOT usable — the server's frame envelope overwrites it
  // with "chat_id:seq", which differs between the call and result frames,
  // so pairing on it left every tool block stuck on "running…" forever.
  // Fall back to id (pre-envelope runners). Never `frame.tool`: that is the
  // tool NAME, shared by every call to the same tool.
  return frame.tool_use_id || frame.id;
}

// ---------- Tool labels -----------------------------------------------------
// The header of a tool block shows a reader-facing verb, not a tool id. Three
// layers: (1) the agent does most data work through the agnes CLI inside
// Bash, so for Bash the COMMAND LINE is what names the action — first
// matching prefix wins; (2) exact names for the harness builtins; (3) an
// unknown tool is humanized (mcp prefix off, underscores to spaces), so raw
// JSON-ish ids never headline a block. The raw id stays in the tooltip and
// the args panel.
const _TOOL_LABELS = {
  Bash: "Running a command",
  Read: "Reading a file",
  Write: "Writing a file",
  Edit: "Editing a file",
  Glob: "Listing files",
  remember: "Proposing a note",
  Grep: "Searching files",
  // Both names of the SDK's subagent-dispatch tool: `Task` is what the engine
  // puts in the SDK's tool list, `Agent` what the model emits when it calls it
  // (seen live on the kai-agent engine). The card headlines whichever arrives.
  Task: "Delegating to a subagent",
  Agent: "Delegating to a subagent",
  WebSearch: "Searching the web",
  WebFetch: "Fetching a page",
  TodoWrite: "Planning steps",
  // Plan mode. ExitPlanMode's own approval card titles itself from the
  // `plan` field (see renderApprovalRequest); this is for the plain tool
  // row, which otherwise read "Exitplanmode".
  EnterPlanMode: "Entering plan mode",
  ExitPlanMode: "Presenting a plan",
  // Node graph over Collections (design doc §13.2 "Chat") — the same
  // "raw tool id -> human head" precedent as everything else in this table;
  // `graph_claims` additionally gets a bespoke RESULT preview instead of the
  // generic JSON/table fallback (see _renderFactClaimsPreview below).
  graph_search: "Searched the knowledge graph",
  graph_neighbors: "Walked related nodes",
  graph_edges: "Listed relationships",
  graph_claims: "Read the evidence",
  // TRANSCRIPT COMPATIBILITY — not missed migration sites. These are the
  // `fact_*` names the 2026-09-22 vocabulary alignment retired. They are kept
  // deliberately: the tools stay callable over MCP for one release, and a turn
  // REPLAYED FROM HISTORY carries whichever name was recorded at the time, so
  // a stored transcript would otherwise render the raw tool id forever —
  // outliving the alias window. Remove the MCP aliases with the legacy router;
  // revisit these labels only once no stored transcript can still contain the
  // old names. Mirrored in cli/commands/chat.py::_TOOL_LABELS, which a drift
  // guard pins equal.
  fact_search: "Searched the knowledge graph",
  fact_neighbors: "Walked related nodes",
  fact_edges: "Listed relationships",
  fact_claims: "Read the evidence",
  // Track C7 (@delegation MVP) — the in-sandbox SDK tool
  // `app/chat/runner.py::_delegation_mcp_server` exposes as
  // `mcp__agnes-delegation__delegate_to_agent`; `_plainToolName` strips
  // the `mcp__<server>__` prefix down to `delegate_to_agent`. No new
  // frame types were introduced (delegation rides the existing generic
  // tool_call/tool_result pair, already AG-UI-mapped) — this label is
  // the whole of the "agent badge" for this MVP.
  delegate_to_agent: "Delegating to another agent",
  wallet_discover: "Search paid services (x402 catalog)",
  wallet_paid_fetch: "Buy with company wallet",
  paid_fetch: "Buy with company wallet",
  wallet_status: "Check my spending budget",
};

const _BASH_COMMAND_LABELS = [
  ["agnes catalog", "Reading the data catalog"],
  ["agnes schema", "Reading a table schema"],
  ["agnes describe", "Sampling table rows"],
  ["agnes query", "Querying data"],
  ["agnes snapshot", "Snapshotting remote data"],
  ["agnes stack", "Browsing data packages"],
  ["agnes pull", "Syncing data"],
  ["python", "Running Python"],
];

/** `mcp__<server>__<tool>` → `<tool>`; anything else unchanged. */
function _plainToolName(tool) {
  const m = /^mcp__.+?__(.+)$/.exec(tool || "");
  return m ? m[1] : tool || "";
}

function _toolLabel(tool, args) {
  const bare = _plainToolName(tool);
  if (bare === "Bash") {
    const cmd = args && typeof args.command === "string" ? args.command.trim() : "";
    for (const [prefix, label] of _BASH_COMMAND_LABELS) {
      if (cmd.startsWith(prefix)) return label;
    }
    return _TOOL_LABELS.Bash;
  }
  if (Object.prototype.hasOwnProperty.call(_TOOL_LABELS, bare)) return _TOOL_LABELS[bare];
  const words = bare.replace(/[_-]+/g, " ").trim();
  if (!words) return "tool";
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** The approval still waiting on a human for the tool call keyed
 *  `toolKey`, or null. Keyed the way tool rows are: the native runner puts
 *  the call's id on the card as `tool_use_id`, the engine provider's
 *  `request_id` IS the call id.
 *
 *  Exists because a card and its call arrive in EITHER order. When the
 *  call's row is on screen first, `renderApprovalRequest` marks it; when the
 *  card comes first — the native gate raises it while the SDK is still
 *  handing the call out — the row does not exist yet, so the row has to ask
 *  on its way in or it says "running…" for the whole wait (Devin review on
 *  #2726). */
function _pendingApprovalForTool(toolKey) {
  if (!toolKey) return null;
  for (const pending of pendingApprovalFrames.values()) {
    if ((pending.tool_use_id || pending.request_id) === toolKey) return pending;
  }
  return null;
}

function _approvalButtons(key, kind) {
  const api = window.ArtifactApprovalPreview;
  return api && api.buttons ? api.buttons(key, kind) : { allow: "Allow", deny: "Deny", danger: false };
}

function _approvalQuestion(parts) {
  const api = window.ArtifactApprovalPreview;
  return api && api.question ? api.question(parts) : "Allow this?";
}

function _approvalObject({ planText, preview, described, previewApi }) {
  if (planText) {
    const plan = document.createElement("div");
    plan.className = "cloud-chat-approval-plan";
    plan.innerHTML = renderMarkdownSafe(planText);
    return plan;
  }
  if (!preview || !described) return null;
  if (described.kind === "action") {
    if (!described.body && !preview.body) return null;
    if (preview.body_format === "html" && typeof preview.body === "string") return _approvalPagePreview(preview.body);
    const excerpt = document.createElement("div");
    excerpt.className = "cloud-chat-approval-excerpt";
    if (described.bodyFormat === "markdown") excerpt.innerHTML = renderMarkdownSafe(described.body);
    else excerpt.textContent = described.body;
    return excerpt;
  }
  const rendered = previewApi.render(preview, { renderMarkdown: renderMarkdownSafe, brand: _brandName() });
  rendered.querySelector(".cloud-chat-approval-preview-lead")?.remove();
  rendered.classList.add("cloud-chat-approval-excerpt");
  return rendered;
}

const _APPROVAL_PAGE_CSP =
  "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:\">";

function _approvalPagePreview(html) {
  const box = document.createElement("div");
  box.className = "cloud-chat-approval-page";
  const frame = document.createElement("iframe");
  frame.className = "cloud-chat-artifact-result-iframe";
  frame.setAttribute("sandbox", "");
  frame.setAttribute("aria-hidden", "true");
  frame.tabIndex = -1;
  frame.width = String(_ARTIFACT_FRAME_W);
  frame.height = String(_ARTIFACT_FRAME_H);
  frame.srcdoc = _APPROVAL_PAGE_CSP + html;
  frame.addEventListener("load", () => box.classList.add("is-loaded"), { once: true });
  box.appendChild(frame);
  const fit = () => {
    const scale = box.clientWidth / _ARTIFACT_FRAME_W;
    if (scale > 0) frame.style.transform = `scale(${scale})`;
  };
  requestAnimationFrame(fit);
  if (typeof globalThis.ResizeObserver !== "undefined") {
    const resizer = new ResizeObserver(() => {
      if (!box.isConnected) {
        resizer.disconnect();
        return;
      }
      fit();
    });
    resizer.observe(box);
  }
  return box;
}

function _approvalFacts(facts) {
  const list = document.createElement("dl");
  list.className = "cloud-chat-approval-preview-facts";
  for (const fact of facts) {
    const dt = document.createElement("dt");
    dt.textContent = fact.label;
    const dd = document.createElement("dd");
    dd.textContent = fact.value;
    list.append(dt, dd);
  }
  return list;
}

function _approvalDetails({ preview, described, previewApi, cmdText }) {
  const details = document.createElement("details");
  details.className = "cloud-chat-approval-details";
  const summary = document.createElement("summary");
  summary.textContent = "Details";
  details.appendChild(summary);
  const panel = document.createElement("div");
  panel.className = "cloud-chat-approval-details-panel";
  if (described && described.kind === "action") {
    if (described.facts.length) panel.appendChild(_approvalFacts(described.facts));
    for (const note of described.notes) {
      const p = document.createElement("p");
      p.className = "cloud-chat-approval-preview-meta";
      p.textContent = note;
      panel.appendChild(p);
    }
    if (described.queries.length || described.markdownSource) {
      const extra = previewApi.render(Object.assign({}, preview, { body: null }), {
        renderMarkdown: renderMarkdownSafe,
        brand: _brandName(),
      });
      extra.querySelectorAll(".cloud-chat-approval-preview-lead, .cloud-chat-approval-preview-facts, .cloud-chat-approval-preview-warning, .cloud-chat-approval-preview-meta, .cloud-chat-approval-preview-refused, .cloud-chat-approval-preview-link").forEach((n) => n.remove());
      panel.appendChild(extra);
    }
  }
  if (described && described.link) {
    const link = document.createElement("a");
    link.className = "cloud-chat-approval-preview-link";
    link.href = described.link;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = described.linkLabel;
    panel.appendChild(link);
  }
  if (cmdText) {
    const pre = document.createElement("pre");
    pre.className = "cloud-chat-approval-cmd";
    const code = document.createElement("code");
    code.textContent = cmdText;
    pre.appendChild(code);
    panel.appendChild(pre);
  }
  if (!panel.childNodes.length) return null;
  details.appendChild(panel);
  return details;
}

function renderApprovalRequest(frame) {
  if (!frame.request_id) return;
  // Answered stays answered — check BEFORE arming the pending map, or a
  // replayed request re-arms a card the user already dealt with and it
  // comes back looking like it still needs a decision.
  if (answeredApprovalIds.has(frame.request_id)) return;
  // Replay dedup: a mid-turn reconnect re-delivers the request frame.
  if (document.querySelector(`[data-approval-id="${CSS.escape(frame.request_id)}"]`)) return;
  pendingApprovalFrames.set(frame.request_id, frame);
  clearThinkingPlaceholder();
  _sealStreamingSegment();
  const planText = typeof frame.plan === "string" ? frame.plan : "";
  const approvalTool = typeof frame.tool === "string" && frame.tool !== "tool" ? frame.tool : "";
  const previewApi = window.ArtifactApprovalPreview;
  const preview =
    !planText && previewApi && frame.preview && typeof frame.preview === "object" && frame.preview.kind
      ? frame.preview
      : null;
  const described = preview ? previewApi.describe(preview, { brand: _brandName() }) : null;
  const toolLabel = approvalTool ? _toolLabel(approvalTool, { command: frame.command }) : "";
  const question = planText
    ? "Start working from this plan?"
    : described
      ? _approvalQuestion(described.sentence)
      : _plainToolName(approvalTool) === "Bash"
        ? "Run this command?"
        : toolLabel
          ? `Allow ${_brandName()} to use “${toolLabel}”?`
          : `Allow ${_brandName()} to continue?`;
  const buttons = _approvalButtons(planText ? "plan" : _plainToolName(approvalTool), preview && preview.kind);
  if (_askApprovalViaDecisionIsland(frame, { planText, preview, described, previewApi, question, buttons })) return;

  const wrap = document.createElement("section");
  wrap.className = "cloud-chat-approval is-running";
  wrap.dataset.approvalId = frame.request_id;
  wrap.dataset.approvalQuestion = question;
  if (planText) wrap.dataset.approvalKind = "plan";
  wrap.setAttribute("aria-label", question);

  const body = document.createElement("div");
  body.className = "cloud-chat-approval-body";
  const eyebrow = document.createElement("p");
  eyebrow.className = "cloud-chat-approval-eyebrow";
  eyebrow.append(iconEl("hand"), document.createTextNode(`${_brandName()} needs your OK`));
  body.appendChild(eyebrow);
  const title = document.createElement("h3");
  title.className = "cloud-chat-approval-question";
  title.textContent = question;
  title.title = approvalTool;
  body.appendChild(title);

  if (described && described.refusal) {
    const refusal = document.createElement("p");
    refusal.className = "cloud-chat-approval-refusal";
    refusal.append(iconEl("circle-alert"), document.createTextNode(described.refusal));
    body.appendChild(refusal);
  }
  for (const warning of (described && described.warnings) || []) {
    const line = document.createElement("p");
    line.className = "cloud-chat-approval-consequence";
    line.append(iconEl(/link|without signing in|anyone/i.test(warning) ? "globe" : "triangle-alert"), document.createTextNode(warning));
    body.appendChild(line);
  }

  const object = _approvalObject({ planText, preview, described, previewApi });
  if (object) body.appendChild(object);
  const factsInline = !object && described && described.kind === "action" && described.facts.length > 0;
  if (factsInline) body.appendChild(_approvalFacts(described.facts));
  wrap.appendChild(body);

  let cmdText = typeof frame.command === "string" ? frame.command.trim() : "";
  if (cmdText === "{}") cmdText = "";
  if (cmdText) {
    try {
      const parsed = JSON.parse(cmdText);
      if (parsed && typeof parsed === "object") cmdText = JSON.stringify(_maskSecretHeaders(parsed), null, 2);
    } catch {
      cmdText = _maskSecretHeaders(cmdText);
    }
  }
  const commandShownAsObject = !planText && !preview && cmdText;
  if (commandShownAsObject) {
    const pre = document.createElement("pre");
    pre.className = "cloud-chat-approval-cmd";
    const code = document.createElement("code");
    code.textContent = cmdText;
    pre.appendChild(code);
    body.appendChild(pre);
  }

  const requestToolKey = frame.tool_use_id || frame.request_id;
  const inflightCard = requestToolKey ? inFlightToolCalls.get(requestToolKey) : null;
  if (inflightCard) {
    const meta = inflightCard.querySelector(".cloud-chat-tool-meta");
    if (meta) meta.textContent = "waiting for approval";
    _markIslandStepWaiting(inflightCard);
  }

  const actions = document.createElement("div");
  actions.className = "cloud-chat-approval-actions";
  const mkBtn = (label, decision, variant) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `btn btn-${variant} btn-sm`;
    b.textContent = label;
    b.onclick = () => {
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        setStatus("Not connected — reconnecting. Try the approval again in a moment.", "warn");
        return;
      }
      ws.send(JSON.stringify({ type: "approval_decision", request_id: frame.request_id, decision }));
      actions.querySelectorAll("button").forEach((x) => {
        x.disabled = true;
      });
    };
    return b;
  };
  actions.appendChild(mkBtn(buttons.allow, "allow", buttons.danger ? "danger" : "primary"));
  actions.appendChild(mkBtn(buttons.deny, "deny", "secondary"));
  const details = _approvalDetails({
    preview,
    described: factsInline ? Object.assign({}, described, { facts: [] }) : described,
    previewApi,
    cmdText: commandShownAsObject ? "" : cmdText,
  });
  if (details) body.appendChild(details);
  wrap.appendChild(actions);

  // An approval card is not a tool card — it ends the run above it.
  _endToolGroup();
  $("chat-messages").appendChild(wrap);
  revealWaitingCard(wrap);
}

function resolveApprovalCard(frame) {
  if (frame.request_id) {
    pendingApprovalFrames.delete(frame.request_id);
    answeredApprovalIds.add(frame.request_id);
  }
  // Undo renderApprovalRequest's "waiting for approval" on the matching
  // tool card: the call either resumes (allow) or is about to land its
  // error result, which overwrites the meta anyway.
  // The engine provider's request_id IS the tool id; the native runner
  // sends the tool id separately (its `appr-…` ids name nothing on screen).
  const toolKey = frame.tool_use_id || frame.request_id;
  const inflightCard = toolKey ? inFlightToolCalls.get(toolKey) : null;
  if (inflightCard) {
    const meta = inflightCard.querySelector(".cloud-chat-tool-meta");
    if (meta) meta.textContent = "running…";
    // The decision outlives the card: the tool line carries it from here on
    // (and on reload, from the persisted part — same note, same copy).
    if (frame.decision !== "cancelled") _stampToolCardApproval(inflightCard, frame.decision);
    else if (inflightCard.dataset && inflightCard.dataset.islandStep) _dispatchIslandStep(inflightCard, { approval: "not answered" });
  }
  if (_settleApprovalViaDecisionIsland(frame)) return;
  const el = frame.request_id
    ? document.querySelector(`[data-approval-id="${CSS.escape(frame.request_id)}"]`)
    : null;
  if (!el) return;
  el.classList.remove("is-running");
  _collapseApprovalCard(el, frame.decision);
}

function _collapseApprovalCard(el, decision) {
  const allowed = decision === "allow" || decision === "allow_session";
  const verb = allowed ? "You allowed" : decision === "timeout" ? "No answer in time" : decision === "deny" ? "You declined" : "Closed";
  const question = (el.dataset.approvalQuestion || "").replace(/\?$/, "");
  const line = document.createElement("p");
  line.className = "cloud-chat-approval-resolved " + (allowed ? "is-allow" : "is-deny");
  line.append(iconEl(allowed ? "circle-check" : "circle-x"), document.createTextNode(question ? `${verb}: ${question}` : verb));
  el.classList.add("is-resolved");
  el.replaceChildren(line);
}

/** Interactive card for an AskUserQuestion round-trip (question_request
 *  frame). Each question renders its options as toggle buttons plus an
 *  "Other…" free-text input; Submit sends every answer back in one
 *  ``question_answer`` frame (answers keyed by question text — the shape
 *  the runner returns to the agent SDK). Dedup/replay rules mirror
 *  renderApprovalRequest exactly. */
function renderQuestionRequest(frame) {
  if (!frame.request_id) return;
  if (answeredQuestionIds.has(frame.request_id)) return;
  if (document.querySelector(`[data-question-id="${CSS.escape(frame.request_id)}"]`)) return;
  const questions = Array.isArray(frame.questions) ? frame.questions : [];
  if (!questions.length) return;
  if (_askViaQuestionIsland(frame, questions)) return;
  pendingQuestionFrames.set(frame.request_id, frame);
  clearThinkingPlaceholder();
  _sealStreamingSegment();

  const wrap = document.createElement("section");
  wrap.className = "cloud-chat-tool cloud-chat-question is-running";
  wrap.dataset.questionId = frame.request_id;

  const head = document.createElement("div");
  head.className = "cloud-chat-tool-head";
  const icon = document.createElement("span");
  icon.className = "cloud-chat-tool-icon cloud-chat-question-icon";
  icon.setAttribute("aria-hidden", "true");
  icon.textContent = "?";
  head.appendChild(icon);
  const name = document.createElement("span");
  name.className = "cloud-chat-tool-name";
  name.textContent = questions.length > 1 ? `${_speakerName()} has some questions` : `${_speakerName()} has a question`;
  head.appendChild(name);
  wrap.appendChild(head);

  // Per-question selection state. `selected` holds chosen option labels
  // (Set — multiSelect keeps several); `other` the free-text alternative.
  const state = questions.map(() => ({ selected: new Set(), other: "" }));

  const answerOf = (i) => {
    const parts = [...state[i].selected];
    if (state[i].other.trim()) parts.push(state[i].other.trim());
    // Multi-select answers are comma-joined — the AskUserQuestion output
    // contract ("multi-select answers are comma-separated").
    return parts.join(", ");
  };

  const actions = document.createElement("div");
  const submitBtn = document.createElement("button");
  const updateSubmit = () => {
    submitBtn.disabled = !questions.every((_, i) => answerOf(i) !== "");
  };

  questions.forEach((q, i) => {
    const qq = q && typeof q === "object" ? q : {};
    const body = document.createElement("div");
    body.className = "cloud-chat-question-body";

    const qline = document.createElement("div");
    qline.className = "cloud-chat-question-q";
    if (qq.header) {
      const chip = document.createElement("span");
      chip.className = "cloud-chat-question-chip";
      chip.textContent = String(qq.header);
      qline.appendChild(chip);
    }
    const qtext = document.createElement("span");
    qtext.className = "cloud-chat-question-text";
    qtext.textContent = String(qq.question || "");
    qline.appendChild(qtext);
    if (qq.multiSelect) {
      const hint = document.createElement("span");
      hint.className = "cloud-chat-question-hint";
      hint.textContent = "Select all that apply";
      qline.appendChild(hint);
    }
    body.appendChild(qline);

    const opts = document.createElement("div");
    opts.className = "cloud-chat-question-options";
    const optButtons = [];
    (Array.isArray(qq.options) ? qq.options : []).forEach((opt) => {
      const oo = opt && typeof opt === "object" ? opt : {};
      const label = String(oo.label || "");
      if (!label) return;
      const b = document.createElement("button");
      b.type = "button";
      b.className = "cloud-chat-question-opt";
      b.setAttribute("aria-pressed", "false");
      const lbl = document.createElement("span");
      lbl.className = "cloud-chat-question-opt-label";
      lbl.textContent = label;
      b.appendChild(lbl);
      if (oo.description) {
        b.title = String(oo.description);
        const desc = document.createElement("span");
        desc.className = "cloud-chat-question-opt-desc";
        desc.textContent = String(oo.description);
        b.appendChild(desc);
      }
      b.onclick = () => {
        if (qq.multiSelect) {
          if (state[i].selected.has(label)) state[i].selected.delete(label);
          else state[i].selected.add(label);
        } else {
          const wasSelected = state[i].selected.has(label);
          state[i].selected.clear();
          state[i].other = "";
          otherInput.value = "";
          otherWrap.classList.remove("is-filled");
          if (!wasSelected) state[i].selected.add(label);
        }
        optButtons.forEach((btn) =>
          btn.el.setAttribute("aria-pressed", state[i].selected.has(btn.label) ? "true" : "false")
        );
        updateSubmit();
      };
      optButtons.push({ el: b, label });
      opts.appendChild(b);
    });

    // "Other" renders as a peer cell in the option grid — a <label>
    // wrapper (click anywhere in the cell focuses the input) around a
    // bare text input.
    const otherWrap = document.createElement("label");
    otherWrap.className = "cloud-chat-question-otherwrap";
    const otherLabel = document.createElement("span");
    otherLabel.className = "cloud-chat-question-opt-label";
    otherLabel.textContent = "Other";
    otherWrap.appendChild(otherLabel);
    const otherInput = document.createElement("input");
    otherInput.type = "text";
    otherInput.className = "cloud-chat-question-other";
    otherInput.placeholder = "Type your own answer…";
    otherInput.maxLength = 2000;
    otherInput.oninput = () => {
      state[i].other = otherInput.value;
      // "is-filled" mirrors answerOf's trimmed test, so the picked tint
      // never shows on whitespace the card would not accept.
      otherWrap.classList.toggle("is-filled", otherInput.value.trim() !== "");
      if (!qq.multiSelect && otherInput.value.trim()) {
        // Free text replaces a picked option on single-select questions.
        state[i].selected.clear();
        optButtons.forEach((btn) => btn.el.setAttribute("aria-pressed", "false"));
      }
      updateSubmit();
    };
    otherWrap.appendChild(otherInput);
    opts.appendChild(otherWrap);
    body.appendChild(opts);
    wrap.appendChild(body);
  });

  actions.className = "cloud-chat-question-actions";
  const sendAnswer = (payload) => {
    // Same wire guard as the approval buttons: only lock the card once the
    // frame is actually on the socket (review finding #1145).
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      setStatus("Not connected — reconnecting. Try answering again in a moment.", "warn");
      return false;
    }
    ws.send(JSON.stringify({ type: "question_answer", request_id: frame.request_id, ...payload }));
    wrap.querySelectorAll("button, input").forEach((x) => {
      x.disabled = true;
    });
    return true;
  };
  submitBtn.type = "button";
  submitBtn.className = "cloud-chat-question-btn is-submit";
  submitBtn.textContent = "Submit";
  submitBtn.disabled = true;
  submitBtn.onclick = () => {
    const answers = {};
    questions.forEach((q, i) => {
      const key = String((q && q.question) || "");
      const val = answerOf(i);
      if (key && val) answers[key] = val;
    });
    if (Object.keys(answers).length) sendAnswer({ answers });
  };
  actions.appendChild(submitBtn);
  const dismissBtn = document.createElement("button");
  dismissBtn.type = "button";
  dismissBtn.className = "cloud-chat-question-btn is-dismiss";
  dismissBtn.textContent = "Dismiss";
  dismissBtn.onclick = () => sendAnswer({ dismissed: true });
  actions.appendChild(dismissBtn);
  wrap.appendChild(actions);

  // A question card is not a tool card — it ends the run above it.
  _endToolGroup();
  $("chat-messages").appendChild(wrap);
  revealWaitingCard(wrap);
}

function resolveQuestionCard(frame) {
  if (frame.request_id) {
    pendingQuestionFrames.delete(frame.request_id);
    answeredQuestionIds.add(frame.request_id);
  }
  if (_settleViaQuestionIsland(frame.request_id, frame.decision, frame.answers)) return;
  const el = frame.request_id
    ? document.querySelector(`[data-question-id="${CSS.escape(frame.request_id)}"]`)
    : null;
  if (!el) return;
  el.classList.remove("is-running");
  el.querySelectorAll("button, input").forEach((x) => {
    x.disabled = true;
  });
  const labels = {
    answered: "Answered",
    dismissed: "Dismissed",
    timeout: "Timed out",
    cancelled: "Stopped",
    unattended: "Unattended",
  };
  const answered = frame.decision === "answered";
  const actions = el.querySelector(".cloud-chat-question-actions");
  if (actions) {
    actions.textContent = "";
    const badge = document.createElement("span");
    badge.className = "cloud-chat-approval-outcome " + (answered ? "is-allow" : "is-deny");
    badge.textContent = labels[frame.decision] || frame.decision || "resolved";
    actions.appendChild(badge);
    if (answered && frame.answers && typeof frame.answers === "object") {
      // Echo what was chosen so the card reads as transcript after the
      // buttons are gone (an answer given on another device shows up too).
      // One chip per question; the answers map is keyed by question text,
      // which rides along as the chip's tooltip so a multi-question card
      // keeps each answer tied to what it answered.
      Object.entries(frame.answers).forEach(([question, val]) => {
        const chip = document.createElement("span");
        chip.className = "cloud-chat-question-answer-summary";
        chip.textContent = String(val);
        chip.title = String(question);
        actions.appendChild(chip);
      });
    }
  }
}

/** `question_answer_refused` (TEAG-214 Devin review follow-up, "Question
 *  refusal permanently disables answer controls"): the card's `sendAnswer`
 *  disables every button and input the instant it sends the WebSocket
 *  frame — correct while an answer is really in flight, but the manager can
 *  still refuse it before it ever reaches the runner (the sender was at
 *  their conversation cap). Without this, the card stayed disabled forever:
 *  no `question_resolved` broadcast was ever coming, since the runner never
 *  saw the answer. Re-enabling in place, rather than re-rendering from
 *  `pendingQuestionFrames`, keeps whatever the reader had already picked. */
function reopenQuestionCard(frame) {
  if (!frame.request_id) return;
  if (_islandQuestionIds.has(frame.request_id)) {
    document.dispatchEvent(new CustomEvent("agnes:decision-reopen", { detail: { requestId: frame.request_id } }));
    renderSystemNote(chatErrorCopy("", frame.reason), chatErrorTone("", frame.reason));
    return;
  }
  const el = document.querySelector(`[data-question-id="${CSS.escape(frame.request_id)}"]`);
  if (!el) return;
  el.querySelectorAll("button, input").forEach((x) => {
    x.disabled = false;
  });
  const submitBtn = el.querySelector(".cloud-chat-question-btn.is-submit");
  if (submitBtn) {
    // Submit stays disabled until every question has an answer again — the
    // per-question onclick/oninput handlers are what flip it back on, and
    // they were never wired to run on a plain re-enable.
    const answered = [...el.querySelectorAll(".cloud-chat-question-body")].every(
      (body) => body.querySelector('[aria-pressed="true"]') || body.querySelector(".cloud-chat-question-other").value.trim()
    );
    submitBtn.disabled = !answered;
  }
  renderSystemNote(chatErrorCopy("", frame.reason), chatErrorTone("", frame.reason));
}


function _askViaQuestionIsland(frame, questions) {
  if (!document.querySelector(DECISION_ISLAND)) return false;
  pendingQuestionFrames.set(frame.request_id, frame);
  _islandQuestionIds.add(frame.request_id);
  clearThinkingPlaceholder();
  _sealStreamingSegment();
  const slot = document.createElement("div");
  slot.className = "tailwindcss-preflight";
  slot.dataset.questionId = frame.request_id;
  slot.setAttribute("data-agnes-decision-record", "");
  slot.setAttribute("data-agnes-spa-portal", "");
  _endToolGroup();
  $("chat-messages").appendChild(slot);
  document.dispatchEvent(new CustomEvent("agnes:decision-open", {
    detail: { requestId: frame.request_id, brand: _brandName(), questions, recordSlot: slot },
  }));
  maybeScrollToBottom();
  return true;
}

function _approvalCommandText(frame) {
  let cmdText = typeof frame.command === "string" ? frame.command.trim() : "";
  if (cmdText === "{}") return "";
  if (!cmdText) return "";
  try {
    const parsed = JSON.parse(cmdText);
    if (parsed && typeof parsed === "object") return JSON.stringify(_maskSecretHeaders(parsed), null, 2);
  } catch {
    return _maskSecretHeaders(cmdText);
  }
  return cmdText;
}

function _approvalArgFacts(frame) {
  if (typeof frame.command !== "string" || !frame.command.trim().startsWith("{")) return null;
  let parsed;
  try {
    parsed = JSON.parse(frame.command);
  } catch {
    return null;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
  const facts = Object.entries(_maskSecretHeaders(parsed))
    .filter(([, v]) => v !== undefined)
    .map(([k, v]) => ({
      label: k.replace(/[_-]+/g, " ").replace(/^./, (c) => c.toUpperCase()),
      value: v === null || v === "" ? "(empty)" : typeof v === "string" ? v : JSON.stringify(v),
    }));
  return facts.length ? facts : null;
}

function _approvalIslandObject({ planText, preview, described, previewApi, cmdText, frame }) {
  if (planText) return { type: "markup", html: renderMarkdownSafe(planText) };
  if (!preview || !described) {
    const facts = frame ? _approvalArgFacts(frame) : null;
    if (facts) return { type: "facts", facts };
    return cmdText ? { type: "code", text: cmdText } : null;
  }
  if (described.kind === "action") {
    if (preview.body_format === "html" && typeof preview.body === "string" && preview.body) {
      return { type: "page", html: preview.body };
    }
    if (described.body) {
      return described.bodyFormat === "markdown"
        ? { type: "markup", html: renderMarkdownSafe(described.body) }
        : { type: "code", text: described.body };
    }
    return described.facts.length ? { type: "facts", facts: described.facts } : null;
  }
  const rendered = previewApi.render(preview, { renderMarkdown: renderMarkdownSafe, brand: _brandName() });
  rendered.querySelector(".cloud-chat-approval-preview-lead")?.remove();
  return { type: "markup", html: rendered.innerHTML };
}

function _askApprovalViaDecisionIsland(frame, { planText, preview, described, previewApi, question, buttons }) {
  if (!document.querySelector(DECISION_ISLAND)) return false;
  pendingApprovalFrames.set(frame.request_id, frame);
  _islandApprovalIds.add(frame.request_id);
  clearThinkingPlaceholder();
  _sealStreamingSegment();
  const cmdText = _approvalCommandText(frame);
  const object = _approvalIslandObject({ planText, preview, described, previewApi, cmdText, frame });
  const factsShown = object && object.type === "facts";
  const details = _approvalDetails({
    preview,
    described: described && factsShown ? Object.assign({}, described, { facts: [] }) : described,
    previewApi,
    cmdText: object && (object.type === "code" || object.type === "facts") && !preview ? "" : cmdText,
  });
  const slot = document.createElement("div");
  slot.className = "tailwindcss-preflight";
  slot.dataset.approvalId = frame.request_id;
  slot.setAttribute("data-agnes-decision-record", "");
  slot.setAttribute("data-agnes-spa-portal", "");
  _endToolGroup();
  $("chat-messages").appendChild(slot);
  const requestToolKey = frame.tool_use_id || frame.request_id;
  const inflightCard = requestToolKey ? inFlightToolCalls.get(requestToolKey) : null;
  if (inflightCard) {
    const meta = inflightCard.querySelector(".cloud-chat-tool-meta");
    if (meta) meta.textContent = "waiting for approval";
    _markIslandStepWaiting(inflightCard);
  }
  document.dispatchEvent(new CustomEvent("agnes:decision-open", {
    detail: {
      kind: "approval",
      requestId: frame.request_id,
      brand: _brandName(),
      question,
      consequences: [
        ...((described && described.warnings) || []),
        ...(described && described.kind === "action" && described.truncatedNotice ? [described.truncatedNotice] : []),
      ],
      refusal: (described && described.refusal) || undefined,
      object: object || undefined,
      detailsHtml: details ? details.querySelector(".cloud-chat-approval-details-panel").innerHTML : undefined,
      allowLabel: buttons.allow,
      denyLabel: buttons.deny,
      danger: buttons.danger,
      recordSlot: slot,
    },
  }));
  maybeScrollToBottom();
  return true;
}

function _scrollAfterPaint() {
  requestAnimationFrame(() => requestAnimationFrame(() => maybeScrollToBottom()));
}

function _settleApprovalViaDecisionIsland(frame) {
  if (!frame.request_id || !_islandApprovalIds.has(frame.request_id)) return false;
  _islandApprovalIds.delete(frame.request_id);
  document.dispatchEvent(new CustomEvent("agnes:decision-resolved", {
    detail: { requestId: frame.request_id, decision: frame.decision },
  }));
  _scrollAfterPaint();
  return true;
}

function _settleViaQuestionIsland(requestId, decision, answers) {
  if (!requestId || !_islandQuestionIds.has(requestId)) return false;
  _islandQuestionIds.delete(requestId);
  pendingQuestionFrames.delete(requestId);
  document.dispatchEvent(new CustomEvent("agnes:decision-resolved", {
    detail: { requestId, decision, answers: answers || {} },
  }));
  _scrollAfterPaint();
  return true;
}

function _clearQuestionIsland() {
  _islandQuestionIds.clear();
  _islandApprovalIds.clear();
  _clearTranscriptItems();
  document.dispatchEvent(new CustomEvent("agnes:decision-clear"));
}

document.addEventListener("agnes:decision-answer", (e) => {
  const d = e.detail || {};
  if (d.kind === "approval") {
    if (!d.requestId || !_islandApprovalIds.has(d.requestId)) return;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      setStatus("Not connected — reconnecting. Try the approval again in a moment.", "warn");
      document.dispatchEvent(new CustomEvent("agnes:decision-reopen", { detail: { requestId: d.requestId } }));
      return;
    }
    ws.send(JSON.stringify({ type: "approval_decision", request_id: d.requestId, decision: d.decision === "allow" ? "allow" : "deny" }));
    return;
  }
  if (!d.requestId || !_islandQuestionIds.has(d.requestId)) return;
  const payload = d.dismissed ? { dismissed: true } : { answers: d.answers || {} };
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    setStatus("Not connected — reconnecting. Try answering again in a moment.", "warn");
    document.dispatchEvent(new CustomEvent("agnes:decision-reopen", { detail: { requestId: d.requestId } }));
    return;
  }
  ws.send(JSON.stringify({ type: "question_answer", request_id: d.requestId, ...payload }));
});

/** The tool card, shared by the live stream and the reload path so a
 *  refresh cannot silently downgrade to a different-looking block (it used
 *  to render a flat grey `tool: <label>` box instead — same information,
 *  none of the design).
 *
 *  `status`: "running" (live, awaiting its result) or "replayed" (rebuilt
 *  from a persisted part). A replayed card now renders its real outcome:
 *  since schema v123 the part carries `state` / `result` / `is_error`, so
 *  the icon, the status edge and the result body are the recorded ones. Two
 *  things it still cannot show, because nothing persists them: the duration
 *  (neither producer puts elapsed time on the wire — the client measures it
 *  live between the two frames) and, for a pre-v123 row, any outcome at all
 *  — `state` is absent there and the card stays deliberately neutral rather
 *  than claim a success the row cannot evidence.
 *
 *  <details>/<summary> — COLLAPSED by default, a failed call included: the
 *  header line (status, name, args-or-error, timing) is the transcript trail,
 *  and one click opens the formatted args + result.
 *
 *  A failed call used to open itself, on the reasoning that its output is the
 *  diagnosis nobody knows to click for. True — but what it opened onto was the
 *  ARGS panel, so a turn with two failures led with two screens of request JSON
 *  above the answer (#1974). The diagnosis is now on the HEADER instead, in
 *  place of the args summary: the reader gets the error without a click, and
 *  the raw payload stays behind the same one expander as every other card. */
/** Human copy for a tool row's recorded approval decision (the `approval`
 *  a tool_call frame / persisted part carries once a human answered the
 *  card that gated it — manager.py::_record_approval_on_tool_call). */
const _TOOL_APPROVAL_LABELS = {
  allow: "approved by you",
  allow_session: "approved by you for this session",
  deny: "denied by you",
  timeout: "approval timed out",
  unattended: "denied — nobody could answer",
};

/** Stamp (or replace) the approval note on a tool step's header line. The
 *  step keeps the outcome AFTER the approval card above it is retired, so a
 *  reader — live or on reload — can still see which calls a human let
 *  through (issue #2161). */
function _settleIslandStep(stub, frame) {
  const result = frame.result;
  const isError =
    (typeof frame.is_error === "boolean" ? frame.is_error : _looksLikeToolError(result)) || !!_notConnectedTarget(result);
  const tool = stub.dataset.tool;
  if (_isClaimsTool(tool)) _recordFactClaimsEvidence(_asToolResultObject(result));
  const startedAt = parseFloat(stub.dataset.startedAt || "");
  _dispatchIslandStep(stub, {
    state: isError ? "error" : "done",
    elapsedMs: Number.isFinite(startedAt) ? performance.now() - startedAt : undefined,
    ..._islandStepOutcome(tool, stub._toolArgs || {}, result, isError),
  });
  const artifact = isError ? null : _artifactResultOf(tool, stub._toolArgs, result);
  if (artifact) {
    _endToolGroup("answered");
    $("chat-messages").appendChild(_buildArtifactResultCard(artifact, { undoable: true }));
  }
  maybeScrollToBottom();
}

function _stampToolCardApproval(wrap, decision) {
  if (!wrap || !decision) return;
  if (wrap.dataset.islandStep) {
    if (_TOOL_APPROVAL_LABELS[decision]) _dispatchIslandStep(wrap, { approval: _TOOL_APPROVAL_LABELS[decision] });
    return;
  }
  const label = _TOOL_APPROVAL_LABELS[decision];
  if (!label) return;
  const head = wrap.querySelector(".cloud-chat-tool-head");
  if (!head) return;
  let note = head.querySelector(".cloud-chat-tool-approval");
  if (!note) {
    note = document.createElement("span");
    // Before the timing meta / chevron, so the line still reads
    // name · outcome · timing.
    const anchor = head.querySelector(".cloud-chat-tool-meta") || head.querySelector(".cloud-chat-tool-chevron");
    if (anchor) head.insertBefore(note, anchor);
    else head.appendChild(note);
  }
  const allowed = decision === "allow" || decision === "allow_session";
  note.className = "cloud-chat-tool-approval " + (allowed ? "is-allow" : "is-deny");
  note.textContent = label;
  wrap.dataset.approval = decision;
}

function _buildToolCard({ tool, args, status, state, result, isError, approval }) {
  const wrap = document.createElement("details");
  // One status vocabulary for both paths: a replayed part's `state` maps onto
  // the same is-done / is-error classes a live result produces, so the card
  // cannot look like a different component depending on where it came from.
  let statusClass = "is-replayed";
  if (status === "running") statusClass = "is-running";
  else if (state === "output-error" || isError) statusClass = "is-error";
  else if (state === "output-available") statusClass = "is-done";
  const wrapIsError = statusClass === "is-error";
  // `--step` marks this as a trace LINE rather than a card. The class is
  // shared with the approval gate and the question card, which are surfaces
  // the reader has to act on and keep the box; a step has no box at all
  // (chat.css → "A tool-call step: a line, not a card").
  wrap.className = `cloud-chat-tool cloud-chat-tool--step ${statusClass}`;
  wrap.dataset.tool = tool || "";

  // Header line — status + tool name + args summary. Always visible, even
  // collapsed: it's a <summary>, not a body element.
  const head = document.createElement("summary");
  head.className = "cloud-chat-tool-head";
  const icon = document.createElement("span");
  icon.className = "cloud-chat-tool-icon";
  icon.setAttribute("aria-hidden", "true");
  if (status === "running") icon.appendChild(iconEl("hourglass"));
  else if (wrapIsError) icon.appendChild(iconEl("circle-alert"));
  else if (state === "output-available") icon.appendChild(iconEl("check"));
  if (icon.firstChild) head.appendChild(icon);

  // A semantic-layer lookup is the one tool call that is PROVENANCE rather
  // than plumbing: it says the answer you are reading was built on the
  // organization's agreed vocabulary, not on whatever the model assumed
  // "revenue" means. Rendered as a plain-language link to the definition
  // instead of a raw tool id, so the reader can check the wording without
  // leaving the conversation to go hunting for it.
  const definition = _definitionLookupLabel(tool);
  let name;
  if (definition) {
    name = document.createElement("a");
    name.href = definition.href;
    name.className = "cloud-chat-tool-name cloud-chat-tool-name--definition";
    name.textContent = definition.text;
    name.title = "Open your organization's definitions";
  } else {
    name = document.createElement("span");
    name.className = "cloud-chat-tool-name";
    name.textContent = _toolLabel(tool, args);
    name.title = tool || "";
  }
  head.appendChild(name);

  // Deliberately EMPTY of args. A collapsed step is one quiet line — a verb
  // and an outcome — and the whole command on it was the single longest thing
  // in a settled transcript: `agnes query "SELECT sum(total) FROM orders"` set
  // beside every row of a six-step run is most of what made the trail feel
  // crowded. The args live in the body, one click away (see _argsPanels).
  //
  // The element stays as the slot a future summary would use. It is empty on
  // every card today, a failure included: #1974 put the error message here so
  // that folding a failed card would not bury it, and that turned each failed
  // row into a full line of red prose — two of them side by side read as
  // identical, because the part that differs sits at the END of a fixed
  // "Error executing tool query: 400 Bad Request — Query error:" prefix. The
  // message was also printed TWICE the moment the card was opened, once here
  // and once in the body below. The body is now the only place it lives.
  const summary = document.createElement("span");
  summary.className = "cloud-chat-tool-summary";
  head.appendChild(summary);

  if (status === "running") {
    const meta = document.createElement("span");
    meta.className = "cloud-chat-tool-meta";
    meta.textContent = "running…";
    head.appendChild(meta);
  }

  // Chevron — the only visual cue once collapsed that this header still
  // hides a body. .cloud-chat-tool-head sets display:flex, which drops the
  // <summary>'s native disclosure marker, so the affordance has to be explicit.
  const chevron = document.createElement("span");
  chevron.className = "cloud-chat-tool-chevron";
  chevron.setAttribute("aria-hidden", "true");
  chevron.appendChild(iconEl("chevron-right"));
  head.appendChild(chevron);

  wrap.appendChild(head);
  // A replayed (or mid-turn re-delivered) call a human gated keeps its
  // decision on the line — the approval card itself is not persisted.
  if (approval) _stampToolCardApproval(wrap, approval);

  // Args — visible the moment the card is expanded. The card header is the
  // one click now; the old nested args toggle inside a collapsed card was two
  // clicks to see what a tool was asked to do.
  if (args && Object.keys(args).length > 0) {
    for (const panel of _argsPanels(args)) wrap.appendChild(panel);
  }

  // A replayed card's result, from the persisted part. Routed through the
  // SAME preview builder the live path uses in renderToolCallEnd, so a table
  // is a table and an MCP envelope is unwrapped on both paths — the card is
  // one component with one body, not two that resemble each other. `tool`
  // is passed through so a replayed `graph_claims` card gets the SAME
  // bespoke quote/document preview a live one does (see
  // _renderFactClaimsPreview) instead of a generic JSON dump.
  if (status !== "running" && result !== undefined) {
    const body = _renderToolResultPreview(result, tool, wrapIsError);
    if (body) wrap.appendChild(body);
    if (wrapIsError) _addConnectAction(wrap, result);
  }
  return wrap;
}

const _NOT_CONNECTED_RE = /You are not connected to '([^']+)'\..*?\/(?:settings|me)\/connections\?source=([A-Za-z0-9_.:-]+)/;

function _notConnectedTarget(result) {
  const text = _unwrapMcpEnvelope(result);
  if (typeof text !== "string") return null;
  const m = _NOT_CONNECTED_RE.exec(text);
  return m ? { label: m[1], sourceId: m[2] } : null;
}

function _addConnectAction(wrap, result) {
  const target = _notConnectedTarget(result);
  const head = wrap.querySelector(".cloud-chat-tool-head");
  if (!target || !head || head.querySelector(".cloud-chat-tool-connect")) return;
  const link = document.createElement("a");
  link.className = "cloud-chat-tool-connect";
  link.href = "/library?view=connections&sel=" + encodeURIComponent("mcp_source:" + target.sourceId);
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = "Connect " + target.label;
  link.addEventListener("click", (e) => e.stopPropagation());
  const anchor = head.querySelector(".cloud-chat-tool-meta") || head.querySelector(".cloud-chat-tool-chevron");
  if (anchor) head.insertBefore(link, anchor);
  else head.appendChild(link);
}

// ---------- Tool-call groups ----------------------------------------------
// A research question can open with a dozen tool calls before the answer's
// first sentence. One card per call is a readable trail; twelve stacked cards
// is two screens of machinery above the thing the reader asked for (#1974).
// So a RUN of consecutive calls — nothing but tool cards between them — folds
// into ONE collapsed <details> whose summary is the whole run ("6 steps ·
// 2 failed"). The cards themselves are unchanged, one click inside.
//
// A run of ONE is never wrapped: a lone call is already a single line, and a
// group header over it would add a click and say nothing. The group appears
// the moment a second consecutive card arrives, and adopts the first.
//
// What ENDS a run is anything that isn't another tool card — a text token
// opening a fresh bubble, an approval or question card, a system note, the end
// of the turn. That is what keeps a group meaning "these ran together, between
// these two things the agent said" rather than "every tool call of the turn".

function _buildToolGroup() {
  const group = document.createElement("details");
  group.className = "cloud-chat-tool-group";
  const head = document.createElement("summary");
  head.className = "cloud-chat-tool-group-head";
  const icon = document.createElement("span");
  icon.className = "cloud-chat-tool-group-icon";
  icon.setAttribute("aria-hidden", "true");
  head.appendChild(icon);
  const label = document.createElement("span");
  label.className = "cloud-chat-tool-group-label";
  head.appendChild(label);
  const meta = document.createElement("span");
  meta.className = "cloud-chat-tool-group-meta";
  head.appendChild(meta);
  const chevron = document.createElement("span");
  chevron.className = "cloud-chat-tool-chevron";
  chevron.setAttribute("aria-hidden", "true");
  chevron.appendChild(iconEl("chevron-right"));
  head.appendChild(chevron);
  group.appendChild(head);
  const body = document.createElement("div");
  body.className = "cloud-chat-tool-group-body";
  group.appendChild(body);
  // The settled label reads "Show N steps" / "Hide N steps", so it is a
  // function of `open` and has to be re-derived when the reader toggles it —
  // otherwise an opened group still invites you to open it.
  group.addEventListener("toggle", () => _updateToolGroupSummary(group));
  return group;
}

/** Re-derive the group header from the cards inside it. Called on every add
 *  and every result, so a live run reads as the step it is on and a settled
 *  one as what it did. The counts are READ OFF THE CARDS rather than tracked
 *  in a counter: the cards are the record, and a counter that drifts would
 *  report a run that failed as one that did not. */
function _updateToolGroupSummary(group) {
  if (!group) return;
  const body = group.querySelector(".cloud-chat-tool-group-body");
  const cards = body ? Array.from(body.children).filter((c) => c.classList.contains("cloud-chat-tool")) : [];
  const n = cards.length;
  let running = 0;
  let failed = 0;
  let unknown = 0;
  for (const c of cards) {
    if (c.classList.contains("is-running")) running++;
    else if (c.classList.contains("is-error")) failed++;
    else if (!c.classList.contains("is-done")) unknown++;
  }
  // A run the agent answered after (see `_endToolGroup`) reports what the run
  // DID, not what happened inside it. A research turn that self-corrects twice
  // and lands the answer was headed "6 steps · 3 failed" under a red alert —
  // the same mark a broken turn gets — so the trail said the turn had failed
  // while the answer sat directly under it saying otherwise (#1974, and the
  // feedback that reopened it). What changes is that the run stops being scored
  // as the turn's outcome — the count goes with the alert, because "3 failed"
  // set beside a tick and a finished answer states an intermediate as a
  // result. The failures are not hidden: every card inside keeps its own mark,
  // one click away. A run that NOTHING followed keeps both the alert and the
  // count, because there the failures are exactly what the turn amounted to.
  const recovered = group.dataset.recovered === "1" && running === 0;
  group.classList.toggle("is-running", running > 0);
  group.classList.toggle("is-error", running === 0 && failed > 0 && !recovered);
  group.classList.toggle("is-recovered", recovered && failed > 0);
  group.classList.toggle("is-done", running === 0 && failed === 0 && unknown === 0);
  const icon = group.querySelector(".cloud-chat-tool-group-icon");
  if (icon) {
    // A pre-v123 replayed card records no outcome, so a group holding one
    // shows NO status icon rather than a tick it cannot evidence — the same
    // rule the individual card follows.
    if (running > 0) icon.replaceChildren(iconEl("hourglass"));
    else if (failed > 0 && !recovered) icon.replaceChildren(iconEl("circle-alert"));
    else if (unknown === 0 || recovered) icon.replaceChildren(iconEl("check"));
    else icon.replaceChildren();
  }
  const steps = `${n} step${n === 1 ? "" : "s"}`;
  const label = group.querySelector(".cloud-chat-tool-group-label");
  if (label) {
    // Live: the name of the call in progress, so a collapsed group still says
    // what is happening right now. Settled: the size of the run.
    //
    // The last RUNNING card, not simply the last card. Calls can settle out of
    // order, so once the newest one finished while an earlier one was still
    // going, "last card" named a step that was already done while the group
    // still read as running. (Copilot review on #1985.)
    let active = null;
    for (let i = n - 1; i >= 0; i--) {
      if (cards[i].classList.contains("is-running")) {
        active = cards[i];
        break;
      }
    }
    const activeName = active ? active.querySelector(".cloud-chat-tool-name") : null;
    // Settled, the label is the CONTROL and says what clicking it does —
    // "Show 6 steps" / "Hide 6 steps" — because with the box gone there is
    // nothing else on the line that looks clickable. Live, it stays the name
    // of the step in progress: a run still going has something better to say
    // than how to fold it.
    label.textContent = activeName ? activeName.textContent : `${group.open ? "Hide" : "Show"} ${steps}`;
  }
  const meta = group.querySelector(".cloud-chat-tool-group-meta");
  if (meta) meta.textContent = running > 0 ? steps : failed > 0 && !recovered ? `${failed} failed` : "";
}

/** Put a tool card in the stream, folding it together with the card before it
 *  when that card is still the last thing in the stream. */
function _appendToolCard(wrap) {
  const stream = $("chat-messages");
  // The open group only counts while it is still the LAST thing in the stream.
  // `_endToolGroup` is called from every appender that knows about runs, but
  // the preview paths append an assistant article without going through any of
  // them — and a card then dropped into the older group would jump visually
  // back above that article. Tail-checked rather than fixed at those two call
  // sites, so a future appender cannot reintroduce it. (Copilot review
  // on #1985.)
  if (_currentToolGroup && stream.lastElementChild !== _currentToolGroup) _endToolGroup();
  if (_currentToolGroup) {
    _currentToolGroup.querySelector(".cloud-chat-tool-group-body").appendChild(wrap);
    _updateToolGroupSummary(_currentToolGroup);
    return;
  }
  // Second consecutive card: build the group in the first card's place and
  // move it inside, so the run reads as one block from the outside.
  if (_looseToolCard && _looseToolCard.parentNode === stream && stream.lastElementChild === _looseToolCard) {
    const group = _buildToolGroup();
    stream.insertBefore(group, _looseToolCard);
    const body = group.querySelector(".cloud-chat-tool-group-body");
    body.appendChild(_looseToolCard);
    body.appendChild(wrap);
    _currentToolGroup = group;
    _looseToolCard = null;
    _updateToolGroupSummary(group);
    return;
  }
  stream.appendChild(wrap);
  _looseToolCard = wrap;
}

/** Close the open run. Anything appended after this starts a new one.
 *
 *  `reason` is "answered" when what closed the run is the agent's own prose.
 *  That is the one fact separating "some steps failed and the turn went on"
 *  from "the turn broke": a run the agent wrote an answer after is a run it
 *  absorbed. See `_updateToolGroupSummary` for what the header does with it. */
function _endToolGroup(reason) {
  if (_islandRun) {
    if (reason === "answered") {
      document.dispatchEvent(new CustomEvent("agnes:transcript-run-update", { detail: { id: _islandRun.id, recovered: true } }));
    }
    _islandRun = null;
  }
  if (reason === "answered" && _currentToolGroup) {
    _currentToolGroup.dataset.recovered = "1";
    _updateToolGroupSummary(_currentToolGroup);
  }
  _currentToolGroup = null;
  _looseToolCard = null;
}

/** Fold every run of two or more consecutive tool cards in `nodes` into a
 *  group, preserving order. The reload twin of the live path above — a
 *  refresh must not turn one compact group back into a wall of cards. */
function _groupConsecutiveToolCards(nodes) {
  const out = [];
  let run = [];
  //: What ENDED the run, on reload: a text bubble is an <article>, while a
  //: system note, an approval and a question card are all divs. Same question
  //: the live path answers with `_endToolGroup("answered")` — did the agent
  //: go on to say something — asked of the node that terminated the run
  //: instead of the token that would have opened it.
  const flush = (endedBy) => {
    if (run.length < 2) {
      out.push(...run);
    } else {
      const group = _buildToolGroup();
      const body = group.querySelector(".cloud-chat-tool-group-body");
      for (const card of run) body.appendChild(card);
      if (endedBy && endedBy.tagName === "ARTICLE") group.dataset.recovered = "1";
      _updateToolGroupSummary(group);
      out.push(group);
    }
    run = [];
  };
  for (const node of nodes) {
    if (node && node.classList && node.classList.contains("cloud-chat-tool")) run.push(node);
    else {
      flush(node);
      out.push(node);
    }
  }
  // Nothing followed the last run — the turn simply ended, which is not an
  // answer. A run that failed here keeps its alert.
  flush(null);
  return out;
}

const _STEP_PAST = {
  Reading: "Read",
  Running: "Ran",
  Writing: "Wrote",
  Editing: "Edited",
  Listing: "Listed",
  Proposing: "Proposed",
  Searching: "Searched",
  Delegating: "Delegated",
  Fetching: "Fetched",
  Planning: "Planned",
  Entering: "Entered",
  Presenting: "Presented",
  Querying: "Queried",
  Sampling: "Sampled",
  Snapshotting: "Snapshotted",
  Browsing: "Browsed",
  Syncing: "Synced",
  Checking: "Checked",
  Creating: "Created",
  Publishing: "Published",
};

const _STEP_LABELS = {
  query: ["Querying data", "Queried data"],
  catalog: ["Reading the data catalog", "Read the data catalog"],
  schema: ["Reading a table schema", "Read a table schema"],
  describe: ["Sampling table rows", "Sampled table rows"],
  get_schema: ["Reading a table schema", "Read a table schema"],
  artifact_create: ["Creating an artifact", "Created an artifact"],
  artifact_update: ["Publishing a new version", "Published a new version"],
  artifact_get: ["Reading an artifact", "Read an artifact"],
  artifact_read: ["Reading an artifact", "Read an artifact"],
  artifact_list: ["Listing artifacts", "Listed artifacts"],
  glossary_search: ["Checking your glossary", "Checked your glossary"],
  glossary_get: ["Reading a glossary term", "Read a glossary term"],
  get_semantic_context: ["Reading metric definitions", "Read metric definitions"],
  metrics_list: ["Listing metrics", "Listed metrics"],
  metric_get: ["Reading a metric definition", "Read a metric definition"],
  knowledge_search: ["Searching your knowledge", "Searched your knowledge"],
  collections_search: ["Searching your documents", "Searched your documents"],
  crm_search_accounts: ["Searching CRM accounts", "Searched CRM accounts"],
  crm_search_opportunities: ["Searching CRM opportunities", "Searched CRM opportunities"],
  crm_pipeline: ["Reading the sales pipeline", "Read the sales pipeline"],
};

function _queriedTable(tool, args) {
  const bare = _plainToolName(tool);
  const sql =
    bare === "query" && args && typeof args.sql === "string"
      ? args.sql
      : bare === "Bash" && args && typeof args.command === "string" && /^\s*agnes query\b/.test(args.command) &&
          !/&&|\|\||[;|]/.test(args.command.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, ""))
        ? args.command
        : "";
  const m = /\bfrom\s+([A-Za-z0-9_."]+)/i.exec(sql);
  if (!m) return "";
  const name = m[1].replace(/"/g, "").split(".").pop();
  return name && name.length <= 60 ? name : "";
}

function _stepLabels(tool, args) {
  const definition = _definitionLookupLabel(tool);
  if (definition) return { present: definition.text, past: definition.text, href: definition.href };
  const table = _queriedTable(tool, args);
  if (table) return { present: `Querying ${table}`, past: `Queried ${table}` };
  const bare = _plainToolName(tool);
  if (Object.prototype.hasOwnProperty.call(_STEP_LABELS, bare)) {
    const [present, past] = _STEP_LABELS[bare];
    return { present, past };
  }
  if (bare === "Bash") {
    const cmd = args && typeof args.command === "string" ? args.command : "";
    if (/&&|\|\||;|\|/.test(cmd)) return { present: "Running a command", past: "Ran a command" };
  }
  const label = _toolLabel(tool, args);
  const m = /^(\S+)(.*)$/.exec(label);
  if (m && Object.prototype.hasOwnProperty.call(_STEP_PAST, m[1])) return { present: label, past: _STEP_PAST[m[1]] + m[2] };
  if (Object.prototype.hasOwnProperty.call(_TOOL_LABELS, bare)) return { present: label, past: label };
  return { present: `Using ${label}`, past: `Used ${label}` };
}

function _islandStepsReady() {
  return !!document.querySelector(TRANSCRIPT_ISLAND);
}

let _islandRun = null;
let _islandStepSeq = 0;

function _islandOpenRun({ live }) {
  const item = _transcriptSlot();
  if (!item) return null;
  document.dispatchEvent(new CustomEvent("agnes:transcript-run", { detail: { id: item.id, slot: item.slot, live } }));
  _followTranscriptSlot(item.slot);
  return item;
}

function _islandRunForLiveStep() {
  const stream = $("chat-messages");
  if (_islandRun && stream.lastElementChild === _islandRun.slot) return _islandRun;
  _endToolGroup();
  const run = _islandOpenRun({ live: true });
  if (!run) return null;
  stream.appendChild(run.slot);
  _islandRun = run;
  return run;
}

function _islandStepStub(runId, tool, args) {
  const stub = document.createElement("div");
  stub.dataset.islandStep = `step-${++_islandStepSeq}`;
  stub.dataset.islandRun = runId;
  stub.dataset.tool = tool || "";
  stub.dataset.startedAt = String(performance.now());
  stub._toolArgs = args;
  return stub;
}

function _dispatchIslandStep(stub, detail) {
  document.dispatchEvent(new CustomEvent("agnes:transcript-step", {
    detail: { runId: stub.dataset.islandRun, stepId: stub.dataset.islandStep, ...detail },
  }));
  requestAnimationFrame(() => maybeScrollToBottom());
}

function _markIslandStepWaiting(card) {
  if (card && card.dataset && card.dataset.islandStep) _dispatchIslandStep(card, { approval: "waiting for your OK" });
}

function _islandStepOutcome(tool, args, result, isError) {
  const resultNode = result === undefined ? null : _renderToolResultPreview(result, tool, isError);
  const inputNodes = args && Object.keys(args).length > 0 ? _argsPanels(args) : [];
  const target = isError ? _notConnectedTarget(result) : null;
  let errorText = target ? `${target.label} isn't connected for you yet.` : "";
  if (isError && !errorText) {
    const text = _unwrapMcpEnvelope(result);
    errorText = typeof text === "string" ? _plainStepError(text.trim().split("\n")[0]).slice(0, 300) : "";
  }
  return {
    resultNode,
    inputNodes,
    errorText: errorText || undefined,
    connect: target ? { label: `Connect ${target.label}`, href: `/library?view=connections&sel=${encodeURIComponent("mcp_source:" + target.sourceId)}` } : undefined,
  };
}

const _STEP_ERROR_PREFIX_RE = /^(error executing tool \S+:|error:|\d{3} [a-z ]+ —|[a-z ]*error:)\s*/i;

function _plainStepError(line) {
  let text = line;
  for (let i = 0; i < 6; i++) {
    const next = text.replace(_STEP_ERROR_PREFIX_RE, "");
    if (next === text) break;
    text = next;
  }
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : line;
}

function _islandRecordStep(runId, part) {
  const stub = _islandStepStub(runId, part.tool, part.args || {});
  const isError =
    part.is_error === true || part.state === "output-error" || (Object.prototype.hasOwnProperty.call(part, "result") && !!_notConnectedTarget(part.result));
  const state = isError ? "error" : part.state === "output-available" ? "done" : "unknown";
  const hasResult = Object.prototype.hasOwnProperty.call(part, "result");
  _dispatchIslandStep(stub, {
    tool: part.tool,
    ..._stepLabels(part.tool, part.args || {}),
    state,
    approval: typeof part.approval === "string" ? _TOOL_APPROVAL_LABELS[part.approval] : undefined,
    ..._islandStepOutcome(part.tool, part.args || {}, hasResult ? part.result : undefined, isError),
  });
}

function renderToolCallStart(frame) {
  clearThinkingPlaceholder();
  // The card lands AFTER the streamed text so far and any further text
  // belongs below it — seal the streaming bubble first (#1504: the
  // transcript keeps the frame order, text → card → text).
  _sealStreamingSegment();
  const run = _islandStepsReady() ? _islandRunForLiveStep() : null;
  if (run) {
    const stub = _islandStepStub(run.id, frame.tool, frame.args);
    inFlightToolCalls.set(_toolCallId(frame), stub);
    _currentTurnToolCards.push(stub);
    _dispatchIslandStep(stub, {
      tool: frame.tool,
      ..._stepLabels(frame.tool, frame.args || {}),
      state: "running",
      startedAt: Date.now(),
      approval: typeof frame.approval === "string"
        ? _TOOL_APPROVAL_LABELS[frame.approval]
        : _pendingApprovalForTool(_toolCallId(frame))
          ? "waiting for your OK"
          : undefined,
    });
    maybeScrollToBottom();
    setTurnInFlight(true);
    return;
  }
  const wrap = _buildToolCard({
    tool: frame.tool,
    args: frame.args,
    status: "running",
    // A mid-turn reconnect replays the buffered call; if a human already
    // answered its approval card, the manager stamped the decision on it.
    approval: typeof frame.approval === "string" ? frame.approval : undefined,
  });
  wrap.dataset.startedAt = String(performance.now());
  wrap._toolArgs = frame.args;
  _appendToolCard(wrap);
  inFlightToolCalls.set(_toolCallId(frame), wrap);
  // Its approval card may already be up (card-first order): say so now,
  // since that card's own lookup ran before this row existed.
  if (_pendingApprovalForTool(_toolCallId(frame))) {
    const meta = wrap.querySelector(".cloud-chat-tool-meta");
    if (meta) meta.textContent = "waiting for approval";
  }
  _currentTurnToolCards.push(wrap);
  maybeScrollToBottom();
  // A running tool proves a running turn — belt and braces for a reattach
  // whose `ready` verdict was wrong, or arrived before the turn restarted.
  setTurnInFlight(true);
}

//: Where a duration stops being noise and starts being the reason the reader
//: waited. Two seconds is under the point a person reports something as slow
//: and well over the point they stop caring — a `query` against a warm local
//: parquet lands in the low hundreds of ms, so the everyday call says nothing
//: and a remote scan or a sandbox command says what it cost.
const _TOOL_SLOW_MS = 2000;

function renderToolCallEnd(frame) {
  const id = _toolCallId(frame);
  const wrap = inFlightToolCalls.get(id);
  if (!wrap) return;
  inFlightToolCalls.delete(id);
  if (wrap.dataset.islandStep) {
    _settleIslandStep(wrap, frame);
    return;
  }

  // Status update — error/cancel surfaced; otherwise success.
  const result = frame.result;
  // The producer's own verdict wins when it sent one (`is_error`, emitted by
  // both the native runner and the engine provider). _looksLikeToolError is
  // the fallback for a frame without it — a heuristic over the payload text,
  // which silently passed real failures whose message starts anywhere other
  // than "error"/"traceback" ("Catalog Error: Table … does not exist").
  const isError = typeof frame.is_error === "boolean" ? frame.is_error : _looksLikeToolError(result);
  wrap.classList.remove("is-running");
  wrap.classList.add(isError ? "is-error" : "is-done");
  // A failed card stays COLLAPSED, like every other. What marks it is the
  // triangle and the danger edge; the message itself is in the body, behind
  // the same expander as the args (see _buildToolCard's note).
  const icon = wrap.querySelector(".cloud-chat-tool-icon");
  if (icon) icon.replaceChildren(iconEl(isError ? "circle-alert" : "check"));

  // Timing meta — "running…" → a duration, but ONLY a duration worth reading.
  //
  // A tool call's elapsed time is information entirely in its tail. "348ms"
  // answers no question a reader of a chat transcript has: they are not tuning
  // the agent, and every row carrying one turned the trail into a column of
  // numbers nobody reads. "12.4s" answers a real one — why the turn took as
  // long as it did, and which step to blame. So the number appears when it is
  // the answer to that question and is dropped otherwise; the icon already
  // says the call finished, which is what the sub-second case was reduced to
  // saying twice.
  //
  // The element is REMOVED rather than blanked: it sits in a flex row with a
  // gap, so an empty span still spends the gap and leaves the chevron floating
  // away from the name.
  const meta = wrap.querySelector(".cloud-chat-tool-meta");
  if (meta) {
    const startedAt = parseFloat(wrap.dataset.startedAt || "");
    const elapsedMs = Number.isFinite(startedAt) ? performance.now() - startedAt : NaN;
    if (elapsedMs >= _TOOL_SLOW_MS) meta.textContent = `${(elapsedMs / 1000).toFixed(1)}s`;
    else meta.remove();
  }

  // Result body — the new bit. Picks a preview shape based on the
  // payload: tabular → mini-table; string → snippet; everything else
  // → JSON code block. Full payload is always reachable via the
  // "Show full result" toggle even if the preview is truncated.
  //
  // `wrap.dataset.tool` is the tool name: `_buildToolCard` stamped it at
  // tool_call time (a stored pre-#3040 result frame may carry the call id in
  // `frame.tool`, so the card's stamp stays the source here). Facts-graph evidence (graph_claims only — search/
  // neighbors carry no document identifiers) is recorded here too, once per
  // result, for the end-of-turn scope-line footer (see
  // _recordFactClaimsEvidence / finalizeAssistantMessage).
  const toolName = wrap.dataset.tool;
  if (_isClaimsTool(toolName)) {
    _recordFactClaimsEvidence(_asToolResultObject(result));
  }
  const body = _renderToolResultPreview(result, toolName, isError);
  if (body) wrap.appendChild(body);
  if (isError) _addConnectAction(wrap, result);

  // The group header counts running / failed off its cards, so it has to be
  // recomputed the moment one of them settles.
  _updateToolGroupSummary(wrap.closest(".cloud-chat-tool-group"));

  maybeScrollToBottom();
  const artifact = isError ? null : _artifactResultOf(toolName, wrap._toolArgs, result);
  if (artifact) {
    _endToolGroup();
    $("chat-messages").appendChild(_buildArtifactResultCard(artifact, { undoable: true }));
    maybeScrollToBottom();
  }
}

const _ARTIFACT_RESULT_TOOLS = new Set(["artifact_create", "artifact_update"]);
const _ARTIFACT_FRAME_W = 1280;
const _ARTIFACT_FRAME_H = 720;

const _ARTIFACT_TOOL_SERVERS = ["mcp__agnes__", "mcp__host__"];

function _isArtifactReaderUrl(url) {
  if (typeof url !== "string" || !/^https?:\/\/[^/]+\/p\/[A-Za-z0-9_-]+\/?$/.test(url)) return false;
  if (url.startsWith("https://")) return true;
  try { return !!_artifactReaderOrigin && new URL(url).origin === _artifactReaderOrigin; } catch (_) { return false; }
}

function _artifactResultOf(toolName, args, result) {
  if (typeof toolName !== "string" || !_ARTIFACT_TOOL_SERVERS.some((prefix) => toolName.startsWith(prefix))) return null;
  const tool = _bareToolName(toolName);
  if (!_ARTIFACT_RESULT_TOOLS.has(tool)) return null;
  const parsed = _asToolResultObject(result);
  const out = parsed && typeof parsed === "object" && Array.isArray(parsed.content) ? _unwrapMcpEnvelope(parsed) : parsed;
  if (!out || typeof out !== "object") return null;
  const url = _isArtifactReaderUrl(out.url) ? out.url.replace(/\/+$/, "") : "";
  const created = tool === "artifact_create";
  const id = created ? out.id : out.artifact_id;
  const version = created ? out.head_version : out.number;
  if (!url || typeof id !== "string" || !id || !Number.isInteger(version) || version < 1) return null;
  const title = (typeof out.title === "string" && out.title) || (args && typeof args.title === "string" && args.title) || "Untitled artifact";
  return {
    id,
    version,
    url,
    title,
    created,
    visibility: out.visibility,
    audience: out.instance_audience,
  };
}

function _artifactAudienceLabel(item) {
  if (item.visibility === "public") return "Anyone with the link";
  if (item.created && item.audience !== "everyone") return "Only you";
  return "";
}

function _buildArtifactResultCard(item, { undoable = false } = {}) {
  const transcriptItem = _transcriptSlot();
  if (transcriptItem) {
    document.dispatchEvent(new CustomEvent("agnes:transcript-artifact", {
      detail: { id: transcriptItem.id, slot: transcriptItem.slot, artifact: item, undoable },
    }));
    _followTranscriptSlot(transcriptItem.slot);
    return transcriptItem.slot;
  }
  const card = document.createElement("section");
  card.className = "cloud-chat-artifact-result";
  card.dataset.artifactId = item.id;

  card.classList.toggle("is-compact", !item.created);
  const frameLink = document.createElement("a");
  frameLink.className = "cloud-chat-artifact-result-frame";
  frameLink.href = item.url;
  frameLink.target = "_blank";
  frameLink.rel = "noopener";
  frameLink.setAttribute("aria-label", `Open ${item.title}`);
  const placeholder = document.createElement("span");
  placeholder.className = "cloud-chat-artifact-result-placeholder";
  placeholder.appendChild(iconEl("file-text"));
  frameLink.appendChild(placeholder);
  if (item.created) card.appendChild(frameLink);

  const bar = document.createElement("div");
  bar.className = "cloud-chat-artifact-result-bar";
  const text = document.createElement("div");
  text.className = "cloud-chat-artifact-result-text";
  const name = document.createElement("a");
  name.className = "cloud-chat-artifact-result-title";
  name.href = item.url;
  name.target = "_blank";
  name.rel = "noopener";
  name.textContent = item.title;
  text.appendChild(name);
  const meta = document.createElement("span");
  meta.className = "cloud-chat-artifact-result-meta";
  const audience = _artifactAudienceLabel(item);
  meta.textContent = [item.created ? "New artifact" : `Version ${item.version}`, audience].filter(Boolean).join(" · ");
  text.appendChild(meta);
  bar.appendChild(text);

  const actions = document.createElement("div");
  actions.className = "cloud-chat-artifact-result-actions";
  const open = document.createElement("a");
  open.className = "btn btn-secondary btn-sm";
  open.href = item.url;
  open.target = "_blank";
  open.rel = "noopener";
  open.append(iconEl("external-link"), document.createTextNode("Open"));
  actions.appendChild(open);
  if (item.created && undoable) {
    const undo = document.createElement("button");
    undo.type = "button";
    undo.className = "btn btn-ghost btn-sm";
    undo.textContent = "Undo";
    undo.title = "Move it to the trash. You can restore it.";
    undo.onclick = () => _undoArtifactCreate(card, item, undo);
    actions.appendChild(undo);
  } else if (!item.created) {
    const history = document.createElement("a");
    history.className = "btn btn-ghost btn-sm";
    history.href = `/artifacts/${encodeURIComponent(item.id)}#pd-versions`;
    history.target = "_blank";
    history.rel = "noopener";
    history.textContent = "Versions";
    actions.appendChild(history);
  }
  bar.appendChild(actions);
  card.appendChild(bar);

  if (item.created) _whenNearView(frameLink, () => _loadArtifactResultFrame(frameLink, item));
  return card;
}

function _whenNearView(node, load) {
  if (typeof IntersectionObserver === "undefined") {
    load();
    return;
  }
  const observer = new IntersectionObserver(
    (entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      observer.disconnect();
      load();
    },
    { root: $("chat-messages"), rootMargin: "400px 0px" },
  );
  observer.observe(node);
}

async function _loadArtifactResultFrame(box, item) {
  let code = null;
  try {
    const res = await api(`/api/artifacts/${encodeURIComponent(item.id)}/embed-codes`, {
      method: "POST",
      body: JSON.stringify({ versions: [item.version] }),
    });
    code = res && res.codes ? res.codes[String(item.version)] : null;
  } catch (err) {
    if (err && err.status === 404) _markArtifactResultGone(box.closest(".cloud-chat-artifact-result"));
    code = null;
  }
  if (!box.isConnected) return;
  if (!code) {
    box.querySelector(".cloud-chat-artifact-result-placeholder")?.append(document.createTextNode("Preview not available. Open it to see it."));
    return;
  }
  const frame = document.createElement("iframe");
  frame.className = "cloud-chat-artifact-result-iframe";
  frame.title = `Preview of ${item.title}`;
  frame.tabIndex = -1;
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.setAttribute("aria-hidden", "true");
  frame.width = String(_ARTIFACT_FRAME_W);
  frame.height = String(_ARTIFACT_FRAME_H);
  frame.src = `${item.url}/v/${item.version}/embed?c=${encodeURIComponent(code)}`;
  frame.addEventListener("load", () => box.classList.add("is-loaded"), { once: true });
  const fit = () => {
    const scale = box.clientWidth / _ARTIFACT_FRAME_W;
    if (scale > 0) frame.style.transform = `scale(${scale})`;
  };
  fit();
  if (typeof globalThis.ResizeObserver !== "undefined") {
    const resizer = new ResizeObserver(() => {
      if (!box.isConnected) {
        resizer.disconnect();
        return;
      }
      fit();
    });
    resizer.observe(box);
  }
  box.appendChild(frame);
}

function _markArtifactResultGone(card) {
  if (!card || card.classList.contains("is-undone")) return;
  card.classList.add("is-gone");
  const meta = card.querySelector(".cloud-chat-artifact-result-meta");
  if (meta) meta.textContent = "No longer available";
  card.querySelector(".cloud-chat-artifact-result-actions")?.replaceChildren();
}

async function _undoArtifactCreate(card, item, button) {
  button.disabled = true;
  try {
    await api(`/api/artifacts/${encodeURIComponent(item.id)}`, { method: "DELETE" });
  } catch (_e) {
    button.disabled = false;
    renderSystemNote("The artifact could not be moved to the trash. Try again, or delete it from Artifacts.", "warn");
    return;
  }
  card.classList.add("is-undone");
  const meta = card.querySelector(".cloud-chat-artifact-result-meta");
  if (meta) meta.textContent = "Moved to the trash";
  const actions = card.querySelector(".cloud-chat-artifact-result-actions");
  if (!actions) return;
  const restore = document.createElement("button");
  restore.type = "button";
  restore.className = "btn btn-secondary btn-sm";
  restore.textContent = "Restore";
  restore.onclick = async () => {
    restore.disabled = true;
    try {
      await api(`/api/artifacts/${encodeURIComponent(item.id)}/restore`, { method: "POST" });
    } catch (_e) {
      restore.disabled = false;
      renderSystemNote("The artifact could not be restored. Try again from Artifacts → Trash.", "warn");
      return;
    }
    card.replaceWith(_buildArtifactResultCard(item, { undoable: true }));
  };
  actions.replaceChildren(restore);
}

/** Fold every tool-call card of the turn that just ended back down to its
 *  header line. Cards start collapsed now, so this mostly restores the ones
 *  the user (or an error) expanded mid-turn. Called once per turn, from each
 *  of handleFrame's terminal cases (done / cancelled / error /
 *  confirmation_required) — a turn that stops for any reason leaves behind
 *  the same settled transcript: the answer (or note) plus a scannable trail
 *  of "what ran", not an expanded dump of every stdout/stderr sitting under
 *  the finished answer. Each card's own <details> toggle still opens it
 *  back up on click.
 *
 *  A FAILED card folds with the rest. It used to be exempt, because its
 *  output was the thing the reader needed and folding it put the diagnosis
 *  behind a click nobody knows to make. #1974 answered that by copying the
 *  message onto the header line, which cost more than it bought: a wall of
 *  red prose whose distinguishing half was past the ellipsis, printed twice
 *  over on an open card. The message is in the body only, and what the
 *  collapsed line carries is the triangle — the group header above it already
 *  says how many steps failed, which is the count a reader scans for.
 *
 *  Runs fold too: the group is the compact form of the whole trail, so a
 *  settled turn is one line per run rather than one per call. */
function _collapseFinishedToolCalls() {
  document.dispatchEvent(new CustomEvent("agnes:transcript-runs-settle"));
  _scrollAfterPaint();
  const groups = new Set();
  for (const wrap of _currentTurnToolCards) {
    wrap.open = false;
    const group = wrap.closest(".cloud-chat-tool-group");
    if (group) groups.add(group);
  }
  for (const group of groups) {
    group.open = false;
    _updateToolGroupSummary(group);
  }
  // A call that never got its result frame — the turn was cancelled, errored
  // or hit its budget while the tool was still out. Both the card and the
  // in-flight map went on claiming it was running for the rest of the
  // session: the card kept "running…" under a finished transcript, and the
  // map kept an entry nobody would ever delete. The second one is what made
  // this belong to #2156 — `_turnShowsItsOwnActivity` reads that map and that
  // class, so one interrupted call would have suppressed the activity
  // indicator for every later turn in the conversation. Per-turn bookkeeping,
  // reset where the turn ends.
  for (const wrap of inFlightToolCalls.values()) {
    wrap.classList.remove("is-running");
    const icon = wrap.querySelector(".cloud-chat-tool-icon");
    if (icon) icon.replaceChildren(iconEl("ban"));
    const meta = wrap.querySelector(".cloud-chat-tool-meta");
    // Not an error: the call did not fail, the turn stopped around it. Same
    // distinction the group summary already draws for absorbed failures.
    if (meta) meta.textContent = "did not finish";
    _updateToolGroupSummary(wrap.closest(".cloud-chat-tool-group"));
  }
  inFlightToolCalls.clear();
  // Same rule for a decision card the turn died under. The server normally
  // resolves these itself (`approval_resolved` with decision "cancelled"
  // arrives before the terminal frame, and resolveApprovalCard/
  // resolveQuestionCard settle the card), so this is usually a no-op — but
  // `_turnShowsItsOwnActivity` reads that same `is-running` class, so a
  // resolution that never comes would silence the activity indicator for the
  // rest of the conversation. Stop claiming a pending decision, and disable
  // controls that answer a turn nobody is listening to any more. Deliberately
  // no outcome badge: what the decision WAS is resolveApprovalCard's to say,
  // from the server's own frame, and inventing one here would be a worse lie
  // than the one being fixed.
  for (const id of [..._islandQuestionIds]) _settleViaQuestionIsland(id, "cancelled", null);
  for (const id of [..._islandApprovalIds]) {
    pendingApprovalFrames.delete(id);
    answeredApprovalIds.add(id);
    _settleApprovalViaDecisionIsland({ request_id: id, decision: "cancelled" });
  }
  for (const card of document.querySelectorAll(
    ".cloud-chat-approval.is-running, .cloud-chat-question.is-running",
  )) {
    card.classList.remove("is-running");
    card.querySelectorAll("button, input").forEach((x) => { x.disabled = true; });
  }
  _endToolGroup();
  _currentTurnToolCards = [];
  // Defensive: the normal path resets facts-turn evidence inside
  // `renderFactsScopeLine` once it has been read. A turn that ends WITHOUT
  // ever reaching `finalizeAssistantMessage` (cancelled/error/confirmation_
  // required before any assistant text) would otherwise leak this turn's
  // tally into the next one's footer — a no-op when already empty.
  _resetFactsTurnEvidence();
}

/** Heuristic: a stringified tool error coming back from the agent SDK
 *  often starts with "error:" / "Error:" or contains "is_error":true
 *  when it's a JSON object. Best-effort — we just need a signal to
 *  switch the icon. */
function _looksLikeToolError(result) {
  if (result == null) return false;
  if (typeof result === "string") {
    const head = result.trim().slice(0, 12).toLowerCase();
    return head.startsWith("error") || head.startsWith("traceback");
  }
  if (typeof result === "object") {
    if (result.is_error === true) return true;
    if (typeof result.error === "string" && result.error.length > 0) return true;
  }
  return false;
}

/** {content: [{type:"text", text}, …]} — the MCP result envelope
 *  (the kai-agent provider delivers it verbatim; the sandbox runner
 *  usually pre-joins). The reader cares about the payload, not the
 *  envelope: join the text blocks, and if the joined text is itself
 *  JSON hand back the parsed value, so it renders as formatted JSON —
 *  or even a table — instead of a string-in-a-string with escaped
 *  newlines. A result that arrives as a JSON *string* is inspected too
 *  — handleFrame's parse is a local for the preview-directive check and
 *  never reaches this layer.
 *
 *  Narrowly scoped on purpose: a string is only replaced when it turns
 *  out to BE an envelope. A JSON string that is anything else (a tool
 *  returning `agnes … --json` output, say) is handed back verbatim so it
 *  keeps its existing string/markdown rendering — parsing every
 *  JSON-shaped string here would quietly re-route unrelated tools
 *  through the table/JSON panel, which is a bigger behaviour change than
 *  this function is for. */
function _unwrapMcpEnvelope(result) {
  if (typeof result === "string") {
    let parsed;
    try {
      parsed = JSON.parse(result);
    } catch (_e) {
      return result;
    }
    // Only an envelope earns the substitution; everything else keeps the
    // string it arrived as.
    if (!parsed || typeof parsed !== "object" || !Array.isArray(parsed.content)) return result;
    result = parsed;
  }
  if (!result || typeof result !== "object" || !Array.isArray(result.content)) return result;
  if (result.content.length === 0) return result;
  if (!result.content.every((b) => b && b.type === "text" && typeof b.text === "string")) {
    return result;
  }
  const text = result.content.map((b) => b.text).join("\n");
  try {
    return JSON.parse(text);
  } catch (_e) {
    return text;
  }
}

/** Best-effort "give me the parsed JSON object" for a tool result,
 *  regardless of which of the three shapes it arrived in: an already-parsed
 *  object, a genuine `{content:[{type:"text",text}]}` MCP envelope (handled
 *  by `_unwrapMcpEnvelope`), or — the shape the runner's own comment on the
 *  `tool_result` case above documents — a raw JSON STRING with no envelope
 *  at all (the runner already joined the content blocks server-side).
 *  `_unwrapMcpEnvelope` alone leaves that third shape as a string (it only
 *  substitutes when it recognizes an envelope), which is fine for the
 *  generic preview but wrong for a shape-checking caller like
 *  `_renderFactClaimsPreview`, so this tries a direct parse FIRST. Returns
 *  the original value unchanged if neither path yields an object. */
function _asToolResultObject(result) {
  if (typeof result === "string") {
    try {
      const parsed = JSON.parse(result);
      if (parsed && typeof parsed === "object") return parsed;
    } catch (_e) {
      /* not JSON */
    }
  }
  return _unwrapMcpEnvelope(result);
}

/** Node-graph evidence gathered from `graph_claims` tool results during the
 *  turn in progress — the ONLY fact tool whose response names documents
 *  (`graph_search`/`graph_neighbors` don't carry document identifiers, so
 *  they contribute nothing here). Read once at the end of the turn by
 *  `renderFactsScopeLine` and reset there — see its docstring for the full
 *  mechanism and its honesty note. */
let _turnFactDocumentIds = new Set();
let _turnFactCollectionIds = new Set();

function _resetFactsTurnEvidence() {
  _turnFactDocumentIds = new Set();
  _turnFactCollectionIds = new Set();
}

function _recordFactClaimsEvidence(result) {
  if (!result || typeof result !== "object" || !Array.isArray(result.claims)) return;
  for (const claim of result.claims) {
    if (claim && claim.corpus_file_id) _turnFactDocumentIds.add(claim.corpus_file_id);
    if (claim && claim.corpus_id) _turnFactCollectionIds.add(claim.corpus_id);
  }
}

/** The `graph_claims` tool result's bespoke preview (design doc §13.2
 *  "Chat"): each claim's verbatim quote + evidencing document name, with an
 *  "Open in source" link only when `document.source_url` is present. Falls
 *  back to `null` (letting the generic renderer take over) for anything
 *  that isn't the expected `{claims: [...], revealed}` shape — an error
 *  payload (e.g. `{detail: "fact_not_found"}`) still needs to be shown
 *  somehow, and the generic JSON panel is the honest way to show it. */
function _renderFactClaimsPreview(result) {
  if (!result || typeof result !== "object" || !Array.isArray(result.claims)) return null;
  const wrap = document.createElement("div");
  wrap.className = "cloud-chat-tool-result is-fact-claims";

  if (result.revealed) {
    const note = document.createElement("p");
    note.className = "cloud-chat-fact-claims-note";
    note.textContent = "Corrected by an admin — shown without its original quotes.";
    wrap.appendChild(note);
  }

  if (result.claims.length === 0) {
    const empty = document.createElement("p");
    empty.className = "cloud-chat-fact-claims-note";
    empty.textContent = "No readable evidence for this fact.";
    wrap.appendChild(empty);
    return wrap;
  }

  const list = document.createElement("ul");
  list.className = "cloud-chat-fact-claims-list";
  for (const claim of result.claims) {
    const item = document.createElement("li");
    item.className = "cloud-chat-fact-claim";

    // Verbatim evidence text extracted from a document is untrusted content
    // — the SAME sanitizer every other rendered message body goes through
    // (security playbook: never raw innerHTML for untrusted text).
    const quote = document.createElement("blockquote");
    quote.className = "cloud-chat-fact-claim-quote";
    quote.innerHTML = renderMarkdownSafe((claim && claim.quote) || "");
    item.appendChild(quote);

    const meta = document.createElement("div");
    meta.className = "cloud-chat-fact-claim-meta";
    const docName = (claim && claim.document && claim.document.name) || (claim && claim.corpus_file_id) || "document";
    const docSpan = document.createElement("span");
    docSpan.className = "cloud-chat-fact-claim-doc";
    docSpan.textContent = docName;
    meta.appendChild(docSpan);

    const sourceUrl = claim && claim.document && claim.document.source_url;
    if (sourceUrl && window.AgnesMarkdown.isSafeUrl(sourceUrl)) {
      const link = document.createElement("a");
      link.className = "cloud-chat-fact-claim-source";
      link.href = sourceUrl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Open in source";
      meta.appendChild(link);
    }
    item.appendChild(meta);
    list.appendChild(item);
  }
  wrap.appendChild(list);
  return wrap;
}

/** Box-drawing characters (U+2500–U+257F) — the signature of a CONSOLE table.
 *  `agnes query` defaults to `--format table`, which is a rich box table, and
 *  `agnes catalog` / `agnes describe` print the same way, so this is among the
 *  most common tool results in the product. Run through renderMarkdownSafe it
 *  came out as one mangled paragraph: marked collapses the newlines, and the
 *  column alignment IS the content. A <pre> keeps it.
 *
 *  Deliberately not a pipe-and-dash test: a markdown table is pipes and
 *  dashes too, and that one really does belong in marked. */
const _CONSOLE_TABLE_RE = /[\u2500-\u257F]/;

/** Build the preview block for a tool result. The CLI tools route
 *  most JSON / table output via agnes which speaks Markdown — so
 *  result strings often contain `|---|---|` table markup that
 *  marked.parse() can render natively. We:
 *
 *  1. unwrap an MCP text envelope down to its payload;
 *  2. attempt to extract a tabular preview from the result AS AN OBJECT —
 *     parsing it first when it arrived as JSON text, which is what a CLI
 *     tool's stdout is (array of objects, or a {columns, rows} shape);
 *  3. keep console output — a rich box table, the shape `agnes query`
 *     prints by default — in a monospace <pre>, since its alignment is
 *     the content and markdown would collapse it;
 *  4. fall back to running ``marked.parse`` over a string result so
 *     embedded Markdown tables get rendered as real <table>s with the
 *     `.ds-table` sort+sticky-header enhancement; and
 *  5. render everything else as a formatted, highlighted JSON block —
 *     shown directly: the collapsed card's header is the one click.
 *
 *  Returns a DOM element ready to append, or null if the result is
 *  empty.
 *
 *  `toolName` (optional) routes ONE tool — `graph_claims` — through a
 *  bespoke preview instead of this generic ladder (design doc §13.2
 *  "Chat"): the endpoint that carries quotes/documents reads far better as
 *  a quote list than as a JSON dump or an accidental table. `graph_search`/
 *  `graph_neighbors` are left on the generic path — their JSON already reads
 *  fine here, and they get their human head from `_TOOL_LABELS` alone.
 */
function _renderToolResultPreview(result, toolName, isError) {
  if (result == null || result === "") return null;
  result = _maskSecretHeaders(result);

  if (_isClaimsTool(toolName)) {
    const preview = _renderFactClaimsPreview(_asToolResultObject(result));
    if (preview) return preview;
    // Unexpected shape (e.g. an error payload) — fall through to the
    // generic renderer below rather than showing nothing.
  }

  result = _maskSecretHeaders(_unwrapMcpEnvelope(result));
  if (result == null || result === "") return null;

  // A failure's output is a diagnostic message, not a document: plain text,
  // never markdown. marked's GFM autolinker turns a bare URL into an <a>, so
  // an internal error was offering `http://localhost:8000/api/query` to the
  // reader as a link to follow (#1974). Nothing in an error string is made
  // better by markdown, and that one thing is made worse.
  if (isError === true && typeof result === "string") {
    const wrap = document.createElement("div");
    wrap.className = "cloud-chat-tool-result is-text is-error";
    const pre = document.createElement("pre");
    pre.className = "cloud-chat-tool-error-body";
    pre.textContent = result;
    wrap.appendChild(pre);
    return wrap;
  }

  // The payload as an OBJECT when it can be one — which for a string means
  // parsing it. This is the path most turns actually take and the one the
  // table renderer was missing: the workspace prompt teaches the agent to
  // reach data through `agnes query` over **Bash**, whose stdout is a string,
  // so the object-shaped check below never saw it and a 400-row answer
  // rendered as a single line of JSON in a paragraph, the rest behind "Show
  // full result". (`agnes query --json` prints `[{col: val}, …]`; `POST
  // /api/query` answers `{columns, rows}` — both shapes _coerceToTablePreview
  // already knew, simply never handed to it.)
  //
  // Narrow by construction: parsing decides nothing on its own. The only
  // strings whose rendering changes are the ones that ALSO coerce to a table
  // below; CLI prose, a markdown table and a JSON string of any other shape
  // fall through to the string path exactly as before. The parse is also what
  // the semantic-validation notice reads, on both routes, so it happens once.
  const parsed = _asToolResultObject(result);
  const payload = parsed && typeof parsed === "object" ? parsed : null;

  // Already-tabular shapes — render a real <table> preview.
  const table = payload ? _coerceToTablePreview(payload) : null;
  if (table) {
    _appendSemanticValidationNotice(table, payload);
    return table;
  }

  // A console table — alignment, not markup. Monospace in a <pre>, with the
  // same preview/full split the markdown path uses, so a long catalog listing
  // still can't push the answer off the screen. Sliced on LINES rather than
  // characters: a table cut mid-row reads as corrupt output.
  if (typeof result === "string" && _CONSOLE_TABLE_RE.test(result)) {
    return _renderConsoleTableResult(result);
  }

  // String result. Most agnes CLI tool output is Markdown-ish; let
  // marked.parse() try to render it.
  if (typeof result === "string") {
    const wrap = document.createElement("div");
    wrap.className = "cloud-chat-tool-result is-text";

    const preview = result.length > _TOOL_RESULT_TEXT_PREVIEW_CHARS
      ? result.slice(0, _TOOL_RESULT_TEXT_PREVIEW_CHARS) + "…"
      : result;

    const previewBody = document.createElement("div");
    previewBody.className = "cloud-chat-tool-result-preview";
    try {
      previewBody.innerHTML = renderMarkdownSafe(preview);
      enhanceCodeBlocks(previewBody);
      enhanceTables(previewBody, { scrollCue: false });
    } catch (_) {
      previewBody.textContent = preview;
    }
    wrap.appendChild(previewBody);

    if (result.length > _TOOL_RESULT_TEXT_PREVIEW_CHARS) {
      const det = document.createElement("details");
      det.className = "cloud-chat-tool-result-full";
      const sum = document.createElement("summary");
      sum.textContent = "Show full result";
      det.appendChild(sum);
      const full = document.createElement("div");
      full.className = "cloud-chat-tool-result-full-body";
      try {
        full.innerHTML = renderMarkdownSafe(result);
        enhanceCodeBlocks(full);
        enhanceTables(full, { scrollCue: false });
      } catch (_) {
        const pre = document.createElement("pre");
        pre.textContent = result;
        full.appendChild(pre);
      }
      det.appendChild(full);
      wrap.appendChild(det);
    }
    // `agnes query`'s real stdout is JSON text on a Bash tool call, never
    // pre-parsed into an object the way an MCP tool's result is — so a
    // soft-enforce warning on it is only reachable through the parse above.
    // `payload` is null for ordinary CLI text output, which this no-ops on.
    _appendSemanticValidationNotice(wrap, payload);
    return wrap;
  }

  // Everything else — formatted, highlighted JSON, rendered directly. The
  // card itself starts collapsed, so its header is already the "one click
  // away" that a nested Structured-result toggle used to provide; opening
  // the card must show what the tool returned, not offer a second click.
  const wrap = document.createElement("div");
  wrap.className = "cloud-chat-tool-result is-json";
  wrap.appendChild(_jsonPanel("Result", result, "cloud-chat-tool-json"));
  _appendSemanticValidationNotice(wrap, result);
  return wrap;
}

/** Wire a capped preview to a control that grows it IN PLACE.
 *
 *  What this replaces rendered the preview and then, behind a toggle, a SECOND
 *  copy of the same payload starting over from its first row — so "Show full
 *  output" on a 22-line listing showed you lines 1-12, then lines 1-22
 *  underneath, the first twelve of them twice. There is one payload, so there
 *  is one element: `paint(expanded)` repaints it, `meta(expanded)` is the line
 *  above it (null while there is nothing left to report), and the control says
 *  how to get back.
 *
 *  Also strictly cheaper than the shape it replaces, which built the full
 *  table eagerly at construction: nothing beyond the preview is built until
 *  someone asks for it.
 *
 *  Returns `[metaEl, button]`; `metaEl` is null when no `meta` was given (the
 *  sources row is inline and has nowhere to put a block-level line), so a
 *  caller that wants only the control can ignore it. */
function _expandInPlace({ paint, meta, expandLabel, collapseLabel, className }) {
  const metaEl = meta ? document.createElement("p") : null;
  if (metaEl) metaEl.className = "cloud-chat-tool-result-meta";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className || "cloud-chat-tool-result-more";
  let expanded = false;
  const sync = () => {
    paint(expanded);
    if (metaEl) {
      const line = meta(expanded);
      metaEl.textContent = line || "";
      metaEl.hidden = !line;
    }
    btn.textContent = expanded ? collapseLabel : expandLabel;
    btn.setAttribute("aria-expanded", expanded ? "true" : "false");
  };
  btn.onclick = () => {
    expanded = !expanded;
    sync();
  };
  sync();
  return [metaEl, btn];
}

/** Console output whose alignment carries the meaning: the whole thing, in a
 *  <pre> that scrolls. No markdown and no syntax highlighting — there is no
 *  language here to highlight, only columns to keep straight.
 *
 *  Deliberately UNCAPPED, unlike the table preview next to it. A line cap here
 *  bought nothing and cost a click: the block is already bounded on screen by
 *  its own `max-height` (chat.css → .cloud-chat-tool-console), so capping the
 *  CONTENT as well only meant the reader had to ask for the rest of something
 *  that was going to be behind a scrollbar either way. The cost is a text node
 *  — a long dump is one string, not the hundreds of elements a long table is,
 *  which is why the table still caps and this does not. */
function _renderConsoleTableResult(result) {
  const wrap = document.createElement("div");
  wrap.className = "cloud-chat-tool-result is-console";
  const pre = document.createElement("pre");
  pre.className = "cloud-chat-tool-console";
  pre.textContent = result.replace(/\s+$/, "");
  wrap.appendChild(pre);
  return wrap;
}

/** Append a small advisory note to `wrap` when `result.semantic_validation`
 *  carries a soft-enforce warning (`POST /api/query` and `POST /api/query
 *  /hybrid` both set this field — see `app/api/semantic_models.py::
 *  semantic_validation_for_query`). CLI (stderr) and the MCP tool result
 *  already surface this; the web chat UI had no visual element for it at
 *  all. Deliberately unobtrusive — advisory, not an error: the query
 *  already succeeded and its rows are unaffected. No-op when the field is
 *  absent/null/has no warnings, so a clean query renders exactly as before
 *  this existed. */
function _appendSemanticValidationNotice(wrap, result) {
  if (!result || typeof result !== "object") return;
  const sv = result.semantic_validation;
  const warnings = sv && Array.isArray(sv.warnings) ? sv.warnings : [];
  if (!warnings.length) return;

  const note = document.createElement("div");
  note.className = "cloud-chat-tool-result-advisory";
  note.appendChild(iconEl("circle-alert"));
  const text = document.createElement("span");
  text.textContent = warnings.join(" ");
  note.appendChild(text);
  wrap.appendChild(note);
}

/** Try to coerce a tool result into a [{col: val}…] shape and render
 *  the first N rows as a real <table>. Returns null if the result
 *  doesn't look tabular. Recognised shapes:
 *
 *    - ``[{a: 1, b: 2}, {a: 3, b: 4}]``  — array of homogeneous objects
 *    - ``{columns: ["a","b"], rows: [[1,2],[3,4]]}`` — DuckDB-ish
 *    - ``{data: [{...}, {...}]}`` — wrapping envelope used by some tools
 */
const _TOOL_RESULT_FULL_ROWS_MAX = 500;

const _UNFORMATTED_COLUMN_RE = /(^|_)(id|year|yr|code|zip|postcode|phone)s?($|_)/i;
const _RESULT_NUMBER_FORMAT = new Intl.NumberFormat(undefined, { maximumFractionDigits: 20 });

function _formatResultCell(column, value) {
  if (typeof value !== "number" || !Number.isFinite(value) || _UNFORMATTED_COLUMN_RE.test(String(column))) return null;
  if (value !== 0 && Math.abs(value) < 1e-6) return String(value);
  return _RESULT_NUMBER_FORMAT.format(value);
}

function _buildResultTable(columns, rows) {
  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const c of columns) {
    const th = document.createElement("th");
    th.textContent = c;
    if (rows.length > 0 && rows.every((r) => r[c] == null || _formatResultCell(c, r[c]) !== null)) th.classList.add("is-number");
    headRow.appendChild(th);
  }
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = document.createElement("tbody");
  for (const r of rows) {
    const tr = document.createElement("tr");
    for (const c of columns) {
      const td = document.createElement("td");
      const v = r[c];
      const formatted = _formatResultCell(c, v);
      if (formatted !== null) td.classList.add("is-number");
      td.textContent = formatted !== null ? formatted : v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v);
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  return table;
}

function _coerceToTablePreview(result) {
  let rows = null;
  let columns = null;

  if (Array.isArray(result) && result.length > 0 && typeof result[0] === "object" && result[0] !== null) {
    rows = result.map(r => ({ ...r }));
    columns = Object.keys(result[0]);
  } else if (result && typeof result === "object") {
    if (Array.isArray(result.rows) && Array.isArray(result.columns)) {
      columns = result.columns.map(String);
      rows = result.rows.map(r => {
        const obj = {};
        for (let i = 0; i < columns.length; i++) obj[columns[i]] = r[i];
        return obj;
      });
    } else if (Array.isArray(result.data) && result.data.length > 0
               && typeof result.data[0] === "object") {
      rows = result.data.map(r => ({ ...r }));
      columns = Object.keys(result.data[0]);
    }
  }

  if (!rows || !columns || rows.length === 0) return null;

  const total = rows.length;
  const preview = rows.slice(0, _TOOL_RESULT_PREVIEW_ROWS);

  const wrap = document.createElement("div");
  wrap.className = "cloud-chat-tool-result is-table";

  const tableWrap = document.createElement("div");
  tableWrap.className = "cloud-chat-table-wrap";
  wrap.appendChild(tableWrap);
  // Filled by the expansion's own repaint below when there is one, so the
  // preview table is built once rather than built and immediately replaced.
  if (total <= preview.length) tableWrap.appendChild(_buildResultTable(columns, preview));

  // The expansion is the SAME table, grown: one <table> that gains its rows,
  // not a preview with a second full copy stacked under it (see
  // _expandInPlace). Still capped, so a huge result can't flood the DOM.
  if (total > preview.length) {
    const shown = Math.min(total, _TOOL_RESULT_FULL_ROWS_MAX);
    const [meta, more] = _expandInPlace({
      paint: (expanded) => {
        tableWrap.replaceChildren(
          _buildResultTable(columns, expanded ? rows.slice(0, _TOOL_RESULT_FULL_ROWS_MAX) : preview)
        );
        enhanceTables(tableWrap, { scrollCue: false });
      },
      // Expanded there is nothing left to report unless the cap actually
      // dropped rows — in which case saying so is the point.
      meta: (expanded) =>
        expanded
          ? (total > _TOOL_RESULT_FULL_ROWS_MAX ? `Showing ${shown} of ${total} rows.` : null)
          : `Showing ${preview.length} of ${total} rows.`,
      expandLabel: total > _TOOL_RESULT_FULL_ROWS_MAX
        ? `Show first ${shown} of ${total} rows`
        : `Show all ${total} rows`,
      collapseLabel: "Show less",
    });
    wrap.appendChild(meta);
    wrap.appendChild(more);

    // Past the cap the table genuinely drops rows — keep a route to ALL of
    // them (the cap must not lose data). This one stays a <details> rather
    // than growing in place, because unlike the expansion above it is
    // genuinely ADDITIONAL content and not a second copy of what is already
    // on screen. Built lazily on first open so a huge dump costs no memory or
    // DOM until asked for, and via textContent so it can never execute.
    if (total > _TOOL_RESULT_FULL_ROWS_MAX) {
      const rawDet = document.createElement("details");
      rawDet.className = "cloud-chat-tool-result-full";
      const rawSum = document.createElement("summary");
      rawSum.textContent = `Raw JSON (all ${total} rows)`;
      rawDet.appendChild(rawSum);
      const rawPre = document.createElement("pre");
      const rawCode = document.createElement("code");
      rawPre.appendChild(rawCode);
      rawDet.appendChild(rawPre);
      let rawFilled = false;
      rawDet.addEventListener("toggle", () => {
        if (!rawDet.open || rawFilled) return;
        rawFilled = true;
        rawCode.textContent = JSON.stringify(rows, null, 2);
      });
      wrap.appendChild(rawDet);
    }
  }

  enhanceTables(wrap, { scrollCue: false });
  return wrap;
}

// ---------- Data-app split-pane preview ----------------------------------
// The four `agnes_data_app_preview` / `_refresh` / `_close` / `_credentials`
// chat-surface MCP tools (wave-3C) don't render as generic tool blocks —
// their `tool_result.result` carries a render directive (fixed JSON
// contract, see docs/superpowers/plans/2026-07-27-data-apps-wave3c-
// preview-extras.md) that drives a persistent split pane next to the
// chat thread instead:
//
//   {render:"data_app_preview", slug, url: null|"/apps/<slug>/"}
//   {render:"data_app_preview_refresh", slug}
//   {render:"data_app_preview_close", slug}
//   {render:"data_app_credentials", slug, url, password}
//
// `url:null` opens the pane immediately with a placeholder (spec §7
// mandate — the user sees something is happening before the app container
// is actually up); the follow-up call with a real `url` swaps the pane to
// the live iframe. The preview cookie (when present) is applied to the
// app origin BEFORE the iframe loads, never as a URL query parameter —
// putting a capability token in `iframe.src` would leak it via browser
// history/referrer, and the proxy's preview-token branch expects a cookie
// or Authorization header, not a query string.

const _PREVIEW_TOOL_NAMES = new Set([
  "agnes_data_app_preview",
  "agnes_data_app_refresh",
  "agnes_data_app_close",
  "agnes_data_app_credentials",
]);

/** MCP tools arrive name-prefixed (`mcp__<server>__agnes_data_app_preview`), so
 *  match on the bare name after the last `__` — a plain Set.has() on the prefixed
 *  name never hits, which would leave the suppressed "running…" tool block
 *  spinning forever (its result is routed to the preview pane, not renderToolCallEnd). */
// Tool calls that mean "the agent consulted the organization's governed
// vocabulary", mapped to what a reader should see instead of the tool id.
//
// Only `glossary_search` qualifies today, and deliberately so: it is the one
// call whose mere occurrence proves a definition was read. `knowledge_search`
// can also return metric and glossary hits, but it searches tables, documents
// and memory in the same breath — whether any definition came back is a
// property of its RESULT, not its invocation, so labelling the call would
// claim provenance that may not exist. Citing the specific definition an
// answer used (rather than noting that one was consulted) is issue #1134.
const _DEFINITION_LOOKUP_TOOLS = {
  glossary_search: { text: "Checked your organization's glossary", href: "/semantic-layer?tab=all_glossary" },
};

function _definitionLookupLabel(toolName) {
  return _DEFINITION_LOOKUP_TOOLS[_bareToolName(toolName)] || null;
}

/** True for the evidence-reading tool under EITHER spelling.
 *
 *  `fact_claims` is the name the 2026-09-22 vocabulary alignment retired. It
 *  stays callable over MCP for one release, so a long-lived agent sandbox — or
 *  any turn replayed from history — can still produce a claims payload. Both
 *  the evidence tally and the bespoke quote preview key off this one predicate
 *  so a legacy call cannot be handled by one and missed by the other, which
 *  would show the card as generic JSON and drop its documents from the turn's
 *  provenance scope line.
 */
function _isClaimsTool(toolName) {
  const bare = _bareToolName(toolName);
  return bare === "graph_claims" || bare === "fact_claims";
}

function _bareToolName(toolName) {
  if (!toolName) return "";
  return toolName.includes("__") ? toolName.slice(toolName.lastIndexOf("__") + 2) : toolName;
}

function _isPreviewTool(toolName) {
  return _PREVIEW_TOOL_NAMES.has(_bareToolName(toolName));
}

const _PREVIEW_RENDER_KINDS = new Set([
  "data_app_preview",
  "data_app_preview_refresh",
  "data_app_preview_close",
  "data_app_credentials",
]);

function _isPreviewDirective(result) {
  return !!(
    result &&
    typeof result === "object" &&
    typeof result.render === "string" &&
    _PREVIEW_RENDER_KINDS.has(result.render)
  );
}

/** Resolve a preview tool's `tool_result.result` to the payload the directive
 *  check and the error copy read. Three wire shapes reach here: the native
 *  runner's joined JSON STRING (it collapses the MCP text blocks server-side),
 *  an already-parsed object, and the engine provider's json.dumps of the raw
 *  MCP envelope `{content:[{type:"text",text:"<json>"}]}`, where the payload
 *  is one level down. A string that is not JSON — a raised tool's error text —
 *  comes back as it arrived, so the reader can be shown it. */
function _unwrapPreviewToolResult(raw) {
  let result = raw;
  if (typeof result === "string") {
    try {
      result = JSON.parse(result);
    } catch (_e) {
      return result;
    }
  }
  return _unwrapMcpEnvelope(result);
}

function handlePreviewDirective(directive) {
  clearThinkingPlaceholder();
  switch (directive.render) {
    case "data_app_preview":
      renderDataAppPreview(directive);
      break;
    case "data_app_preview_refresh":
      refreshDataAppPreview(directive);
      break;
    case "data_app_preview_close":
      closeDataAppPreview(directive);
      break;
    case "data_app_credentials":
      renderDataAppCredentials(directive);
      break;
    default:
      break;
  }
}

let previewPaneEl = null;
let previewIframeEl = null;
let previewSlug = null;

/** Lazily build the split-pane DOM the first time a preview directive
 *  arrives. Idempotent — a second call just returns the existing pane. */
function _ensurePreviewPane() {
  // One right-hand pane at a time: the deck preview island yields to an app
  // preview, on every activation — a reused pane included.
  document.dispatchEvent(new CustomEvent("agnes:deck-preview-close"));
  document.dispatchEvent(new CustomEvent("agnes:agent-panel-close"));
  if (previewPaneEl) return previewPaneEl;
  const shell = document.querySelector(".cloud-chat-shell");
  if (!shell) return null;

  const pane = document.createElement("aside");
  pane.className = "cloud-chat-preview-pane";
  pane.setAttribute("aria-label", "App preview");

  const head = document.createElement("header");
  head.className = "cloud-chat-preview-head";
  const title = document.createElement("span");
  title.className = "cloud-chat-preview-title";
  title.textContent = "App preview";
  head.appendChild(title);
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost btn-sm cloud-chat-preview-close-btn";
  closeBtn.setAttribute("aria-label", "Close preview");
  closeBtn.appendChild(iconEl("x"));
  closeBtn.onclick = () => _teardownPreviewPane();
  head.appendChild(closeBtn);
  pane.appendChild(head);

  const body = document.createElement("div");
  body.className = "cloud-chat-preview-body";

  const placeholder = document.createElement("div");
  placeholder.className = "cloud-chat-preview-placeholder";
  placeholder.innerHTML =
    '<span class="cloud-chat-preview-spinner" aria-hidden="true"></span>' +
    "<p>Setting up your app…</p>";
  body.appendChild(placeholder);

  const iframe = document.createElement("iframe");
  iframe.className = "cloud-chat-preview-iframe";
  iframe.setAttribute("title", "App preview");
  iframe.hidden = true;
  body.appendChild(iframe);

  pane.appendChild(body);
  shell.appendChild(pane);
  shell.classList.add("has-preview-pane");

  previewPaneEl = pane;
  previewIframeEl = iframe;
  return pane;
}

/** The deck preview island shares the app pane's grid track. */
function _deckPaneOpen() {
  return !!document.querySelector('[data-agnes-island="deck-preview"]:not([hidden])');
}

function _agentPanelOpen() {
  return !!document.querySelector(AGENT_PANEL_ISLAND + ":not([hidden])");
}

function _syncAgentPanelTrack(showing) {
  const shell = document.querySelector(".cloud-chat-shell");
  if (!shell) return;
  if (showing) shell.classList.add("has-preview-pane");
  else if (!previewPaneEl && !_deckPaneOpen()) shell.classList.remove("has-preview-pane");
}

/** The island only says whether it shows a deck (agnes:deck-preview-shown);
 *  the grid track is the page's to open and close. */
function _syncDeckPaneTrack(showing) {
  const shell = document.querySelector(".cloud-chat-shell");
  if (!shell) return;
  if (showing) shell.classList.add("has-preview-pane");
  // The app pane shares the track; keep it while that pane is up.
  else if (!previewPaneEl && !_agentPanelOpen()) shell.classList.remove("has-preview-pane");
}

function _teardownPreviewPane({ keepGrid = false } = {}) {
  if (previewIframeEl) {
    // Drop the iframe's document so the app's JS stops running once the
    // pane is gone rather than lingering as a detached background tab.
    previewIframeEl.src = "about:blank";
  }
  if (previewPaneEl) previewPaneEl.remove();
  const shell = document.querySelector(".cloud-chat-shell");
  // Keep the track while the deck pane holds it, or it collapses under the deck.
  if (shell && !keepGrid && !_deckPaneOpen() && !_agentPanelOpen()) shell.classList.remove("has-preview-pane");
  previewPaneEl = null;
  previewIframeEl = null;
  previewSlug = null;
}

document.addEventListener("chat:side-panel-open", (e) => {
  // The deck is taking the track but has not unhidden its mount yet: keep the
  // class, or the track collapses for a frame until the island re-adds it.
  if ((e.detail === "deck-preview" || e.detail === "agent-panel") && previewPaneEl) {
    _teardownPreviewPane({ keepGrid: true });
  }
});

/** Install the preview cookie on the (same-site) app origin by hitting the
 *  preview-grant endpoint same-origin — the browser is already the chat user,
 *  so its `Set-Cookie` response lands the cookie the proxy's preview-token
 *  branch authorizes. This is done server-side (not `document.cookie`) because
 *  the cookie is `HttpOnly`, which a client-set cookie can never be — a browser
 *  silently discards an HttpOnly cookie assigned through `document.cookie`. */
async function _installPreviewCookie(slug) {
  try {
    await fetch(`/api/data-apps/${encodeURIComponent(slug)}/preview-grant`, {
      method: "POST",
      credentials: "same-origin",
    });
  } catch (err) {
    console.warn("could not obtain preview cookie", err);
  }
}

//: A raised tool's error text is the diagnosis; past this it is a wall.
const _PREVIEW_ERROR_MAX_CHARS = 600;

/** Extract a human message from a preview tool's non-directive result (the
 *  friendly `data_apps_disabled` payload, or a raised error). The error's own
 *  text wins when there is one — "agnes_data_app_credentials(x) failed (HTTP
 *  404): …" tells the reader what to do; the constant below is for a result
 *  that says nothing at all, not a stand-in for one that does. */
function _previewErrorMessage(result) {
  if (result && typeof result === "object") {
    return result.message || (result.error ? String(result.error) : "Preview unavailable.");
  }
  if (typeof result === "string" && result.trim()) {
    const text = result.trim();
    return text.length > _PREVIEW_ERROR_MAX_CHARS ? text.slice(0, _PREVIEW_ERROR_MAX_CHARS) + "…" : text;
  }
  return "Preview unavailable.";
}

/** Render a preview tool's error inline as a small assistant message — used when
 *  no preview pane is open (the credentials tool opens none), so a disabled /
 *  failed result isn't silently dropped after its start card was suppressed. */
function _renderPreviewToolError(result) {
  const article = createMessageShell({ role: "assistant" });
  const bodyEl = article.querySelector(".msg-body");
  const p = document.createElement("p");
  p.className = "cloud-chat-preview-error";
  p.textContent = _previewErrorMessage(result);
  (bodyEl || article).appendChild(p);
  $("chat-messages").appendChild(article);
  maybeScrollToBottom();
}

/** Replace the placeholder spinner with an error message when a preview tool
 *  fails or the feature is disabled — so the pane never spins indefinitely.
 *  No-op if no pane is open. */
function _previewPaneError(result) {
  if (!previewPaneEl) return;
  const placeholder = previewPaneEl.querySelector(".cloud-chat-preview-placeholder");
  if (!placeholder) return;
  placeholder.innerHTML = "";
  const p = document.createElement("p");
  p.className = "cloud-chat-preview-error";
  p.textContent = _previewErrorMessage(result);
  placeholder.appendChild(p);
  placeholder.hidden = false;
  if (previewIframeEl) previewIframeEl.hidden = true;
}

async function renderDataAppPreview(directive) {
  const pane = _ensurePreviewPane();
  if (!pane) return;
  previewSlug = directive.slug;
  const placeholder = pane.querySelector(".cloud-chat-preview-placeholder");
  const iframe = previewIframeEl;

  if (!directive.url) {
    // First call — placeholder only, container isn't up yet.
    if (placeholder) placeholder.hidden = false;
    if (iframe) iframe.hidden = true;
    return;
  }

  // The cookie MUST land on the app origin before the iframe's first request,
  // so the proxy's preview-token branch authorizes it.
  await _installPreviewCookie(directive.slug);
  // A deck (or a close directive) may have taken the slot while this waited.
  if (previewPaneEl !== pane) return;
  if (placeholder) placeholder.hidden = true;
  if (iframe) {
    iframe.hidden = false;
    iframe.src = directive.url;
  }
}

function refreshDataAppPreview(directive) {
  if (!previewIframeEl || previewSlug !== directive.slug) return;
  const src = previewIframeEl.src;
  // A bare re-assignment of the same `src` is a no-op in most browsers —
  // bounce through about:blank to force a real reload.
  previewIframeEl.src = "about:blank";
  requestAnimationFrame(() => {
    if (previewIframeEl) previewIframeEl.src = src;
  });
}

function closeDataAppPreview(directive) {
  // Nothing to close: the pane is already gone (a deck may hold the slot now).
  if (!previewPaneEl) return;
  if (previewSlug && directive.slug && previewSlug !== directive.slug) return;
  _teardownPreviewPane();
}

/** `data_app_credentials` is the terminal render of its turn (spec: "the
 *  shareable URL, rendered as the final element of the reply") — append
 *  it as its own assistant message block rather than folding it into the
 *  split pane, so it reads naturally in the transcript and survives
 *  scrollback after the pane is closed. */
function renderDataAppCredentials(directive) {
  const article = createMessageShell({ role: "assistant" });
  const bodyEl = article.querySelector(".msg-body");

  const wrap = document.createElement("div");
  wrap.className = "cloud-chat-credentials";

  const urlRow = document.createElement("p");
  urlRow.className = "cloud-chat-credentials-url";
  const link = document.createElement("a");
  link.href = directive.url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.textContent = directive.url;
  urlRow.appendChild(link);
  wrap.appendChild(urlRow);

  if (directive.password) {
    const pwRow = document.createElement("p");
    pwRow.className = "cloud-chat-credentials-password";
    const label = document.createElement("span");
    label.className = "cloud-chat-credentials-label";
    label.textContent = "Password:";
    pwRow.appendChild(label);
    const code = document.createElement("code");
    code.textContent = directive.password;
    pwRow.appendChild(code);
    wrap.appendChild(pwRow);
  }

  bodyEl.appendChild(wrap);
  $("chat-messages").appendChild(article);
  attachMessageActions(article, directive.url || "");
  _markLatestAssistant(article);
  maybeScrollToBottom();
}

/** Make sure a WebSocket is live, or open one.
 *
 *  - Already open → no-op.
 *  - Have a ``currentChatId`` but no live WS → call ``openSession`` to
 *    re-mint a ticket against the SAME chat (resume after disconnect).
 *  - No current chat at all → create a brand-new one.
 *
 *  After whichever path runs, poll briefly for ``ws.readyState === 1``
 *  before resolving so callers can ``ws.send`` immediately. */
/** Put `text` in the composer, size it, and leave the cursor at the end —
 *  WITHOUT sending.
 *
 *  The one definition of "prefill", shared by the `/chat?q=…` deep link (the
 *  detail pages' "Ask Agnes" links) and the starter cards. A GET must stay
 *  side-effect free, which is why the deep link never auto-sent; a starter now
 *  behaves the same way for a different reason — the reader gets to see and
 *  edit the question before it costs a turn.
 *
 *  Cursor at the END, not selecting the text: the common edit is changing a
 *  clause near the end ("last quarter" → "last month"), and a selection would
 *  mean the first keystroke silently wipes the question.
 */
export function fillComposer(text, opts) {
  const el = $("chat-input");
  // A held composer's text is the message waiting to go out (TEAG-205).
  if (!el || _composerHeld) return;
  // Through the one setter every programmatic assignment uses: it drops a
  // chip seed the reader did not send and the fold-request note, which
  // otherwise kept describing a request this text has just replaced.
  _setComposerText(el, text);
  autosizeComposer();
  el.focus();
  // `select` is the span of a starter's blank — "…in [period]" — so the next
  // keystroke replaces the placeholder instead of appending to it. Everything
  // else lands the caret at the end, which is where someone continuing a
  // prefilled draft expects it.
  const sel = opts && opts.select;
  const from = sel ? sel[0] : el.value.length;
  const to = sel ? sel[1] : el.value.length;
  try {
    el.setSelectionRange(from, to);
  } catch (_) { /* a browser that dislikes setSelectionRange still gets focus */ }
}

/** Ask the server to build this conversation's sandbox before a message needs it.
 *
 *  On the engine-backed provider the wait before a first answer is mostly work
 *  that does not depend on the question: a container start, the workspace
 *  materialization, the agent process booting and connecting its MCP servers.
 *  Doing it while the user reads or types is the whole feature.
 *
 *  Called from the two honest signals a message is coming: a conversation
 *  becoming the current one (``openSession``, which covers a brand-new chat —
 *  the composer is already focused at page load, long before a session id
 *  exists, so focus alone would never fire for one), and the composer taking
 *  focus afterwards.
 *
 *  Unawaited, and never surfaced: a conversation that is not pre-warmed is
 *  exactly today's behaviour.
 *
 *  The dedupe is the server's — one pre-warm per session per cooldown. The
 *  browser-side guard below only suppresses the burst a single gesture can
 *  produce (a reconnect re-enters ``openSession``, and clicking in and out of
 *  the box fires focus repeatedly). It is deliberately SHORTER than the
 *  server's cooldown, so it can never be the thing that stops a conversation
 *  re-warming after the engine has parked its sandbox. */
const _PREWARM_MIN_GAP_MS = 20000;
const _prewarmLastAskedAt = new Map();
function prewarmSession(chatId) {
  if (!chatId || _sessionReadOnlyNotice(chatId)) return;
  const now = Date.now();
  const last = _prewarmLastAskedAt.get(chatId);
  if (last !== undefined && now - last < _PREWARM_MIN_GAP_MS) return;
  _prewarmLastAskedAt.set(chatId, now);
  api(`/api/chat/sessions/${chatId}/prepare`, { method: "POST" }).catch((err) => {
    if (err && err.detail && _isSessionReadOnlyKind(err.detail.error)) {
      _markSessionReadOnly(chatId, err.detail.message, err.detail.error);
      return;
    }
    // A request lost to a momentary disconnect must not hold the next attempt
    // off for the rest of the gap.
    if (_prewarmLastAskedAt.get(chatId) === now) _prewarmLastAskedAt.delete(chatId);
  });
}

/** The empty session an agent swap abandons.
 *
 *  `swapAgent` was decided while `_sessionHasTurns` was still false, and
 *  `submitUserMessage` flips that flag (for synchronous composer feedback)
 *  before the socket is awaited — so by the time `newChat` runs,
 *  `_releaseEmptyCurrentSession` reads "this conversation has turns" and keeps
 *  a session that has none and never will. The abandoned row stayed live
 *  against the per-user concurrency cap, and picking a third agent in a row
 *  was refused (review on #2389). Same PROOF requirement as the general
 *  helper: only a history fetch that came back empty lets a session be
 *  archived — but the proof arrives as a PARAMETER, captured by the caller
 *  together with the swap decision, because `_markConversationStarted`
 *  resets `_sessionEmptyConfirmed` as well as setting `_sessionHasTurns`, and
 *  reading the flag here always answered "unproven". */
async function _releaseSwappedEmptySession(confirmedEmpty) {
  if (!currentChatId || !confirmedEmpty) return;
  const leaving = currentChatId;
  try {
    await api(`/api/chat/sessions/${leaving}/archived`, {
      method: "PUT",
      body: JSON.stringify({ archived: true }),
    });
  } catch (err) {
    console.warn("chat: could not release the empty session the agent swap left", err);
  }
}

async function ensureWsReady(swapAgent = false, releaseLeaving = false, attachments = []) {
  _requireResumableSession();
  // A pick made on the landing beats an EMPTY session sitting under it.
  //
  // `swapAgent` is DECIDED BY THE CALLER, and it has to be. The condition is
  // "was this a landing when the reader hit send", and `submitUserMessage`
  // calls `_markConversationStarted()` — which sets `_sessionHasTurns` — before
  // it gets here, for synchronous visual feedback. Asking the question at this
  // point therefore always answered "live thread, leave the binding alone", so
  // the pick was silently dropped and the message ran under the session's old
  // agent (review on #2389). Every other path in is a reconnect, which
  // must never rebind, so `false` is the right default.
  //
  // This case is the common one, not the corner: "+ New chat" and the
  // `/chat?agent=` deep link both create the session before the landing paints,
  // so `currentChatId` is usually already set by the time the switcher is
  // touched. Without this branch the `currentChatId` path below reused that
  // session, and the first message went to the agent the reader had NOT picked
  // — no error, no sign, just an answer from the wrong place.
  //
  // Only ever an empty session. Once a conversation has a turn the binding is
  // a fact and a stale pick has no claim on it, and `chat_sessions.agent_id`
  // is still written exactly once, at the INSERT.
  //
  // `newChat` tries to archive the one we leave, but `_releaseEmptyCurrentSession`
  // now wants PROOF of emptiness (`_sessionEmptyConfirmed`) before it destroys
  // anything — so a session whose history fetch failed is abandoned rather than
  // archived. That is the right way round here: the cost is one stranded empty
  // session against the cap, where the alternative is archiving a conversation
  // that may have turns nobody managed to load.
  if (swapAgent) {
    const carried = _readyUploadIds(attachments);
    if (ws) { ws.close(); ws = null; }
    // Release the session we are leaving BEFORE creating its replacement —
    // `newChat` would try, but its own helper reads `_sessionHasTurns`,
    // which the caller has already set (see `_releaseSwappedEmptySession`).
    await _releaseSwappedEmptySession(releaseLeaving);
    await newChat(_pendingAgentSlug || undefined, undefined, {
      attachUploadIds: carried.map((item) => item.uploadId),
      onAttached: (chatId, attachedIds) => {
        for (const item of carried) if (attachedIds.includes(item.uploadId)) item.uploadChatId = chatId;
      },
    });
  } else if (ws && ws.readyState === 1) {
    return;
  } else if (currentChatId) {
    await openSession(currentChatId);
  } else if (_pendingUploadChatId) {
    // An upload's own `_ensureUploadChatId` (TEAG-212) is already creating a
    // chat for this landing — pressing Send in that same window must join
    // THAT creation, not start an independent one: two concurrent `newChat`
    // calls each open their own session, and whichever opens last becomes
    // `currentChatId` while the upload stays scoped to the one it created
    // itself (#2869, round 5).
    await _pendingUploadChatId;
  } else {
    // The agent the empty state was showing when the reader hit send. This is
    // the ONLY place a picked agent becomes a session — see the switcher's
    // `choose` above for why it is not bound at pick time.
    if (_landingStartsMainConversation()) await _startMainConversationFromLanding();
    else await newChat(_pendingAgentSlug || undefined);
  }
  for (let i = 0; i < 60; i++) {
    _requireResumableSession();
    if (ws && ws.readyState === 1) return;
    await new Promise(r => setTimeout(r, 100));
  }
  throw new Error("WebSocket did not open within 6 s");
}

/** An opaque id for one submit, so the server can make its ingress idempotent
 *  (#1973: "refresh ... never persists a duplicate user message"). One id per
 *  submitUserMessage call — a retry of the SAME submit reuses it and is
 *  dropped server-side; a genuine re-ask gets a new one and is a new turn. */
function _newSubmitId() {
  try {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return window.crypto.randomUUID();
    }
  } catch (_) {
    /* fall through to the arithmetic id below */
  }
  return `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/** Take the suggestion seed the composer holds (spec 2026-09-16 §1.1) —
 *  read once and cleared, BEFORE the composer is emptied, so the send path
 *  still knows where the sentence came from. Recording waits for the actual
 *  send (`_recordNextActionAccept`): an onboarding takeover, a runner that
 *  never becomes ready or a dropped socket ends the submit without a
 *  `user_msg`, and a message that never left must not count as an accept. */
function _takeComposerSeed() {
  const seed = _composerSeed;
  _composerSeed = null;
  return seed;
}

/** Record that the message just sent came from a suggestion chip. The body
 *  carries the CHIP's text and whether the reader changed it — never the
 *  sentence they actually sent. Fire-and-forget: telemetry must never delay
 *  or fail a send. */
function _recordNextActionAccept(seed, sentText) {
  if (!seed || !seed.turnId || !currentChatId) return;
  const body = {
    turn_id: seed.turnId,
    text: seed.text,
    source: seed.source || "model",
    item_id: seed.itemId || null,
    edited: (sentText || "").trim() !== seed.text.trim(),
  };
  api(`/api/chat/sessions/${encodeURIComponent(currentChatId)}/next-actions/accept`, {
    method: "POST",
    body: JSON.stringify(body),
  }).catch(() => {});
}

/** The id of the last persisted message on screen — the recovery's anchor:
 *  after a reconnect the server is asked what it persisted AFTER this one. */
function _lastPersistedMessageId() {
  const nodes = $("chat-messages") ? $("chat-messages").querySelectorAll("[data-message-id]") : [];
  const last = nodes[nodes.length - 1];
  return last ? last.getAttribute("data-message-id") : null;
}

/** `submitId` / `el` / `keepComposer` are the Resend of a not-sent submit
 *  (`_resendUnsentSubmit`): the ORIGINAL id, so a server that persisted the
 *  original after this tab gave up on it drops the resend as the duplicate
 *  it is; the bubble already on screen as the echo; and the composer, with
 *  whatever the reader has typed into it, left alone. Everything else is a
 *  new message from the composer. */
async function submitUserMessage(text, { echo = true, submitId: givenId = null, el: givenEl = null, keepComposer = false } = {}) {
  if (_sessionReadOnlyNotice()) return;
  // One composer send at a time while the composer is held (TEAG-205): Enter,
  // a chip or a starter would otherwise start a second submit beside it.
  if (_composerHeld && !keepComposer) return;
  if (_agentConvDetail && _agentConvDetail.readOnly) return;
  _flushUserNoteDismissals();
  if (currentChatId) _snapshots.drop(currentChatId);
  const submitId = givenId || _newSubmitId();
  let sentActionNote = null;
  const picker = window.ChatArtifactPicker || null;
  // Over the artifact cap (a restore that must not drop anything can take the
  // picker there): the send waits until the reader removes some — said on
  // the strip and here; the server's cap stays the backstop.
  if (!keepComposer && _refuseOverCapArtifacts(picker)) return;
  // Attachments pasted into the composer (§5b) ride along with this turn. They
  // are TAKEN synchronously — the chips clear with the text, in the same tick,
  // so the composer empties as one thing — and settled further down, once the
  // socket is up, because by then a paste from a few seconds ago has almost
  // always finished uploading and the wait costs nothing.
  // A resend hands its own row's files back in (`_resendUnsentSubmit`), as
  // it does its chips — so a refusal of the resent message can still hand
  // them back to the strip as chips.
  const pendingAttachments = _resendAttachments.get(submitId) || (!keepComposer && ChatAttachments.count() ? ChatAttachments.take() : []);
  _resendAttachments.delete(submitId);
  // Artifacts staged from "+ → Artifact" (#2983 PR D) go the same way: taken
  // with the text, sent as `artifacts: [{ref}]` on the frame, and put back
  // by every path below that never sends. A resend hands its own back in.
  const pendingArtifacts = _resendArtifacts.get(submitId) || (!keepComposer && picker && picker.count() ? picker.take() : []);
  _resendArtifacts.delete(submitId);
  const replyRun = !keepComposer ? _runCards.currentReply() : null;
  const _restoreArtifacts = () => {
    // Back to the picker on exactly the paths that put the FILES back into
    // the strip — an ordinary submit's chips came from there. A RESEND's
    // chips are its not-sent row's own and stay there (#3028): put into the
    // composer they rode along with the next, unrelated message as well.
    // Never dropped: there is no row to keep them on, so chips the reader
    // staged during the wait do not evict them — the picker goes over the
    // cap, says so, and the send waits (`_refuseOverCapArtifacts`).
    if (keepComposer || !picker || !pendingArtifacts.length) return;
    picker.restore(pendingArtifacts, { overCap: true });
  };
  // A screenshot with no words is a complete message ("what is this?" is
  // implied by sending it) — so is a document ("read this") — so an empty box
  // is only empty when nothing came with it.
  if (!text && !pendingAttachments.length && !pendingArtifacts.length) return;
  const pendingSelection = _resendSelections.get(submitId) || (!keepComposer && text ? _takeDockSelection() : null);
  _resendSelections.delete(submitId);
  const _restoreSelection = () => {
    if (!keepComposer && pendingSelection) _restoreDockSelection(pendingSelection);
  };
  // The wait the reader feels starts at the submit. It counts only once the
  // message has actually gone down a socket (tagged below); a submit that
  // returns early never tags it, so no later paint can end it.
  _journeyStart("chat_first_token");
  // The sentence may have come from a suggestion chip — take the seed before
  // the composer is cleared below; it is recorded only once `user_msg` has
  // actually gone out (see `_takeComposerSeed`).
  const nextActionSeed = keepComposer ? null : _takeComposerSeed();
  // 1. Clear the composer + hide the dashboard SYNCHRONOUSLY so the user
  //    gets immediate visual feedback that their submit was accepted.
  //    Without this they sit watching their typed "ahoj" + the
  //    capability cards for the ~5 s it takes the runner to boot, then
  //    everything flips at once — feels like the page is frozen.
  hideCapabilities();
  // WHICH AGENT THIS MESSAGE GOES TO, decided BEFORE the next line says the
  // conversation has started. `_markConversationStarted` sets
  // `_sessionHasTurns`, and that flag is the whole of "is this still a
  // landing" — so asking after it always answers no, and a pick the reader
  // made on the landing was dropped, the message running under whatever agent
  // the eagerly-created session already had. Order is the bug; capturing here
  // is the fix.
  const swapAgent = !!currentChatId && !_sessionHasTurns && (_pendingPickChangesAgent() || _memoryOffDiffers(_memorySessionRow()));
  // Captured for the same reason: whether this is a conversation that already
  // has turns decides below whether the composer is held or cleared.
  const hadTurns = _sessionHasTurns;
  // …and the PROOF that the session a swap abandons is safe to archive,
  // captured here for the same reason: `_markConversationStarted` resets
  // `_sessionEmptyConfirmed` along with setting `_sessionHasTurns`, so the
  // release helper reading the flag later always found it unproven and the
  // abandoned session stayed live against the concurrency cap.
  const releaseLeaving = swapAgent && _sessionEmptyConfirmed;
  const draftOwner = _composerDraftOwner;
  // The conversation is now under way, so the agent is settled for good: a
  // session's scope/memory/model/budget are fixed at creation and cannot be
  // re-pointed mid-thread. Marking it here rather than at session creation is
  // what keeps an empty "+ New chat" showing its selector.
  _markConversationStarted();
  const ta = $("chat-input");
  // A conversation with turns whose socket is not open waits in
  // `ensureWsReady` for up to six seconds to get it back, and may fail at the
  // end of it: keep the text on screen, locked, until the socket is really
  // there (TEAG-205). A conversation's first message — a new chat, an empty
  // session, an agent swap — still clears at once: its wait is the runner
  // booting, and the cleared box is the feedback that the send registered.
  const holdComposer = !!(ta && !keepComposer && currentChatId && hadTurns && !(ws && ws.readyState === 1));
  if (holdComposer) {
    _holdComposer(ta);
  } else if (ta && !keepComposer) {
    ta.value = "";
    autosizeComposer();
    // The box is empty but the message has not left the tab yet: keep the
    // draft until the socket settles, so a reload in that window loses nothing.
    _saveComposerDraft(text, draftOwner);
    // A sent fold request is done with: its note goes with it.
    _syncFoldCommentNote();
    if (typeof _dropActionNote === "function") {
      sentActionNote = _actionNote;
      _dropActionNote();
    }
  }
  //    Part of that same synchronous feedback: if the newcomer coach-mark is
  //    up over this composer, take it down now. It sits BEFORE the socket
  //    wait deliberately — a runner that boots slowly, or fails outright,
  //    must not leave the card hanging over the input they just used.
  onboardingNoteComposerSubmitted();

  // 2. Make sure we have an open WS. Sending is the gesture that says "I am
  //    still here, try again" — it refills the reconnect budget the way
  //    kai-chat's Retry button does, so a conversation that gave up in the
  //    background gets its automatic recovery back the moment the reader
  //    reaches for it.
  //    For a brand-new chat this calls
  //    newChat() -> openSession(), and openSession wipes
  //    ``#chat-messages`` ``innerHTML`` on entry — so we deliberately
  //    DO NOT render the user bubble or the thinking placeholder yet,
  //    or they'd be gone in 50 ms. openSession also re-shows the
  //    dashboard when the (fresh, empty) session has no history; we
  //    hide it again after ensureWsReady so that side effect doesn't
  //    undo step 1.
  // The conversation this submit belongs to, fixed the moment the socket is
  // settled: everything after this point awaits, and `currentChatId` is
  // whatever the reader has opened since (review on #2701, round 15) — the
  // bubble, the tracker entry and the send all belong to THIS one.
  let submitChatId = null;
  // The last persisted message this tab had on screen in THAT conversation:
  // the reconnect recovery asks the server what it persisted AFTER this one,
  // which is how it tells this submit from an older identical prompt
  // regardless of how long the conversation is (review on #2701). Read here,
  // with the conversation, not later — the transcript on screen after the
  // awaits below may be another conversation's (round 16).
  let afterMessageId = null;
  // What the reader typed, as the draft holds it until the message leaves.
  const draftText = text;
  // The conversation a held composer's text was written for.
  const heldChatId = currentChatId;
  const _restoreReadOnlyDraft = (chatId, bubble = null) => {
    if (!_sessionReadOnlyNotice(chatId)) return false;
    if (!keepComposer) _saveComposerDraft(draftText, draftOwner);
    if (currentChatId !== chatId) return true;
    if (holdComposer) _releaseComposer(ta, null);
    if (ta && !keepComposer && !ta.value) {
      ta.value = draftText;
      autosizeComposer();
    }
    if (!keepComposer) ChatAttachments.restore(pendingAttachments);
    _restoreArtifacts();
    _restoreSelection();
    if (echo && bubble) bubble.remove();
    _localSubmitPending = false;
    _markSessionReadOnly(chatId, _sessionReadOnlyNotice(chatId));
    _journeyCancel("chat_first_token", ws, { unlessMarked: true });
    return true;
  };
  try {
    _resetWsReconnect();
    await ensureWsReady(swapAgent, releaseLeaving, pendingAttachments);
    submitChatId = currentChatId;
    _requireResumableSession(submitChatId);
    afterMessageId = _lastPersistedMessageId();
    if (holdComposer && submitChatId !== heldChatId) {
      // The reader opened another conversation while this one reconnected:
      // the text was not written for it, so nothing is sent — it stays in the
      // composer, unlocked, with what was attached, for the reader to decide.
      _releaseComposer(ta, null);
      // Only what was TAKEN from the composer goes back: a resend's files and
      // chips came from its not-sent row, which still owns them.
      if (!keepComposer) ChatAttachments.restore(pendingAttachments);
      _restoreArtifacts();
      _restoreSelection();
      return;
    }
    if (pendingAttachments.length) await _carryUploadsToChat(pendingAttachments, submitChatId);
    _requireResumableSession(submitChatId);
    if (holdComposer) _releaseComposer(ta, text);
    // The socket is up but the message has not left the tab: the runner may
    // still be booting. The draft keeps it until the send, or a not-sent row,
    // takes over — unless the reader has typed something new since.
    if (ta && !keepComposer && !ta.value.trim()) _saveComposerDraft(draftText, draftOwner);
    hideCapabilities();
    // Re-asserted for exactly the reason hideCapabilities() is, one line up.
    // For a brand-new chat this submit created the session itself, so
    // openSession saw a session id it had never opened and reset the turns
    // flag — flipping the settled thread chrome back into the empty-state hero
    // mid-send. The session is new; the conversation is not.
    _markConversationStarted();
  } catch (err) {
    if (_restoreReadOnlyDraft(heldChatId)) return;
    // A held composer still has the text: unlock it and leave it for the retry.
    if (holdComposer) _releaseComposer(ta, null);
    // An expired or refused login is not a broken chat, and it is the one
    // failure here whose answer is not "try again": 401 shows its own sentence
    // and redirects to sign-in, 403 says the reader has no chat access at all.
    // Both own the status pill legitimately, so this stays.
    const authFailed = handleExpiredSession(err);
    // Gap C (TEAG-126, minimal): `handleExpiredSession` above already
    // scheduled a FULL PAGE navigation to /login for a 401 — the composer
    // refill a few lines below still runs, but it dies with the page a
    // moment later, which is what made the retry silently useless rather
    // than merely inconvenient. `currentChatId` is set by `openSession`
    // before either the history fetch or the ticket mint can 401, so it
    // names the right conversation for every case except a session that
    // never got created at all (nothing to key the draft by there, and the
    // redirect's own `next=` carries no session either — same outcome).
    if (authFailed && err && err.status === 401 && currentChatId) {
      // The attachments that already finished uploading are files in the
      // workspace — only their chips die with the page — so their
      // references ride along; one still uploading cannot (its bytes are
      // in this page's memory). An attachment-only prompt has empty text
      // and is still worth keeping (review on #2701).
      const readyFiles = (pendingAttachments || [])
        .filter((a) => a.status === "ready" && a.path)
        .map((a) => ({ uploadName: a.uploadName, path: a.path, kind: a.kind, uploadId: a.uploadId || null, uploadChatId: a.uploadChatId || null }));
      _stashDraftForSignIn(currentChatId, { typed: text, attachments: readyFiles, artifacts: pendingArtifacts });
    }
    // For every OTHER failure, no status pill. It is the thread's error
    // surface — a pill at the top-right of the chat area — and this catch
    // always hands the reader back to the EMPTY STATE (the calls below), where
    // that corner is ~700px from the composer they just used. The pill and the
    // inline failure fired together for one failure, in two different wordings,
    // both quoting a raw HTTP status at a business reader. The inline one is
    // the one that gets read, and it is the one that carries the retry.
    //
    // The detail is not lost: `err` is still logged, and a reader who needs it
    // has the console. What the screen owes them is what happened and how to
    // try again.
    console.warn("chat: could not start a conversation", err);
    showCapabilities();
    // Step 1 cleared the composer optimistically (a new chat or an agent
    // swap — a held composer still has the text), but no turn ever started:
    // give the text back rather than destroying what they typed. A chat
    // backend that is down must cost a retry, not the message — otherwise
    // the only record of a long prompt is the user's memory of it.
    const taFailed = $("chat-input");
    if (taFailed && !keepComposer && !taFailed.value) {
      taFailed.value = text;
      autosizeComposer();
      if (sentActionNote && sentActionNote.chatId === currentChatId) {
        _actionNote = sentActionNote;
        _syncActionNote();
      }
    }
    // Same reasoning for what was attached: the turn never started, so the
    // screenshot belongs to the retry, not to the void.
    // Only what was TAKEN from the composer goes back: a resend's files and
    // chips came from its not-sent row (`_resendAttachments`,
    // `_resendArtifacts`), which still owns them — put on the strip they
    // rode along with the next, unrelated message while the row kept them.
    if (!keepComposer) ChatAttachments.restore(pendingAttachments);
    _restoreArtifacts();
    _restoreSelection();
    // The turn never started, so nothing is settled — hand the empty state
    // back with the dashboard. Otherwise a chat backend that is down strands
    // the reader in thread chrome for a conversation that never began.
    _markConversationNotStarted();
    // …and say so where the reader is actually looking. On the landing the
    // status bar is a pill in the far top-right corner of the surface, ~700px
    // from the suggestion they just pressed and the composer they just used,
    // so on its own it reads as nothing having happened at all. The retry
    // re-runs this same submit with the same text.
    //
    // LAST, deliberately: `_markConversationNotStarted` repaints the hero,
    // which repaints the suggestion row, which clears any failure showing
    // under it — so a failure raised before that line is wiped by it.
    //
    // Not on the auth paths: 401 is already navigating to sign-in, and 403
    // means the reader cannot chat at all — a retry under the row is an
    // invitation to press the same wall twice.
    if (!authFailed) {
      const notice = _submitFailureNotice(err);
      showSuggestionFailure(notice.message, () => submitUserMessage(text), {
        tone: notice.tone,
        items: notice.items,
      });
    }
    return;
  }
  // 3. Now ``#chat-messages`` is stable — render the user bubble and
  //    the thinking placeholder so the user sees their submit landed
  //    and the agent is working on it.
  // The conversation moved on — yesterday's follow-up chips are stale now,
  // and a previous turn that died without done/finalize must not leave its
  // bubble armed to swallow this turn's tokens.
  _resetStreamingState();
  _clearNextActions();
  // Wait for the uploads, then name the files that made it in the message
  // itself — that line is how the agent learns a file is there at all, and
  // rendering it means the reader can see it too.
  const rawText = text;
  // The message is on screen now; once it leaves — or a not-sent row, the
  // resolver card or another conversation's queue takes it over — the draft
  // has done its job. Only while it is still this message's: anything the
  // reader typed since is theirs.
  const _dropDraft = () => {
    if (!keepComposer && _readComposerDraft(draftOwner) === draftText) _saveComposerDraft("", draftOwner);
  };
  if (pendingAttachments.length) {
    const { ready, failed } = await ChatAttachments.settle(pendingAttachments);
    if (failed.length) {
      showToast(
        failed.length === 1
          ? `${failed[0].uploadName} didn't upload — sending without it.`
          : `${failed.length} attachments didn't upload — sending without them.`,
        "error",
        { durationMs: 6000 },
      );
    }
    if (ready.length) text = ChatAttachments.composeText(text, ready);
  }
  // Asking is an explicit "show me what comes back": a reader parked halfway up
  // the previous turn gets put back on the stream by their own submit, not left
  // watching a transcript that has moved on without them.
  resumeFollowingStream();
  // `echo` is false on exactly one caller: the onboarding gap-resolver's
  // `resubmit`. That path already drew this bubble on the first pass — the
  // draw below happens BEFORE the onboarding takeover check further down, and
  // has to, or the resolver's card would appear above the message it is
  // answering — so re-running the whole function to send the message for real
  // drew the user's own text twice. One `user_msg` on the wire and one row
  // persisted, two bubbles on screen, and a reload made the second vanish.
  //
  // The reverse race: the reconciliation reload above can already be running
  // — wiping `#chat-messages` the instant it started, before this submit
  // ever reached this line — when this point is reached. Waiting for it here
  // is what keeps the bubble below from landing in that empty container
  // ahead of the reconciled history (see `_historyRecheckInFlight`'s own
  // comment). Scoped to THIS chat: a reconciliation for a conversation the
  // reader has since switched away from is none of this submit's concern.
  if (_historyRecheckInFlight && _historyRecheckInFlight.chatId === currentChatId) {
    await _historyRecheckInFlight.promise;
    // An empty result there calls `showCapabilities()` — step 1 already hid
    // it for this submit, and nothing between here and the render below
    // hides it again.
    hideCapabilities();
  }
  if (_restoreReadOnlyDraft(submitChatId)) return;
  // The awaits above — attachments settling, the history reconciliation —
  // can outlive a chat switch: the transcript on screen would then be
  // another conversation's, and nothing of this submit may be drawn into
  // it (round 16). Kept for its own conversation's next open instead, as
  // waiting on the reader; there is no bubble to keep, it was never drawn.
  if (currentChatId !== submitChatId) {
    _dropDraft();
    _pendingUndeliveredSubmits.set(submitId, { chatId: submitChatId, text, el: null, afterMessageId, unsent: true });
    _persistPendingSubmits(submitChatId);
    _attachSubmitArtifacts(submitId, pendingArtifacts);
    _attachSubmitSelection(submitId, pendingSelection);
    return;
  }
  // Still this conversation: read the anchor again from the transcript as
  // it stands NOW (round 17). The awaits above may have redrawn rows that
  // were absent when it was first read, and on a backend that keeps no
  // message identity the recovery matches by text — an older identical row
  // the redraw brought in would have settled a submit that never left.
  afterMessageId = _lastPersistedMessageId();
  // Armed here, immediately before the bubble it protects — not any earlier:
  // a `ready` arriving anywhere before this line (waiting on `ensureWsReady`,
  // settling attachments above) has nothing of THIS submit's on screen yet,
  // so the reconciliation above must stay free to recover a genuinely
  // unrelated turn that finished while this chat was disconnected. Only from
  // here on is there an unpersisted bubble the reconciliation could wipe.
  _localSubmitPending = true;
  _submitCounter++;
  if (echo) renderMessage({ role: "user", content: text });
  // The optimistic bubble just drawn — kept only so that a submit the server
  // never persisted can take it back out of the transcript when the text
  // returns to the composer (TEAG-126); delivered submits never read it.
  const echoedBubble = echo ? [...$("chat-messages").querySelectorAll(".msg.msg-user")].pop() || null : givenEl;
  // The chips the composer showed ride on the echo too (the persisted row
  // carries them server-composed; the echo is drawn before that exists).
  if (echo && echoedBubble) _decorateArtifactChips(echoedBubble, pendingArtifacts);
  if (echo && echoedBubble && pendingSelection) _decorateSelectionQuote(echoedBubble, pendingSelection);
  if (echo && echoedBubble && replyRun) _runCards.decorateEcho(echoedBubble, replyRun);
  // A submit that never leaves this tab AFTER its bubble is on screen and
  // the composer emptied — the readiness wait timing out, the socket gone
  // before the send, the send itself throwing — is tracked under its own id
  // and shown as not sent at once (review on #2701, round 14): an
  // ordinary-looking bubble over an empty composer implied it was sent, and
  // nothing offered a Resend. The status line says why; Resend keeps the id.
  // Filed under the submit's own conversation: shown there at once when it
  // is still the one on screen, kept for that conversation's next open
  // (its reconciliation) when the reader has moved on.
  const _neverLeft = () => {
    _dropDraft();
    _pendingUndeliveredSubmits.set(submitId, { chatId: submitChatId, text, el: echoedBubble, afterMessageId });
    _persistPendingSubmits(submitChatId);
    _attachSubmitArtifacts(submitId, pendingArtifacts);
    _attachSubmitSelection(submitId, pendingSelection);
    _restoreUndeliveredSubmits(submitChatId, { only: submitId, note: false });
  };
  lastUserText = text;
  // History stores what the user TYPED. Recalling a prompt must not re-attach
  // a path to a file this turn already consumed.
  if (_promptHistory[_promptHistory.length - 1] !== rawText && rawText) {
    _promptHistory.push(rawText);
  }
  _historyPos = _promptHistory.length;
  _historyDraft = "";
  _historyBrowsing = false;

  // Chat-driven onboarding: greet once, advance the journey, and — on an empty
  // Stack — resolve the knowledge gap right here before the model runs. When it
  // takes over the turn (gap-resolver card shown, or an "add X" command
  // handled) we skip the model send; the card's CTA calls submitUserMessage
  // again once the Stack is ready.
  try {
    // rawText, not the composed text: the gap resolver matches on what the
    // user typed ("add sales"), and an appended attachment line is not part
    // of that sentence. `composedText` (the SETTLED message, attachment
    // reference already merged in) rides along separately — the gap
    // resolver's resubmit sends that, not `rawText`, or an attachment-only
    // prompt would resubmit empty and never reach the model.
    // `bubble`: the one drawn above stays as the message's and rides with
    // the resolver's card — its resubmit hands it back in as the echo, so a
    // send that then fails marks THIS bubble not sent instead of drawing
    // the text a second time, and two cards open at once each keep their
    // own (review on #2701, rounds 12-13).
    const onboardingTook = await onboardingOnUserMessage(rawText, { composedText: text, bubble: echoedBubble, artifacts: pendingArtifacts, selection: pendingSelection });
    if (onboardingTook) {
      _dropDraft();
      if (onboardingTook !== "resubmit") _restoreSelection();
      setTurnInFlight(false);
      return;
    }
  } catch (_) {
    /* onboarding is best-effort — never block the chat on it */
  }

  if (_restoreReadOnlyDraft(submitChatId, echoedBubble)) return;
  _reattachGuessedTurn = false;   // this turn is the submit's, not a reattach's guess
  setTurnInFlight(true, { immediate: true });
  // `_turnInFlight` now stands in for it on the reconciliation guard above.
  _localSubmitPending = false;
  // Arm the long-run nudge here — AFTER the onboarding takeover check, so a
  // turn that never reaches the model (gap resolver, "add X") doesn't start a
  // clock, and BEFORE the runner-ready wait, because a slow runner is exactly
  // the kind of wait worth being pinged about.
  onboardingNoteTurnStarted();

  // 4. Wait for the server's ``ready`` frame before sending the first
  //    ``user_msg`` — see ``serverReadyPromise`` definition for why.
  //    After the first ready of a session this promise is already
  //    resolved, so subsequent messages flow through with zero added
  //    latency.
  try {
    await Promise.race([
      serverReadyPromise,
      new Promise((_, rej) => setTimeout(() => rej(new Error("server-ready timeout 30 s")), 30000)),
    ]);
  } catch (err) {
    if (_restoreReadOnlyDraft(submitChatId, echoedBubble)) return;
    setStatus(`Runner did not become ready: ${err.message}`, "error");
    // The turn never started, so it must not keep reading as one: before
    // #2156 these two paths cleared the dots and left the Stop button up for
    // the rest of the session — the same lie as the bug this fixes, told the
    // other way round.
    setTurnInFlight(false);
    // These two bail out before any frame is ever received, so the terminal-frame
    // handlers above never fire — disarm the nudge here or it would fire 45 s
    // later against a turn that died at the door.
    onboardingNoteTurnEnded();
    _neverLeft();
    return;
  }
  if (_restoreReadOnlyDraft(submitChatId, echoedBubble)) return;
  if (!ws || ws.readyState !== 1) {
    setStatus("WebSocket dropped before runner became ready.", "error");
    setTurnInFlight(false);
    onboardingNoteTurnEnded();
    _neverLeft();
    return;
  }
  if (currentChatId !== submitChatId) {
    // The reader opened another conversation while this one waited: `ws` is
    // that conversation's socket now, and this text must not go down it.
    // Kept for its own conversation's next open; the turn state on screen
    // is the other conversation's and is left alone.
    _neverLeft();
    return;
  }
  try {
    // `artifacts` (refs only) rides beside the text when chips were staged:
    // the server resolves each as the sender and refuses the whole message
    // (an `error` frame naming this submit) when one is not readable — see
    // `_takeBackRefusedArtifacts`.
    ws.send(JSON.stringify({ type: "user_msg", text, client_msg_id: submitId, ..._artifactsField(picker, pendingArtifacts), ...(pendingSelection ? { selection: pendingSelection.wire } : {}), ...(replyRun ? { reply_to_run_id: replyRun.runId } : {}) }));
    _dropDraft();
    _claimComposerDraft(submitChatId);
    const stillReplying = _runCards.currentReply();
    if (replyRun && stillReplying && stillReplying.runId === replyRun.runId) _runCards.clearReply();
  } catch (_) {
    // Closed between the readiness check and the send: nothing left.
    setStatus("WebSocket dropped before the message could be sent.", "error");
    setTurnInFlight(false);
    onboardingNoteTurnEnded();
    _neverLeft();
    return;
  }
  // Only now is it an accept: the message left. Every earlier return above
  // (onboarding takeover, runner not ready, socket dropped) records nothing.
  // Compared against the RAW composer text: an attachment reference the
  // composer appended is not the reader editing the suggestion.
  _recordNextActionAccept(nextActionSeed, rawText);
  _journeyTag("chat_first_token", ws);
  // From here until we hear back, this submit's fate is unknown to the
  // client — there is no delivery ack on this wire. See
  // `_pendingUndeliveredSubmits`' own comment (TEAG-126).
  _pendingUndeliveredSubmits.set(submitId, { chatId: submitChatId, text, el: echoedBubble, afterMessageId });
  _persistPendingSubmits(submitChatId);
  _attachSubmitArtifacts(submitId, pendingArtifacts);
  _attachSubmitAttachments(submitId, pendingAttachments);
  _attachSubmitSelection(submitId, pendingSelection);
}

/** Artifacts a resend hands back to `submitUserMessage`, keyed by the
 *  submit id it keeps (`_resendUnsentSubmit`); read and dropped at the top
 *  of the submit. A handoff rather than an option so the signature every
 *  pinned caller uses stays what it is. */
const _resendArtifacts = new Map();

/** The files a resend hands back the same way: a not-sent row owns the
 *  files it was sent with, and its Resend is what sends them again — so a
 *  refusal of the resent message still finds them on the new entry. */
const _resendAttachments = new Map();

const _resendSelections = new Map();

function _attachSubmitSelection(submitId, selection) {
  const p = _pendingUndeliveredSubmits.get(submitId);
  if (!p || !selection || !selection.wire) return;
  p.selection = selection;
  _persistPendingSubmits(p.chatId);
}

function _decorateSelectionQuote(el, selection) {
  if (!el || !selection || !selection.staged || el.querySelector(".msg-selection-quote")) return;
  const body = el.querySelector(".msg-body") || el;
  const quote = document.createElement("span");
  quote.className = "msg-selection-quote";
  const d = window.ArtifactSelectionPanel ? window.ArtifactSelectionPanel.describe(selection.staged) : null;
  quote.textContent = (d && d.text) || "";
  if (quote.textContent) body.insertBefore(quote, body.firstChild);
}

/** The send is refused client-side while the picker holds more chips than
 *  the cap — only a restore that must not drop anything puts it there.
 *  True when refused (the strip's own sentence is toasted); the server's
 *  cap stays the backstop. */
function _refuseOverCapArtifacts(picker) {
  if (!picker || typeof picker.overCap !== "function" || !picker.overCap()) return false;
  showToast(picker.overCapLabel(), "warn");
  return true;
}

/** Record the chips a tracked submit carried, so a take-back can re-stage
 *  them and a resend can send them again. */
function _attachSubmitArtifacts(submitId, artifacts) {
  const p = _pendingUndeliveredSubmits.get(submitId);
  if (!p || !Array.isArray(artifacts) || !artifacts.length) return;
  p.artifacts = artifacts;
  // Saved with the tracker: a Resend after a refresh sends them again
  // (review P2 — an artifact-only message used to vanish).
  _persistPendingSubmits(p.chatId);
}

/** Record the files a tracked submit carried (the ones that did not fail
 *  to upload), so a refused message's Restore can hand them back to the
 *  attachment strip as chips and a refresh keeps the ready ones
 *  (`_persistPendingSubmits`). */
function _attachSubmitAttachments(submitId, attachments) {
  const p = _pendingUndeliveredSubmits.get(submitId);
  const files = (Array.isArray(attachments) ? attachments : []).filter((a) => a && a.status !== "failed");
  if (!p || !files.length) return;
  p.attachments = files;
  _persistPendingSubmits(p.chatId);
}

/** A resubmit that carries artifacts (the onboarding gap resolver's card,
 *  which re-sends the message it interrupted): a fresh submit id with the
 *  chips parked for `submitUserMessage` to pick up. */
function _submitIdCarrying(artifacts, selection) {
  const id = _newSubmitId();
  if (Array.isArray(artifacts) && artifacts.length) _resendArtifacts.set(id, artifacts);
  if (selection && selection.wire) _resendSelections.set(id, selection);
  return id;
}

/** The persisted row's raw text behind a split (chips + question) row, as a
 *  closed disclosure — the parse has no server marker, so what a row hides
 *  behind its chips is always one click away (review: a forged block from
 *  another sender must not be able to hide text from the owner). */
function _originalTextDisclosure(content) {
  const details = document.createElement("details");
  details.className = "msg-artifact-original";
  const summary = document.createElement("summary");
  summary.textContent = "Show original text";
  details.appendChild(summary);
  const pre = document.createElement("pre");
  pre.className = "msg-artifact-original__text";
  pre.textContent = String(content || "");
  details.appendChild(pre);
  return details;
}

/** `{ artifacts: [{ref}] }` for the frame when chips were staged, `{}` otherwise. */
function _artifactsField(picker, artifacts) {
  return picker && Array.isArray(artifacts) && artifacts.length ? { artifacts: picker.toWire(artifacts) } : {};
}

/** The text-only chip row for attached artifacts (title · vN) — the same
 *  node a persisted row's block renders as, prepended to a bubble drawn
 *  from the bare text (the optimistic echo, an unsent re-draw). */
function _artifactChipsNode(items) {
  const chips = document.createElement("div");
  chips.className = "msg-artifact-chips";
  for (const item of items) {
    const chip = document.createElement("span");
    chip.className = "msg-artifact-chip";
    chip.appendChild(iconEl("file-text", "msg-artifact-chip-icon"));
    const label = document.createElement("span");
    label.textContent = window.ChatArtifactPicker.chipLabel(item);
    chip.appendChild(label);
    chips.appendChild(chip);
  }
  return chips;
}

const _sentConversions =
  typeof ChatConversionBadge !== "undefined"
    ? ChatConversionBadge.sentTracker({
        fetchList: () => api("/api/chat/uploads"),
        getChatId: () => currentChatId,
      })
    : null;

function _uploadChipsNode(files, createdAt) {
  const chips = document.createElement("div");
  chips.className = "msg-artifact-chips msg-upload-chips";
  for (const file of files) {
    const chip = document.createElement("span");
    chip.className = "msg-artifact-chip msg-upload-chip";
    chip.appendChild(iconEl("file-text", "msg-artifact-chip-icon"));
    const label = document.createElement("span");
    label.textContent = file.name;
    chip.appendChild(label);
    chips.appendChild(chip);
    if (_sentConversions) _sentConversions.track(chip, file.name, createdAt);
  }
  return chips;
}

function _decorateArtifactChips(el, items) {
  if (!el || !window.ChatArtifactPicker || !Array.isArray(items) || !items.length) return;
  if (el.querySelector(".msg-artifact-chips:not(.msg-upload-chips)")) return;
  const body = el.querySelector(".msg-body") || el;
  body.insertBefore(_artifactChipsNode(items), body.firstChild);
}

/** A submit the server refused for its artifacts (`artifact_not_found`,
 *  `artifacts_invalid` — an `error` frame naming the submit, `persisted:
 *  false`): the message never became a row. The entry STAYS in the tracker,
 *  flagged, drawn as "Not sent" with Restore and Discard — whatever the
 *  composer holds. Nothing moves into the composer on its own: text put back
 *  there merged with a draft typed since, chips put back there evicted the
 *  reader's newer picks under the cap, and a one-time note offering them
 *  back was retired by the next user bubble — three ways the message was lost.
 *  The row owns the message — its text, its artifact chips and its uploaded
 *  files — durable across a reload, spared by the nack that follows the
 *  error frame (`_settlePendingSubmit`), and the reader's to settle: Restore
 *  (`_restoreRefusedSubmit`) is the only way its content enters the
 *  composer. The note the generic error path renders right after says why
 *  it was refused. */
function _takeBackRefusedArtifacts(chatId, clientMsgId) {
  if (!clientMsgId || chatId !== currentChatId) return false;
  const p = _pendingUndeliveredSubmits.get(clientMsgId);
  if (!p) return false;
  p.refused = true;
  _markUnsent(clientMsgId, p);
  return true;
}

/** Restore on a refused submit's "Not sent" row (and what a Resend on one
 *  does instead of sending — the same unreadable reference would only be
 *  refused again): out of the tracker, its bubble down, its text into the
 *  composer — never over a draft typed since: appended after it, on its own
 *  paragraph — its chips staged, and its uploaded files back in the
 *  attachment strip as chips with their lines taken out of the text
 *  (`ChatAttachments.stripLines`, the inverse of `composeText`). ALL OR
 *  NOTHING: when the row's chips or files would not fit beside what is
 *  staged, nothing moves (no chip is dropped from either side), the row
 *  stays and says what to do. True when restored. */
function _restoreRefusedSubmit(id) {
  const p = _pendingUndeliveredSubmits.get(id);
  if (!p || !p.refused || p.chatId !== currentChatId) return false;
  const picker = window.ChatArtifactPicker || null;
  const arts = Array.isArray(p.artifacts) ? p.artifacts : [];
  const files = (Array.isArray(p.attachments) ? p.attachments : []).filter((f) => f && f.status === "ready" && f.path);
  if (picker && arts.length && !picker.canStage(arts)) {
    _noteOnUnsentRow(p.el, "Remove some attached artifacts first.");
    return false;
  }
  if (files.length && !ChatAttachments.canAdd(files.length)) {
    _noteOnUnsentRow(p.el, "Remove some attached files first.");
    return false;
  }
  if (p.selection && !_canRestoreDockSelection(p.selection)) {
    _noteOnUnsentRow(p.el, "Show the same artifact version beside the chat, or clear the current selection, then Restore.");
    return false;
  }
  _pendingUndeliveredSubmits.delete(id);
  _persistPendingSubmits(p.chatId);
  if (p.el && p.el.isConnected) p.el.remove();
  const ta = $("chat-input");
  const text = files.length ? ChatAttachments.stripLines(p.text, files) : p.text;
  if (ta && text) {
    ta.value = ta.value.trim() ? ta.value.replace(/\s+$/, "") + "\n\n" + text : text;
    autosizeComposer();
  }
  for (const f of files) ChatAttachments.addUploaded({ uploadName: f.uploadName, path: f.path, kind: f.kind, uploadChatId: p.chatId, uploadId: f.uploadId || null });
  if (picker && arts.length) picker.restore(arts);
  if (p.selection) _restoreDockSelection(p.selection);
  return true;
}

/** One short sentence on a "Not sent" row (replacing the last one), for a
 *  Restore that could not go through. */
function _noteOnUnsentRow(el, text) {
  const row = el && el.isConnected ? el.querySelector(".msg-unsent") : null;
  if (!row) return;
  let note = row.querySelector(".msg-unsent__note");
  if (!note) {
    note = document.createElement("span");
    note.className = "msg-unsent__note";
    row.appendChild(note);
  }
  note.textContent = text;
}

/** Publish the composer's REAL height as `--chat-composer-h` on the shell.
 *
 *  Inside an active thread the composer floats over the transcript
 *  (`position: absolute`, see chat.css `.has-thread`), and the padding that
 *  kept the last turn clear of it was a constant sized for one line. Past
 *  roughly four lines the composer grew up over the conversation — which is
 *  worst in exactly the case that makes it grow: writing a long answer to a
 *  question you need to keep reading (#1974). Measuring instead means growth
 *  shrinks the scroll region rather than covering it.
 *
 *  Cheap by construction: one offsetHeight read on a change we already
 *  handle, and a no-op on the empty-state layout, where the composer is in
 *  normal flow and the variable goes unused. */
function _syncComposerHeightVar() {
  const form = $("chat-form");
  const shell = document.querySelector(".cloud-chat-shell");
  if (!form || !shell) return;
  const next = `${Math.ceil(form.offsetHeight)}px`;
  if (shell.style.getPropertyValue("--chat-composer-h") === next) return;
  // Hold the reader's place across the change. What grows is the padding
  // BELOW the last turn, so reserving the space without this only moves the
  // scroll floor: the composer still rises over the text that was above it,
  // which is the overlap being fixed. Measuring from the bottom — the edge
  // the composer moves — and restoring that distance is what turns growth
  // into "the transcript scrolls up" instead of "the transcript is covered".
  const msgs = $("chat-messages");
  const fromBottom = msgs ? msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight : 0;
  shell.style.setProperty("--chat-composer-h", next);
  if (msgs) {
    msgs.scrollTop = msgs.scrollHeight - msgs.clientHeight - fromBottom;
    // Ours, not the reader's — and it can move UP when the composer shrinks
    // back. Unrecorded, growing the composer mid-turn would read as scrolling
    // away and quietly stop the answer from following itself.
    noteSelfScroll(msgs);
  }
}

/** Resize the composer textarea to fit its content, capped at 220px
 *  (matches max-height in chat.css). Reset to ``auto`` first so the
 *  scrollHeight calculation isn't dragged down by the last value. */
function autosizeComposer() {
  const ta = $("chat-input");
  if (!ta) return;
  // Every write to the composer — typing, a chip, history, a refill — ends
  // here, which makes this the one place the tab's draft stays in step with
  // what is on screen (TEAG-205).
  _saveComposerDraft(ta.value);
  ta.style.height = "auto";
  // Empty composer → keep the CSS height (rows / min-height). In the
  // centered empty-state column a textarea's scrollHeight comes back as
  // the column height rather than its single-line content height, which
  // would pin the composer at its 220px max on load. Only measure to
  // grow once there is actual content.
  if (ta.value.trim() === "") {
    _syncComposerHeightVar();
    return;
  }
  ta.style.height = Math.min(ta.scrollHeight, 220) + "px";
  _syncComposerHeightVar();
}

// The composer also changes height for reasons no keystroke reports — the
// window resizing under a wrapped line, or an attachment row appearing. Observing the form covers all of them with one rule instead of a
// call site per cause; the polyfill-free fallback is the autosize path above,
// which already covers typing.
if (typeof ResizeObserver === "function") {
  const _composerForm = $("chat-form");
  if (_composerForm) new ResizeObserver(_syncComposerHeightVar).observe(_composerForm);
}

const _THREAD_TOP_ROW_SELECTOR =
  ".cloud-chat-main > .cloud-chat-tools-note, .cloud-chat-main > .cloud-chat-topic-banner, .cloud-chat-main > .cloud-chat-subject, .cloud-chat-main > .cloud-chat-artifacts, .cloud-chat-main > .cloud-chat-artifact-questions";

function _syncThreadTopHeightVar() {
  const shell = document.querySelector(".cloud-chat-shell");
  if (!shell) return;
  let total = 0;
  document.querySelectorAll(_THREAD_TOP_ROW_SELECTOR).forEach((row) => {
    if (!row.hidden) total += Math.ceil(row.offsetHeight);
  });
  const next = `${total}px`;
  if (shell.style.getPropertyValue("--chat-thread-top-h") === next) return;
  shell.style.setProperty("--chat-thread-top-h", next);
}

if (typeof ResizeObserver === "function") {
  const _threadTopObserver = new ResizeObserver(_syncThreadTopHeightVar);
  document.querySelectorAll(_THREAD_TOP_ROW_SELECTOR).forEach((row) => _threadTopObserver.observe(row));
}

// #new-chat is the sidebar's +New chat button (topnav) OR the rail's
// "New chat" nav item, which is an <a href="/chat">. On /chat we start a
// fresh conversation IN PLACE, so preventDefault() stops the anchor from
// also navigating (a no-op for the topnav <button>). On every other page
// chat.js isn't loaded, so that same rail anchor just navigates to /chat.
/** Start a fresh conversation from a user gesture, recovering visibly if the
 *  session cannot be created. Shared by the +New chat control and the `n`
 *  shortcut — the shortcut used to call `newChat()` bare, so a refused create
 *  (rate limit, chat disabled, engine down) became an unhandled rejection and
 *  the keypress did nothing at all, with nothing said. */
async function startNewChatFromGesture() {
  // Nothing is hidden up front. What is on screen is either the landing —
  // which this gesture is about to show AGAIN, so taking it down first only
  // dropped the composer to the foot of an empty panel for the create +
  // sidebar + history round trips and then popped it back up — or a thread,
  // where the hero is already hidden and the call did nothing. `newChat`
  // draws the new session's landing the moment the create returns.
  const journey = _journeyStart("chat_new");
  _pendingMemoryOff = false;
  try {
    await newChat();
  } catch (err) {
    _journeyDrop("chat_new", journey);
    // Session creation failed (backend down / chat disabled): restore the
    // pre-conversation state instead of leaving a blank panel, and say why.
    // Fully reset the session pointers too — otherwise the next submit
    // would silently continue the PREVIOUS conversation over its old WS
    // while the user believes they're starting fresh.
    if (ws) { ws.close(); ws = null; }
    currentChatId = null;
    _syncSubjectLine(null);
    _syncArtifactsStrip(null);
    ChatAttachments.setChatId(currentChatId);
    window.agnesSessionStatus?.setCurrent(null);
    // "New chat" is an explicit ask for the default agent, so a pick from the
    // previous landing must not survive the failed create either.
    _clearPendingAgent();
    _switchComposerDraft(null);
    _syncSessionUrl(null);
    markActiveSidebar(null);
    $("chat-messages").innerHTML = "";
    _clearQuestionIsland();
    _endToolGroup();
    showCapabilities();
    setThreadTitle(null);
    _publishAgentConversation(null);
    if (!handleExpiredSession(err)) {
      setStatus(chatErrorCopy(err.message, err.code || "session_create_failed"), "error");
    }
  }
}

$("new-chat")?.addEventListener("click", (e) => {
  e.preventDefault();
  startNewChatFromGesture();
});

$("chat-form").onsubmit = async (e) => {
  e.preventDefault();
  // The text on screen is already on its way — see `_holdComposer`.
  if (_composerHeld) return;
  if (_agentPaused(_selectedAgent())) return;
  const text = $("chat-input").value.trim();
  await submitUserMessage(text);
};

// Enter sends, Shift+Enter inserts a newline. IME composition is left
// alone (``isComposing`` is true while a CJK candidate is open —
// submitting then would eat the user's in-progress input). The textarea
// retains its native newline behavior for Shift+Enter so multi-line
// prompts stay possible. When the slash menu (see below) is open, arrow
// keys / Enter / Tab / Escape are claimed by it first.
$("chat-input").addEventListener("focus", () => prewarmSession(currentChatId));

$("chat-input").addEventListener("keydown", (e) => {
  if (_isComposingEvent(e)) return;
  if (_slashMenu.open) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      _slashMenu.selected = Math.min(_slashMenu.selected + 1, _slashMenu.filtered.length - 1);
      _refreshSlashMenuSelection();
      return;
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      _slashMenu.selected = Math.max(_slashMenu.selected - 1, 0);
      _refreshSlashMenuSelection();
      return;
    } else if (e.key === "Escape") {
      e.preventDefault();
      closeSlashMenu();
      return;
    } else if ((e.key === "Enter" || e.key === "Tab") && _slashMenu.filtered.length > 0) {
      if (_slashMenu_selectCurrent()) {
        e.preventDefault();
        return;
      }
    }
  }
  // Recall this chat's own sent messages, shell-history style. ArrowUp only
  // starts browsing once the caret is already at the very top of the draft
  // (so it first moves you through a multi-line message the normal way,
  // same as a shell only recalling once you're on the top line); once
  // browsing is underway either key keeps cycling regardless of caret
  // position so Up/Down chain smoothly like a real history stack.
  if ((e.key === "ArrowUp" || e.key === "ArrowDown") && !_composerHeld) {
    const ta = e.target;
    const atStart = ta.selectionStart === 0 && ta.selectionEnd === 0;
    if (e.key === "ArrowUp" && (_historyBrowsing || atStart) && _historyPos > 0) {
      e.preventDefault();
      if (_historyPos === _promptHistory.length) _historyDraft = ta.value;
      _historyPos -= 1;
      _historyBrowsing = true;
      _setComposerText(ta, _promptHistory[_historyPos]);
      // Caret to the END, matching the ArrowDown branch below and the shell
      // history this is modelled on. Caret-at-0 would put it in the one place
      // a reader recalling a prompt to tweak its tail has to navigate away
      // from — and, since `_historyBrowsing` makes further Up/Down
      // caret-independent, it bought nothing.
      const upPos = ta.value.length;
      ta.setSelectionRange(upPos, upPos);
      autosizeComposer();
      return;
    } else if (e.key === "ArrowDown" && _historyBrowsing && _historyPos < _promptHistory.length) {
      e.preventDefault();
      _historyPos += 1;
      _setComposerText(ta, _historyPos === _promptHistory.length ? _historyDraft : _promptHistory[_historyPos]);
      if (_historyPos === _promptHistory.length) _historyBrowsing = false;
      const pos = ta.value.length;
      ta.setSelectionRange(pos, pos);
      autosizeComposer();
      return;
    }
  }
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("chat-form").dispatchEvent(new SubmitEvent("submit", { cancelable: true }));
  } else if (e.key === "Escape") {
    const ta = e.target;
    ta.blur();
    _shortcutArmed = ta.value === "" && !_composerHeld && !ta.readOnly && !ta.disabled;
    _shortcutArmingEvent = e;
  }
});
$("chat-input").addEventListener("beforeinput", (e) => {
  const ta = e.target;
  _slashSession.pending =
    e.inputType === "insertText" &&
    e.data === "/" &&
    ta.value === "" &&
    document.activeElement === ta &&
    !_composerHeld &&
    !_isComposingEvent(e);
});
$("chat-input").addEventListener("input", (e) => {
  _composerInputGen += 1;
  // A composer emptied by hand no longer holds a suggestion: whatever the
  // reader types next is theirs, not an edit of a chip (spec 2026-09-16 §1.1).
  if (_composerSeed && !$("chat-input").value.trim()) _composerSeed = null;
  // A manual edit ends history browsing — it becomes the new draft, so the
  // next ArrowUp starts over from the newest entry rather than resuming
  // mid-history with a value that no longer matches what's stored there.
  _historyPos = _promptHistory.length;
  _historyBrowsing = false;
  autosizeComposer();
  _trackSlashSession(e);
  _onSlashInputChanged();
  // An edited fold request is the reader's own text now; drop its note.
  _syncFoldCommentNote();
  if (!e.target.value.trim() && typeof _dropActionNote === "function") _dropActionNote();
});

// ---------- Slash menu (skills/commands) ----------------------------------
// Typing "/" as the very first character of an otherwise-empty composer
// opens a filterable menu fed by GET /api/chat/skills (server-normalized,
// RBAC-filtered skills merged with — currently empty — recognized
// commands; see app/chat/skills_catalog.py). Continuing to type narrows
// the list by prefix; selecting (click, or Enter/Tab while a match is
// highlighted) inserts "/name " and closes the menu. A trailing space (or
// any character breaking the "/token" shape) closes it — the user is just
// typing a message that happens to start with a slash.

const _slashMenu = { open: false, selected: 0, filtered: [], needle: null, gen: 0 };
const _slashSession = { pending: false, active: false };
let _imeComposing = false;

function _isComposingEvent(e) {
  return Boolean(e.isComposing) || e.keyCode === 229 || _imeComposing;
}

function _trackSlashSession(e) {
  const typed = e.inputType === "insertText" || (e.inputType || "").startsWith("delete");
  if (_slashSession.pending && e.inputType === "insertText" && $("chat-input").value === "/") {
    _slashSession.active = true;
  } else if (!typed || _isComposingEvent(e)) {
    _slashSession.active = false;
  }
  _slashSession.pending = false;
}

// Fetched once per page load and cached — the catalog doesn't change
// mid-session. A failure (network blip, chat not granted after all)
// degrades to an empty list rather than blocking the composer.
let _slashItemsPromise = null;
function _fetchSlashItems() {
  if (!_slashItemsPromise) {
    _slashItemsPromise = api("/api/chat/skills")
      .then((body) => {
        const skills = (body?.skills || []).map((s) => ({ ...s, kind: "skill" }));
        const commands = (body?.commands || []).map((c) => ({ ...c, kind: "command" }));
        return [...skills, ...commands];
      })
      .catch(() => []);
  }
  return _slashItemsPromise;
}

/** Return the "/token" the user is currently typing, or null when the
 *  composer isn't in slash-trigger shape (must be the ENTIRE value —
 *  a slash anywhere else in a longer message is just punctuation). */
function _slashQuery() {
  const ta = $("chat-input");
  if (!ta) return null;
  const m = ta.value.match(/^\/(\S*)$/);
  return m ? m[1] : null;
}

function _renderSlashMenuResults(items, needle) {
  const ul = $("chat-slash-menu-results");
  if (!ul) return;
  ul.innerHTML = "";
  const q = needle.toLowerCase();
  const matches = items.filter((it) => !q || it.name.toLowerCase().startsWith(q));
  _slashMenu.filtered = matches;
  if (matches.length === 0) {
    const empty = document.createElement("li");
    empty.className = "cloud-chat-slash-menu-empty";
    empty.textContent = needle
      ? `No skill or command matches "/${needle}"`
      : "No skills or commands available.";
    ul.appendChild(empty);
    return;
  }
  if (_slashMenu.selected >= matches.length) _slashMenu.selected = 0;
  matches.forEach((it, i) => {
    const li = document.createElement("li");
    if (i === _slashMenu.selected) li.classList.add("is-selected");
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", i === _slashMenu.selected ? "true" : "false");

    const name = document.createElement("span");
    name.className = "cloud-chat-slash-menu-name";
    name.textContent = `/${it.name}`;
    li.appendChild(name);

    if (it.description) {
      const desc = document.createElement("span");
      desc.className = "cloud-chat-slash-menu-desc";
      desc.textContent = it.description;
      li.appendChild(desc);
    }

    if (it.source) {
      const src = document.createElement("span");
      src.className = "cloud-chat-slash-menu-source";
      src.textContent = it.source;
      li.appendChild(src);
    }

    li.onmouseenter = () => {
      _slashMenu.selected = i;
      _refreshSlashMenuSelection();
    };
    li.onclick = () => _slashMenu_selectCurrent();
    ul.appendChild(li);
  });
}

function _refreshSlashMenuSelection() {
  const ul = $("chat-slash-menu-results");
  if (!ul) return;
  const items = ul.querySelectorAll("li:not(.cloud-chat-slash-menu-empty)");
  items.forEach((li, i) => {
    const on = i === _slashMenu.selected;
    li.classList.toggle("is-selected", on);
    li.setAttribute("aria-selected", on ? "true" : "false");
    if (on) li.scrollIntoView({ block: "nearest" });
  });
}

async function openSlashMenu(needle) {
  const wrap = $("chat-slash-menu");
  if (!wrap) return;
  const gen = ++_slashMenu.gen;
  _slashMenu.open = true;
  _slashMenu.selected = 0;
  _slashMenu.needle = null;
  wrap.hidden = false;
  const items = await _fetchSlashItems();
  // The composer may have moved on (menu closed, query changed) while the
  // fetch was in flight — bail rather than render stale/mismatched results.
  if (!_slashMenu.open || gen !== _slashMenu.gen || _slashQuery() !== needle) return;
  _renderSlashMenuResults(items, needle);
  _slashMenu.needle = needle;
}

function closeSlashMenu() {
  _slashSession.active = false;
  _slashMenu.gen += 1;
  if (!_slashMenu.open) return;
  _slashMenu.open = false;
  _slashMenu.filtered = [];
  _slashMenu.needle = null;
  const wrap = $("chat-slash-menu");
  if (wrap) wrap.hidden = true;
}

function _slashCompletionIsCurrent(it) {
  const ta = $("chat-input");
  const q = _slashQuery();
  if (!ta || !it || !_slashSession.active || document.activeElement !== ta) return false;
  if (q === null || q !== _slashMenu.needle || !it.name.toLowerCase().startsWith(q.toLowerCase())) return false;
  return ta.selectionStart === ta.value.length && ta.selectionEnd === ta.value.length;
}

function _slashMenu_selectCurrent() {
  const it = _slashMenu.filtered[_slashMenu.selected];
  if (!_slashCompletionIsCurrent(it)) {
    closeSlashMenu();
    return false;
  }
  const ta = $("chat-input");
  _setComposerText(ta, `/${it.name} `);
  autosizeComposer();
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
  closeSlashMenu();
  return true;
}

function _onSlashInputChanged() {
  const q = _slashQuery();
  if (q === null || !_slashSession.active || document.activeElement !== $("chat-input")) {
    closeSlashMenu();
    return;
  }
  openSlashMenu(q);
}

$("chat-input").addEventListener("blur", () => closeSlashMenu());
$("chat-input").addEventListener("compositionstart", () => closeSlashMenu());
$("chat-slash-menu")?.addEventListener("mousedown", (e) => e.preventDefault());

let _shortcutArmed = false;
let _shortcutArmingEvent = null;
const _MODIFIER_ONLY_KEYS = new Set(["Shift", "Control", "Alt", "Meta", "AltGraph", "CapsLock"]);

function _modalSurfaceOpen() {
  return [...document.querySelectorAll("dialog[open], [aria-modal='true']")].some(
    (el) => el.getClientRects().length > 0,
  );
}

function _shortcutContextAllows(e) {
  if (e.defaultPrevented || e.repeat || e.metaKey || e.ctrlKey || e.altKey || _isComposingEvent(e)) return false;
  const ta = $("chat-input");
  if (!ta || ta.value !== "" || ta.readOnly || ta.disabled || _composerHeld) return false;
  const background = [document.body, document.documentElement, null];
  if (!background.includes(document.activeElement) || !background.includes(e.target)) return false;
  if (_modalSurfaceOpen()) return false;
  const selection = window.getSelection?.();
  return !(selection && selection.rangeCount > 0 && !selection.isCollapsed);
}

function _disarmShortcut() {
  _shortcutArmed = false;
}

document.addEventListener("compositionstart", () => {
  _imeComposing = true;
  _disarmShortcut();
}, true);
document.addEventListener("compositionend", () => {
  _imeComposing = false;
}, true);
document.addEventListener("focusout", () => {
  _imeComposing = false;
}, true);
document.addEventListener("pointerdown", _disarmShortcut, true);
document.addEventListener("focusin", _disarmShortcut, true);
window.addEventListener("blur", _disarmShortcut);

document.addEventListener("keydown", (e) => {
  if (e === _shortcutArmingEvent) return;
  const armed = _shortcutArmed;
  const k = e.key || "";
  if (!_MODIFIER_ONLY_KEYS.has(k) || _isComposingEvent(e)) _disarmShortcut();
  if (!armed || (k !== "n" && k !== "N" && k !== "/") || !_shortcutContextAllows(e)) return;
  e.preventDefault();
  if (k === "/") $("chat-input").focus();
  else startNewChatFromGesture();
});

$("cancel-btn").onclick = () => { requestStop(); };

let _stopGeneration = 0;
let _socketStopWait = null;

function _clearSocketStopWait() {
  if (_socketStopWait) clearTimeout(_socketStopWait.timer);
  _socketStopWait = null;
}

function _settleSocketStop(outcome) {
  if (!_socketStopWait) return;
  const { chatId } = _socketStopWait;
  _clearSocketStopWait();
  const copy = socketStopCopy(outcome);
  if (copy && chatId === currentChatId) setStatus(copy, outcome === "published" ? "info" : "warn");
}

async function _stopRunningTurnOverHttp(chatId) {
  let result;
  try {
    result = await api(`/api/chat/sessions/${chatId}/turns/cancel`, {
      method: "POST",
      body: JSON.stringify({ turn_ids: [] }),
    });
  } catch (err) {
    if (err && [401, 403, 404].includes(err.status)) {
      handleExpiredSession(err);
      return;
    }
    if (chatId === currentChatId) setStatus(STOP_COPY.unconfirmed, "error");
    return;
  }
  const copy = stopSignalCopy(result && result.signal);
  if (chatId !== currentChatId || (copy === STOP_COPY.sent && !_turnInFlight)) return;
  setStatus(copy, "warn");
}

function _sendSocketCancel(chatId, socket = ws) {
  const waiting = _socketStopWait && _socketStopWait.chatId === chatId && _socketStopWait.socket === socket;
  if (waiting && socket.readyState === WebSocket.OPEN) return;
  _clearSocketStopWait();
  if (!socket || socket.readyState !== WebSocket.OPEN) {
    _stopRunningTurnOverHttp(chatId);
    return;
  }
  try {
    socket.send(JSON.stringify({ type: "cancel" }));
  } catch (_) {
    _stopRunningTurnOverHttp(chatId);
    return;
  }
  const timer = setTimeout(() => {
    if (!_socketStopWait || _socketStopWait.timer !== timer) return;
    _socketStopWait = null;
    if (chatId === currentChatId) _stopRunningTurnOverHttp(chatId);
  }, SOCKET_STOP_ACK_MS);
  _socketStopWait = { chatId, socket, timer };
}

function _reportStopContextLost(chatId) {
  if (chatId === currentChatId) setStatus(STOP_COPY.unconfirmed, "error");
}

async function _stopTargets(chatId) {
  const known = stopTargetIds({
    tracked: _turnWatcher.trackedIds(chatId),
    streamingTurnId: currentAssistantArticle && currentAssistantArticle.dataset ? currentAssistantArticle.dataset.turnId : null,
    turnInFlight: _turnInFlight,
  });
  const query = known.length ? `?turn_ids=${encodeURIComponent(known.join(","))}` : "";
  const status = await api(`/api/chat/sessions/${chatId}/status${query}`);
  const untracked = !(status.turns || []).length && status.state === "running";
  return { ids: stopTargetsFromStatus(known, status.turns, _turnInFlight), untracked, state: status.state };
}

async function _pollStopConfirmation(chatId, ids, generation, startedAt, attempt = 0) {
  const delay = stopPollDelay(startedAt, Date.now(), attempt);
  if (delay === null) return;
  await new Promise((resolve) => setTimeout(resolve, delay));
  if (generation !== _stopGeneration || chatId !== currentChatId) return;
  let status;
  try {
    status = await api(`/api/chat/sessions/${chatId}/status?turn_ids=${encodeURIComponent(ids.join(","))}`);
  } catch (err) {
    if (err && [401, 403, 404].includes(err.status)) return;
    return _pollStopConfirmation(chatId, ids, generation, startedAt, attempt + 1);
  }
  if (generation !== _stopGeneration || chatId !== currentChatId) return;
  const turns = Array.isArray(status.turns) ? status.turns : [];
  _noteStopTurns(chatId, turns.filter((t) => ids.includes(t.turn_id)));
  for (const turn of turns) {
    if (ids.includes(turn.turn_id) && turn.stop === "confirmed") _turnWatcher.untrack(chatId, turn.turn_id);
  }
  if (!_stopLine(chatId).hasRequested(ids)) return;
  return _pollStopConfirmation(chatId, ids, generation, startedAt, attempt + 1);
}

async function requestStop() {
  const chatId = currentChatId;
  const clickedSocket = ws;
  if (!chatId) return;
  const holds = () => stopContextHolds(chatId, clickedSocket, currentChatId, ws);
  const durable = await _resolveDurable(chatId);
  const transport = chooseStopTransport(durable);
  if (transport === "unknown") {
    if (chatId === currentChatId) setStatus(STOP_COPY.unknown, "error");
    return;
  }
  if (transport === "socket") {
    if (shouldSendSocketCancel({ transport, holds: holds() })) _sendSocketCancel(chatId, clickedSocket);
    else _reportStopContextLost(chatId);
    return;
  }
  const generation = ++_stopGeneration;
  try {
    const { ids, untracked, state } = await _stopTargets(chatId);
    if (!ids.length) {
      if (shouldSendSocketCancel({ transport, holds: holds(), ids, untracked })) _sendSocketCancel(chatId, clickedSocket);
      else if (chatId === currentChatId) setStatus(noStopTargetCopy(state), "warn");
      return;
    }
    const result = await api(`/api/chat/sessions/${chatId}/turns/cancel`, {
      method: "POST",
      body: JSON.stringify({ turn_ids: ids }),
    });
    if (generation !== _stopGeneration || chatId !== currentChatId) return;
    const answered = (result.turns || []).filter((t) => t.state !== "not_found");
    _stopLine(chatId).follow(answered.map((t) => t.turn_id));
    _noteStopTurns(chatId, answered.map(stopEntryFromDecision).filter(Boolean));
    if (answered.some((t) => t.state === "requested")) {
      _pollStopConfirmation(chatId, answered.map((t) => t.turn_id), generation, Date.now());
    }
  } catch (err) {
    if (generation !== _stopGeneration) return;
    if (err && [401, 403, 404].includes(err.status)) {
      handleExpiredSession(err);
      return;
    }
    setStatus("Could not send Stop \u2014 try again", "error");
  }
}

// ---------- Sidebar mini-mode --------------------------------------------
// Collapse the sidebar to a 56px rail showing only icons + per-row
// initials. State persists via localStorage["agnes-chat-sidebar-
// collapsed"]; the head pre-paint script primes <html data-chat-
// sidebar="mini"> to avoid a flash on reload. On boot we promote that
// transitional signal to a .is-mini class on the shell, and swap each
// sidebar item's label text for the conversation's first character so
// the rail reads as a column of initials.

const _SIDEBAR_KEY = "agnes-chat-sidebar-collapsed";

function _firstInitial(s) {
  const t = (s && (s.title || "")).trim();
  if (t) return t[0].toUpperCase();
  // Fall back to a glyph rather than empty — Untitled chats still
  // need a tap target in the rail.
  return "•";
}

/** Apply mini-mode to the DOM. Idempotent. ``collapsed=true`` swaps
 *  every sidebar item's label for an initial; ``false`` restores the
 *  full title text from ``_sessionsCache`` (or the data-id lookup). */
function applySidebarCollapse(collapsed) {
  const shell = document.querySelector(".cloud-chat-shell");
  if (shell) shell.classList.toggle("is-mini", collapsed);
  document.documentElement.removeAttribute("data-chat-sidebar");

  const toggle = $("chat-sidebar-toggle");
  if (toggle) {
    toggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
    toggle.setAttribute(
      "aria-label",
      collapsed ? "Expand sidebar" : "Collapse sidebar",
    );
    toggle.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
  }

  // Swap labels for initials (or back). Done in JS rather than CSS
  // because no pure-CSS rule can extract the first character of an
  // arbitrary string. Cached titles are preserved in data-full-title
  // so we can restore them losslessly without re-reading the API.
  for (const li of _sidebarRows()) {
    const label = li.querySelector(".cloud-chat-list-label");
    if (!label) continue;
    if (collapsed) {
      if (!label.dataset.fullTitle) label.dataset.fullTitle = label.textContent;
      const cached = _sessionsCache.find(s => s.id === li.dataset.id);
      label.textContent = _firstInitial(cached || { title: label.dataset.fullTitle });
    } else {
      if (label.dataset.fullTitle) {
        label.textContent = label.dataset.fullTitle;
        delete label.dataset.fullTitle;
      }
    }
  }
}

function isSidebarCollapsed() {
  // Rail has no mini-collapse: the conversations column is a slide-open
  // panel (`history-open`), and the rail layout hides the un-collapse
  // toggle (chat.css). A stored "collapsed" flag would therefore trap the
  // user on an initials-only rail with no UI way back to the titled list.
  // Always report expanded under rail; the mini feature stays for topnav.
  if (document.documentElement.getAttribute("data-ui-layout") === "rail") return false;
  try { return localStorage.getItem(_SIDEBAR_KEY) === "1"; }
  catch (_) { return false; }
}

function setSidebarCollapsed(collapsed) {
  try {
    if (collapsed) localStorage.setItem(_SIDEBAR_KEY, "1");
    else localStorage.removeItem(_SIDEBAR_KEY);
  } catch (_) { /* storage disabled — state survives until reload */ }
  applySidebarCollapse(collapsed);
}

(function wireSidebarToggle() {
  const btn = $("chat-sidebar-toggle");
  if (!btn) return;
  // Apply whatever the pre-paint script primed. The sidebar items
  // aren't in the DOM yet (loadSidebar runs after) — we re-apply
  // there so initials show on first render.
  applySidebarCollapse(isSidebarCollapsed());
  btn.addEventListener("click", () => {
    setSidebarCollapsed(!isSidebarCollapsed());
  });
})();

document.addEventListener("agnes:open-chat", (e) => {
  const id = e.detail && e.detail.id;
  if (!id) return;
  e.preventDefault();
  openSession(id);
});

// ---------------------------------------------------------------------------
// §5.3 Co-presence surface — pill and avatar cluster
// ---------------------------------------------------------------------------

/** Full re-render of the co-presence host element.
 *
 *  Self-healing: called on every ``session_participants`` WebSocket frame so
 *  the roster is always current. Co fields are optional — if the server never
 *  sends this frame the host stays empty and the single-user UI is unchanged.
 */
function renderParticipants(participants) {
  const host = $("co-presence");
  if (!host) return;
  host.innerHTML = "";
  if (!participants.length) return;
  renderCoPresence(host, participants);
}

/** Render the co-drive pill and avatar cluster into host. */
function renderCoPresence(host, participants) {
  // Co-drive pill — styled via inline var(--ds-*) tokens so no raw hex is
  // introduced. chat.css is the canonical place for layout rules.
  const pill = document.createElement("span");
  pill.className = "co-drive-pill";
  pill.textContent = "Co-drive";
  pill.style.cssText = (
    "display:inline-flex;align-items:center;gap:4px;" +
    "padding:2px 8px;border-radius:var(--ds-radius-sm,4px);" +
    "background:var(--ds-surface-accent,var(--ds-surface-dim));" +
    "color:var(--ds-text-primary);font-size:var(--ds-text-xs,0.75rem);"
  );
  host.appendChild(pill);

  // Participant avatar cluster — one initial per participant.
  const cluster = document.createElement("div");
  cluster.className = "participant-avatars";
  cluster.style.cssText = "display:inline-flex;gap:4px;margin-left:6px;";
  for (const p of participants) {
    const a = document.createElement("span");
    a.className = "participant-avatar";
    a.title = p.email || "";
    a.textContent = (p.email || "?").charAt(0).toUpperCase();
    a.style.cssText = (
      "display:inline-flex;align-items:center;justify-content:center;" +
      "width:24px;height:24px;border-radius:50%;" +
      "background:var(--ds-surface-accent,var(--ds-border));" +
      "color:var(--ds-text-primary);font-size:var(--ds-text-xs,0.75rem);" +
      "border:1px solid var(--ds-border);"
    );
    cluster.appendChild(a);
  }
  host.appendChild(cluster);

  // No Invite/Fork control here. The strip only draws inside a co-session,
  // but invite (POST /api/chat/{id}/invite) forks an owner's PERSONAL session
  // into a new co-session, so an Invite drawn here would be on the wrong
  // session; and a button with no click handler is a control that does
  // nothing. Wire both where they belong when the co-drive web surface is
  // finished — see tests/test_copresence_web_surface.py.
}

// ---------------------------------------------------------------------------
// §5b Composer attachments — paste or drop a file straight into the chat
// ---------------------------------------------------------------------------
// The "+" menu (§6 below) is the deliberate, form-filling path: open a dialog,
// pick a file, press Upload. That is the wrong shape for the commonest thing
// people actually attach — a screenshot they took two seconds ago, which lives
// in the clipboard and nowhere else. Without a paste path the only route is
// "save it to disk first, then find it in a file picker": eight clicks for a
// gesture every other chat product answers with Cmd-V.
//
// So: Cmd-V anywhere on the page (outside a text field of its own, and outside
// the upload dialogs, which have their own inputs) takes every FILE on the
// clipboard, uploads it to the same POST /api/chat/uploads the dialogs use,
// and parks a chip above the composer. On send, each ready chip appends one
// line naming the file's path so the agent can open it — see composeText().
//
// Dragging a file onto the conversation ends in the same place (see "drag and
// drop" below): same upload, same chip, same line. It is not merely the same
// gesture with a mouse — a file drop has a destructive DEFAULT, so the page
// has to claim it or the browser navigates away from the conversation.
//
// Where the bytes go, and why the agent can read them: the endpoint writes
// into the user's workspace ``uploads/`` directory, which WorkdirManager
// symlinks into every session dir (app/chat/workdir.py). ``uploads/<name>``
// therefore resolves from the sandbox's working directory, for a file pasted
// mid-conversation as much as one uploaded before it started.
const ChatAttachments = (() => {
  // Mirrors MAX_CHAT_UPLOAD_BYTES in app/api/chat_uploads.py. Checked here so
  // a 40 MB paste fails instantly against a local number instead of after the
  // whole body has been pushed up the wire for the server to reject.
  const MAX_BYTES = 20 * 1024 * 1024;
  // A composer holds a handful of screenshots, not a photo album. The cap is
  // about the strip staying readable above the pill.
  const MAX_ITEMS = 8;

  // Extension → the kind the endpoint takes. Data files (CSV/parquet/Excel)
  // are routed to kind="data" so a pasted spreadsheet lands as one, not as a
  // "document" the server refuses on content type.
  const _DATA_EXTS = ["csv", "parquet", "xlsx", "xls"];
  // Fallback extension per mime, for the clipboard entries that carry no
  // usable name at all (a screenshot pastes as a bare "image.png" in Chrome
  // and as nothing whatsoever in some Linux builds).
  const _MIME_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
    "application/pdf": "pdf",
    "text/plain": "txt",
    "text/markdown": "md",
    "text/csv": "csv",
  };

  /** Items currently pinned above the composer, oldest first. */
  let _items = [];
  /** True while this conversation is co-driven — see setCoDrive(). */
  let _coDrive = false;
  /** The chat this upload belongs to (TEAG-212) — see setChatId(). Uploads
   *  land in one flat per-user workspace directory, but delivery is scoped
   *  per chat server-side; without this every paste/drop would be sent with
   *  no owning chat at all. */
  let _chatId = null;
  /** How `_upload` gets a chat_id when none exists yet (fresh landing page,
   *  TEAG-212) — an injected hook rather than a direct call to the page's
   *  `newChat`, so this module stays the same self-contained thing the node
   *  harness runs standalone (see setChatIdResolver()). Defaults to the old
   *  behavior (just `_chatId`, however it currently stands) until the page
   *  wires the real one in. */
  let _resolveChatId = async () => _chatId;
  /** Monotonic id + name disambiguator; never reset, so two screenshots
   *  pasted inside the same second cannot collide on a filename. */
  let _seq = 0;

  // ── pure helpers (unit-tested through the node harness) ──────────────────

  /** Two-digit zero pad — `String.padStart` on a number needs the cast. */
  function _pad(n) {
    return String(n).padStart(2, "0");
  }

  /** ``YYYYMMDD-HHMMSS`` in local time, from an explicit Date so the name
   *  derivation is testable without freezing the clock. */
  function stampFor(date) {
    return (
      String(date.getFullYear()) +
      _pad(date.getMonth() + 1) +
      _pad(date.getDate()) +
      "-" +
      _pad(date.getHours()) +
      _pad(date.getMinutes()) +
      _pad(date.getSeconds())
    );
  }

  /** The upload's filename, sanitized to what the server accepts.
   *
   *  ``_SAFE_FILENAME_RE`` in app/api/chat_uploads.py is a REJECTION rule, not
   *  a sanitizer: the server 400s a name it does not like rather than fixing
   *  it. A macOS screenshot is called "Snímek obrazovky 2026-09-01 v 10.15.30.png"
   *  in Czech and "Bildschirmfoto …" in German — every one of those dies on the
   *  ASCII-only rule. So the name is rebuilt here: transliterable characters
   *  are dropped to underscores, the stem is bounded, and the stamp + sequence
   *  make it unique (two pastes of the browser's generic "image.png" would
   *  otherwise silently overwrite each other in the workspace).
   */
  function safeUploadName(rawName, mime, date, seq) {
    const name = String(rawName || "");
    const dot = name.lastIndexOf(".");
    let ext = dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
    if (!/^[a-z0-9]{1,8}$/.test(ext)) ext = _MIME_EXT[String(mime || "").toLowerCase()] || "bin";
    let stem = (dot > 0 ? name.slice(0, dot) : name)
      .replace(/[^A-Za-z0-9._-]+/g, "_")
      .replace(/_+/g, "_")
      .replace(/^[^A-Za-z0-9]+/, "")
      .slice(0, 60);
    // "image" is what a clipboard screenshot is called in every browser that
    // names it at all — a filename that says nothing. Call it what it is.
    if (!stem || stem.toLowerCase() === "image") stem = "pasted";
    return `${stem}-${stampFor(date)}-${seq}.${ext}`;
  }

  /** The ``kind`` form field for this file — the same three-way split the
   *  media dialog makes, plus the data extensions. */
  function kindFor(name, mime) {
    const ct = String(mime || "").toLowerCase();
    const dot = String(name || "").lastIndexOf(".");
    const ext = dot > 0 ? String(name).slice(dot + 1).toLowerCase() : "";
    if (_DATA_EXTS.includes(ext)) return "data";
    if (ct.startsWith("image/")) return "image";
    if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(ext)) return "image";
    return "document";
  }

  /** The text actually sent for a turn that carries attachments.
   *
   *  One line per file, naming the path the agent can open. It is appended to
   *  the user's own text (never replacing it) and it is what the user's bubble
   *  renders too — a reader has to be able to see WHY the agent opened a file,
   *  and a hidden instruction bolted onto their message is exactly the thing
   *  that makes an answer look like it came from nowhere.
   */
  /** The one line that names an attached file to the agent. */
  function _lineFor(f) {
    return f.kind === "image"
      ? `[Attached image: ${f.path} — open it with the Read tool before answering.]`
      : `[Attached file: ${f.path} — read it from your working directory before answering.]`;
  }

  const _UPLOAD_LINE =
    /^\[Attached (image|file): (uploads\/[^\]\n]+?) — (?:open it with the Read tool|read it from your working directory) before answering\.\]$/;

  function splitUploadLines(text) {
    const files = [];
    const kept = [];
    let afterLine = false;
    for (const line of String(text || "").split("\n")) {
      const hit = _UPLOAD_LINE.exec(line.trim());
      if (hit) {
        files.push({ kind: hit[1], path: hit[2], name: hit[2].slice(hit[2].lastIndexOf("/") + 1) });
        while (kept.length && !kept[kept.length - 1].trim()) kept.pop();
        afterLine = true;
      } else if (afterLine && !line.trim()) {
        continue;
      } else {
        afterLine = false;
        kept.push(line);
      }
    }
    return { files, rest: kept.join("\n").trim() };
  }

  function _announceUpload() {
    document.dispatchEvent(new CustomEvent("agnes:upload-complete"));
  }

  function composeText(text, files) {
    const given = String(text || "");
    // A Resend of a not-sent row whose text is already the composed one
    // hands its files in again: a line the text carries is not added twice.
    const lines = files.map(_lineFor).filter((line) => !given.includes(line));
    return [given.trim(), lines.join("\n")].filter(Boolean).join("\n\n");
  }

  /** The inverse of `composeText`: the text without the lines naming
   *  `files`, blank runs collapsed — what Restore puts back into the
   *  composer when a refused message's files go back to the strip as chips
   *  (#3028). Pure. */
  function stripLines(text, files) {
    const drop = new Set((files || []).filter((f) => f && f.path).map(_lineFor));
    const kept = String(text || "")
      .split("\n")
      .filter((line) => !drop.has(line.trim()));
    return kept.join("\n").replace(/\n{3,}/g, "\n\n").trim();
  }

  /** Every FILE on a clipboard/drag payload.
   *
   *  ``items`` first because Safari populates it for a pasted screenshot while
   *  leaving ``files`` empty; ``files`` as the fallback for the browsers that
   *  do the opposite. */
  function filesFromTransfer(dt) {
    if (!dt) return [];
    const out = [];
    const items = dt.items ? Array.from(dt.items) : [];
    for (const it of items) {
      if (it.kind !== "file") continue;
      const f = it.getAsFile && it.getAsFile();
      if (f) out.push(f);
    }
    if (!out.length && dt.files && dt.files.length) out.push(...Array.from(dt.files));
    return out;
  }

  // ── strip rendering ──────────────────────────────────────────────────────

  function _strip() {
    return $("chat-attachments");
  }

  function _renderChip(item) {
    const chip = document.createElement("div");
    chip.className = "cloud-chat-attachment";
    chip.dataset.state = item.status;

    if (item.previewUrl) {
      const img = document.createElement("img");
      img.className = "cloud-chat-attachment-thumb";
      img.src = item.previewUrl;
      img.alt = "";
      chip.appendChild(img);
    } else {
      const badge = document.createElement("span");
      badge.className = "cloud-chat-attachment-thumb is-generic";
      badge.setAttribute("aria-hidden", "true");
      const dot = item.uploadName.lastIndexOf(".");
      badge.textContent = dot > 0 ? item.uploadName.slice(dot + 1, dot + 5) : "file";
      chip.appendChild(badge);
    }

    const label = document.createElement("span");
    label.className = "cloud-chat-attachment-name";
    // textContent: the name is user-supplied and reaches the DOM as text only.
    label.textContent = item.uploadName;
    label.setAttribute("data-tip", item.error || item.uploadName);
    chip.appendChild(label);

    const conversion = typeof ChatConversionBadge !== "undefined" ? ChatConversionBadge.render(item.conversion) : null;
    if (conversion) chip.appendChild(conversion);

    if (item.status === "uploading") {
      const spin = document.createElement("span");
      spin.className = "cloud-chat-upload-spinner";
      spin.setAttribute("aria-hidden", "true");
      chip.appendChild(spin);
    }

    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "cloud-chat-attachment-remove";
    rm.setAttribute("aria-label", `Remove ${item.uploadName}`);
    rm.textContent = "✕";
    rm.addEventListener("click", () => remove(item.id));
    chip.appendChild(rm);

    return chip;
  }

  /** A short, warn-styled note under a chip whose file is too big to reach
   *  an already-running engine-backed sandbox (TEAG-95, server wording in
   *  app/api/chat_uploads.py). Its own full-width row — `.cloud-chat-
   *  attachment` chips wrap in a flex row, and this must read as attached to
   *  ONE chip, not squeezed inside its 220px width — so it renders next to
   *  the chip, before the message is sent, rather than only reaching the
   *  agent afterward. */
  function _renderDeliveryWarning(item) {
    const note = document.createElement("div");
    note.className = "cloud-chat-attachment-delivery-warning";
    note.textContent = item.deliveryWarning;
    return note;
  }

  function _render() {
    const strip = _strip();
    if (!strip) return;
    const nodes = [];
    for (const item of _items) {
      nodes.push(_renderChip(item));
      if (item.deliveryWarning) {
        nodes.push(_renderDeliveryWarning(item));
        item.warningShown = true;
      }
    }
    strip.replaceChildren(...nodes);
    strip.hidden = _items.length === 0;
    _scheduleConversionPoll();
  }

  let _conversionTimer = null;

  const FAST_CONVERSION_POLLS = 30;

  function _watchesConversion(item) {
    return typeof ChatConversionBadge !== "undefined" && ChatConversionBadge.needsPolling(item);
  }

  function _conversionPollDelay() {
    const watched = _items.filter(_watchesConversion);
    return watched.some((item) => (item.conversionPolls || 0) < FAST_CONVERSION_POLLS) ? 10000 : 60000;
  }

  let _conversionTimerDelay = 0;

  function _scheduleConversionPoll() {
    if (!_items.some(_watchesConversion)) return;
    const delay = _conversionPollDelay();
    if (_conversionTimer !== null) {
      if (delay >= _conversionTimerDelay) return;
      clearTimeout(_conversionTimer);
    }
    _conversionTimerDelay = delay;
    _conversionTimer = setTimeout(_refreshConversions, delay);
  }

  async function _refreshConversions() {
    _conversionTimer = null;
    const watched = _items.filter(_watchesConversion);
    if (!watched.length) return;
    for (const item of watched) item.conversionPolls = (item.conversionPolls || 0) + 1;
    let listed = null;
    try {
      listed = await api("/api/chat/uploads");
    } catch (_err) {
      listed = null;
    }
    if (Array.isArray(listed)) {
      const byId = new Map(listed.map((u) => [u.id, u.conversion || null]));
      let changed = false;
      for (const item of watched) {
        if (!byId.has(item.uploadId)) continue;
        const next = byId.get(item.uploadId);
        if (next && next !== item.conversion) {
          item.conversion = next;
          changed = true;
        }
      }
      if (changed) {
        _render();
        return;
      }
    }
    _scheduleConversionPoll();
  }

  // ── upload ───────────────────────────────────────────────────────────────

  async function _upload(item) {
    try {
      // A paste/drop can land before any session exists (fresh landing
      // page) — create one now rather than post with an empty chat_id the
      // real session, created only on send, could never match. Resolved
      // through the injected hook rather than a direct global reference —
      // see `setChatIdResolver` — so this module stays self-contained the
      // way `setChatId`/`setCoDrive` already keep it.
      const chatId = await _resolveChatId();
      const fd = new FormData();
      // The third argument is what the server sees as the filename — this is
      // where the sanitized name (not the OS's) is bound to the upload.
      fd.append("file", item.file, item.uploadName);
      fd.append("kind", item.kind);
      // `chat_id` is required server-side (TEAG-212 scopes every upload to
      // one chat) — `_resolveChatId` above already creates one when none
      // exists yet, so this is never actually empty in practice.
      fd.append("chat_id", chatId || "");
      const res = await fetch("/api/chat/uploads", {
        method: "POST",
        body: fd,
        credentials: "same-origin",
      });
      if (res.ok) {
        const data = await res.json();
        item.status = "ready";
        item.uploadChatId = chatId;
        item.path = data.workspace_path || `uploads/${item.uploadName}`;
        item.uploadId = data.upload_id || null;
        // Set only when the server decided this file cannot reach an
        // already-running engine-backed sandbox mid-conversation (TEAG-95) —
        // surfaced next to the chip so the user learns it before sending,
        // not only from the agent's own note after the fact.
        item.deliveryWarning = data.delivery_warning || null;
        _announceUpload();
      } else {
        let msg = "Upload failed.";
        if (res.status === 413) msg = "Too large — max 20 MB per attachment.";
        // 415 used to be a fixed "that file type can't be attached" with no
        // reason and no accepted list — indistinguishable from every other
        // refusal. The server's own detail already names the rejected
        // content type and lists what IS accepted (#2492); requestErrorCopy
        // surfaces it verbatim when it reads as prose.
        else msg = await requestErrorCopy(res, msg);
        item.status = "error";
        item.error = msg;
        showToast(`${item.uploadName}: ${msg}`, requestErrorTone(res.status, msg), { durationMs: 6000 });
      }
    } catch (err) {
      item.status = "error";
      item.error = String(err);
      showToast(`${item.uploadName}: upload failed.`, "error", { durationMs: 6000 });
    } finally {
      _render();
    }
  }

  /** Attach one File: park a chip immediately, upload in the background.
   *  Returns false when the file was rejected before any request was made. */
  function add(file, now = new Date()) {
    if (!file) return false;
    if (_items.length >= MAX_ITEMS) {
      showToast(`Up to ${MAX_ITEMS} attachments per message.`, "warn");
      return false;
    }
    if (file.size > MAX_BYTES) {
      showToast(`${file.name || "That file"} is over the 20 MB attachment limit.`, "warn", {
        durationMs: 6000,
      });
      return false;
    }
    _seq += 1;
    const uploadName = safeUploadName(file.name, file.type, now, _seq);
    const item = {
      id: `att-${_seq}`,
      file,
      uploadName,
      kind: kindFor(file.name || uploadName, file.type),
      status: "uploading",
      path: null,
      error: null,
      deliveryWarning: null,
      previewUrl:
        String(file.type || "").startsWith("image/") && typeof URL !== "undefined" && URL.createObjectURL
          ? URL.createObjectURL(file)
          : null,
    };
    item.promise = _upload(item);
    _items.push(item);
    _render();
    return true;
  }

  /** Register a chip for a file the CALLER already uploaded — the "+" menu's
   *  Data/Image/Document dialogs build their own FormData (extra fields the
   *  paste path never sends: table registration, a picker-derived kind) and
   *  POST it themselves, so this is the strip-side half of ``add()`` without
   *  the fetch. Before this the dialogs showed only a toast on success: no
   *  chip, nothing in the outgoing message's attachments — the upload had
   *  genuinely happened (the agent could find it by listing ``uploads/``
   *  itself) but nothing in the conversation ever said so (TEAG-211).
   *
   *  ``deliveryWarning`` is passed through so the same note renders under the
   *  chip as for a paste, but ``warningShown`` starts true: the dialog's own
   *  success handler already toasted it once, and ``settle()``'s "late
   *  warning" catch-up must not repeat that.
   *
   *  Returns false (with the same toast ``add()`` shows) when the strip is
   *  already full — the file is on the server either way, only the chip is
   *  refused. */
  function addUploaded({ uploadName, path, kind, deliveryWarning = null, uploadChatId = null, uploadId = null }) {
    if (_items.length >= MAX_ITEMS) {
      showToast(`Up to ${MAX_ITEMS} attachments per message.`, "warn");
      return false;
    }
    _seq += 1;
    _items.push({
      id: `att-${_seq}`,
      file: null,
      uploadName,
      uploadChatId,
      uploadId,
      kind,
      status: "ready",
      path,
      error: null,
      deliveryWarning,
      warningShown: true,
      previewUrl: null,
      promise: null,
    });
    _render();
    _announceUpload();
    return true;
  }

  function remove(id) {
    const item = _items.find((i) => i.id === id);
    if (item && item.previewUrl) URL.revokeObjectURL(item.previewUrl);
    _items = _items.filter((i) => i.id !== id);
    _render();
  }

  function readyUploads() {
    return _items.filter((i) => i.status === "ready" && i.uploadId && i.uploadChatId);
  }

  function count() {
    return _items.length;
  }

  /** Whether `n` more chips fit under the cap — asked before a Restore
   *  re-adds a refused message's files, so it is all or nothing. */
  function canAdd(n) {
    return _items.length + n <= MAX_ITEMS;
  }

  /** Hand the pending items to a send and clear the strip in the same tick —
   *  the composer empties synchronously on submit, and a chip left hanging
   *  above an empty box reads as "this didn't go". */
  function take() {
    const taken = _items;
    _items = [];
    _render();
    return taken;
  }

  /** Put a taken batch back — the send never happened (chat backend down),
   *  and the attachments belong to the user's next attempt, exactly as their
   *  typed text does. */
  function restore(items) {
    if (!items || !items.length) return;
    _items = items.concat(_items);
    _render();
  }

  /** Wait for a taken batch's uploads to finish, then split it into the files
   *  that made it and the ones that did not. */
  async function settle(items) {
    await Promise.all((items || []).map((i) => i.promise).filter(Boolean));
    const ready = [];
    const failed = [];
    for (const i of items || []) {
      (i.status === "ready" ? ready : failed).push(i);
      if (i.previewUrl) URL.revokeObjectURL(i.previewUrl);
    }
    // A submit that beat the upload took the chip before the server's
    // delivery_warning could land under it (Devin Review on #2697). Say it
    // now, once per sentence, before the turn goes out with the reference —
    // the agent is told separately, the reader would otherwise never be.
    const late = [...new Set(ready.filter((i) => i.deliveryWarning && !i.warningShown).map((i) => i.deliveryWarning))];
    for (const warning of late) showToast(warning, "warn", { durationMs: 9000 });
    return { ready, failed };
  }

  // ── wiring ───────────────────────────────────────────────────────────────

  /** Should this paste be treated as an attachment?
   *
   *  No when it landed in some OTHER input (a dialog's file name, the search
   *  box) — pasting there means pasting there — and no while an upload dialog
   *  is open, which is a deliberate flow with its own drop zone. The chat
   *  composer itself IS an attachment target: a screenshot has no text form,
   *  so a paste into it can only mean "take this image". */
  function _pasteTargetsComposer(target) {
    if (document.querySelector(".cloud-chat-upload-overlay:not([hidden])")) return false;
    // A paste can land on a text node; the element around it is what decides.
    const el = target && target.nodeType === 3 ? target.parentElement : target;
    // No element at all (document, body, the page background) means the paste
    // was aimed at the page, and on /chat the page is the conversation.
    if (!el || !el.tagName) return true;
    if (el.id === "chat-input") return true;
    if (el.closest && el.closest(".cloud-chat-upload-overlay")) return false;
    if (el.isContentEditable) return false;
    const tag = el.tagName.toLowerCase();
    return !(tag === "input" || tag === "textarea" || tag === "select");
  }

  function _onPaste(e) {
    if (!_pasteTargetsComposer(e.target)) return;
    const dt = e.clipboardData;
    const files = filesFromTransfer(dt);
    if (!files.length) return;
    // Refused rather than half-done: the upload itself would succeed (it goes
    // to the paster's own workspace), and then the message would point the
    // agent at a path its ephemeral sandbox cannot open. Say so instead.
    if (_refusedForCoDrive()) return;
    // A clipboard can carry both (copying an image with its caption out of a
    // document). Only swallow the event when there is no text to lose —
    // otherwise the files attach AND the text still lands in the composer.
    const alsoText = !!(dt && dt.getData && dt.getData("text/plain"));
    if (!alsoText) e.preventDefault();
    const now = new Date();
    let added = 0;
    for (const f of files) if (add(f, now)) added += 1;
    if (added && document.activeElement !== $("chat-input")) $("chat-input")?.focus();
  }

  /** True when this conversation cannot take attachments at all, having said
   *  so. A co-session runs in an ephemeral sandbox that links no personal
   *  workspace, so ``uploads/<name>`` names nothing the agent can open. */
  function _refusedForCoDrive() {
    if (!_coDrive) return false;
    showToast(
      "Attachments aren't available in a co-drive session — the shared sandbox can't reach your workspace.",
      "error",
      { durationMs: 6000 },
    );
    return true;
  }

  document.addEventListener("paste", _onPaste);

  // ── drag and drop ────────────────────────────────────────────────────────
  // The same destination as paste, for the gesture people reach for when the
  // file is already on disk rather than on the clipboard. It needs its own
  // wiring for one reason: a file drop has a DEFAULT, and every default is
  // destructive here. Dropped on the page, the browser navigates to
  // ``file:///…`` and the conversation is gone; dropped on the textarea, some
  // browsers insert the local path as text. So the page-level handler cancels
  // every drop that really carries files — including the ones it then declines
  // to take, because declining must not mean leaving the conversation.

  /** Does this drag carry FILES?
   *
   *  A dragged text selection or link is not an attachment and must keep its
   *  default behaviour — dropping text into the composer is a real, useful
   *  gesture. ``types`` is the only thing readable during ``dragover`` (the
   *  items' data stays protected until the drop itself), which is why the test
   *  is written against it.
   *
   *  An image dragged out of another PAGE is the ambiguous case: that transfer
   *  announces ``Files`` alongside ``text/uri-list`` and ``text/html``, and
   *  whether real bytes follow at drop time is the browser's call — the file
   *  is a promise it may decline to keep. Claiming it here is deliberate: an
   *  attached image is what the gesture means, and the agent can open a file
   *  where it cannot open a URL. But the claim is PROVISIONAL — ``_onDrop``
   *  cancels nothing until it holds an actual file, so a transfer that
   *  delivers none falls back to the browser and its URL still lands in the
   *  composer. */
  function _dragHasFiles(dt) {
    if (!dt) return false;
    const types = dt.types ? Array.from(dt.types) : [];
    if (types.length) return types.indexOf("Files") !== -1;
    return !!(dt.items && Array.from(dt.items).some((i) => i.kind === "file"));
  }

  /** Should this drop become a composer attachment?
   *
   *  The same answer as ``_pasteTargetsComposer`` minus the text-field clause:
   *  a file dropped on the composer textarea is still a file, and there is no
   *  other field on /chat a file means anything to. What is excluded is the
   *  upload dialogs, which are a deliberate flow with their own drop zone. */
  function _dropTargetsComposer(target) {
    if (document.querySelector(".cloud-chat-upload-overlay:not([hidden])")) return false;
    const el = target && target.nodeType === 3 ? target.parentElement : target;
    if (el && el.closest && el.closest(".cloud-chat-upload-overlay")) return false;
    return true;
  }

  /** Is the BROWSER's own drop default the harmless one on this target?
   *
   *  For a transfer with no file that is the whole question, and the answer
   *  depends entirely on where the drop landed. Over a text field the default
   *  inserts the URL at the caret — useful, and better than anything this
   *  handler could do by hand. Over everything else (the transcript, the page
   *  background) the default NAVIGATES the tab to that URL, replacing the
   *  conversation: the exact destruction this wiring exists to prevent. */
  function _dropDefaultIsSafe(target) {
    const el = target && target.nodeType === 3 ? target.parentElement : target;
    if (!el || !el.tagName) return false;
    if (el.isContentEditable) return true;
    const tag = el.tagName.toLowerCase();
    return tag === "input" || tag === "textarea";
  }

  /** The URL a file-less transfer carries, if any.
   *
   *  ``text/uri-list`` is a LIST, and RFC 2483 lets its lines be "#" comments —
   *  taking the raw string would put a comment in the composer. ``text/plain``
   *  is the fallback the same drag usually carries. */
  function urlFromTransfer(dt) {
    if (!dt || !dt.getData) return "";
    const list = String(dt.getData("text/uri-list") || "");
    for (const line of list.split(/\r?\n/)) {
      const t = line.trim();
      if (t && t.charAt(0) !== "#") return t;
    }
    return String(dt.getData("text/plain") || "").trim();
  }

  /** Put text at the end of the composer, as the textarea's own drop default
   *  would have done had the drop landed on it.
   *
   *  The ``input`` event is dispatched, not skipped: assigning ``value`` fires
   *  nothing, and the composer's own input listener is what ends prompt-history
   *  browsing, resizes the box and re-reads the slash menu. Without it a URL
   *  dropped while "/" was open leaves the menu on screen over text that is no
   *  longer a command, and the next ArrowUp overwrites the dropped URL with a
   *  history entry. */
  function _appendToComposer(text) {
    const ta = $("chat-input");
    if (!ta || !text) return;
    const before = String(ta.value || "");
    ta.value = before && !/\s$/.test(before) ? before + " " + text : before + text;
    ta.dispatchEvent(new Event("input", { bubbles: true }));
    ta.focus();
    if (ta.setSelectionRange) ta.setSelectionRange(ta.value.length, ta.value.length);
  }

  /** dragenter/dragleave fire once per element crossed, so a drag moving over
   *  the composer's own children would flicker the highlight off and on. Count
   *  the crossings and only drop the highlight when the count returns to 0. */
  let _dragDepth = 0;

  function _setDragging(on) {
    $("chat-form")?.classList.toggle("is-dragover", !!on);
  }

  function _onDrop(e) {
    const dt = e.dataTransfer;
    if (!_dragHasFiles(dt)) return;
    _dragDepth = 0;
    _setDragging(false);
    const files = filesFromTransfer(dt);
    // A transfer can ANNOUNCE "Files" during dragover and produce none at
    // drop — an image dragged out of another page, where the file is a
    // promise the browser may decline to keep. There is nothing to attach,
    // so what is left is the URL it carries, and who should place it:
    //   • over a text field, the browser (its default inserts at the caret);
    //   • anywhere else, this handler — because there the browser's default
    //     is to NAVIGATE to the URL and take the conversation with it.
    if (!files.length) {
      // The dialog's question comes FIRST. While an upload overlay is open it
      // owns every drop inside it, and its own fields are text inputs — so
      // asking "is the default safe here" first would hand the browser a drop
      // it answers by typing a URL into the dialog's table-name box.
      if (!_dropTargetsComposer(e.target)) {
        e.preventDefault();
        return;
      }
      if (_dropDefaultIsSafe(e.target)) return;
      e.preventDefault();
      _appendToComposer(urlFromTransfer(dt));
      return;
    }
    // From here the drop IS files, so its default is the destructive one.
    // Cancelled even when the composer will not take it — a drop meant for
    // the upload dialog's own zone must not navigate away from the page.
    e.preventDefault();
    if (!_dropTargetsComposer(e.target)) return;
    if (_refusedForCoDrive()) return;
    const now = new Date();
    let added = 0;
    for (const f of files) if (add(f, now)) added += 1;
    if (added && document.activeElement !== $("chat-input")) $("chat-input")?.focus();
  }

  document.addEventListener("dragenter", (e) => {
    if (!_dragHasFiles(e.dataTransfer)) return;
    _dragDepth += 1;
    if (_dropTargetsComposer(e.target)) _setDragging(true);
  });
  document.addEventListener("dragover", (e) => {
    if (!_dragHasFiles(e.dataTransfer)) return;
    // Without this the "drop" event never fires at all — the drag is refused
    // and the browser keeps its own default.
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
  });
  document.addEventListener("dragleave", (e) => {
    if (!_dragHasFiles(e.dataTransfer)) return;
    _dragDepth = Math.max(0, _dragDepth - 1);
    if (!_dragDepth) _setDragging(false);
  });
  document.addEventListener("drop", _onDrop);
  // A drag abandoned outside the window (Esc, or released over another app)
  // ends with dragend and no drop; the highlight has to go with it.
  document.addEventListener("dragend", () => {
    _dragDepth = 0;
    _setDragging(false);
  });

  /** Told by the ``session_participants`` frame whether this conversation is
   *  co-driven. Co-sessions run in an ephemeral sandbox that deliberately
   *  links no personal workspace, so there is no ``uploads/`` to name. */
  function setCoDrive(on) {
    _coDrive = !!on;
  }

  /** Told which chat this composer belongs to (TEAG-212), so a
   *  paste/drop upload records the chat that should be allowed to see it.
   *
   *  A REAL switch (a live chat, non-null, changing to a DIFFERENT non-null
   *  one — never the first-ever assignment when `_chatId` was null, which
   *  is `_ensureUploadChatId` creating THIS chat out of the very upload
   *  already sitting in `_items`) drops whatever is parked in the shared
   *  composer strip: each item was scoped, server-side, to the chat_id it
   *  uploaded under, but the strip itself carries no such tag, so a chip
   *  parked in chat A and still visible after switching to B sent B a path
   *  its sandbox — scoped only to A — can never open (#2869, round 2).
   */
  function setChatId(id) {
    const next = id || null;
    // Leaving a real chat — for another one, or for none at all (a delete,
    // a failed creation) — must drop the strip either way: the composer is
    // shared, and a later chat starting from `null` must not inherit chips
    // scoped to the conversation just left (#2869, round 4). Only the very
    // first assignment (`_chatId` still null, e.g. an upload that creates
    // its own session) is exempt, so that upload's own chips survive it.
    if (_chatId && next !== _chatId && _items.length) {
      const kept = next ? _items.filter((item) => item.uploadChatId === next) : [];
      const dropped = _items.length > kept.length;
      _items = kept;
      _render();
      if (dropped) showToast("Attachments from the previous conversation were left behind.", "warn");
    }
    _chatId = next;
  }

  /** The chat the strip currently believes it belongs to (TEAG-212) — lets a
   *  caller with an in-flight async request (the picker's attach) tell a
   *  stale completion from a current one before inserting a chip. */
  function getChatId() {
    return _chatId;
  }

  /** Told how to get (creating one if needed) a chat_id when none exists yet
   *  (TEAG-212) — the page wires this to its own session-creation flow once,
   *  at boot; see `_resolveChatId`'s own comment for why this is a hook
   *  rather than a direct reference. */
  function setChatIdResolver(fn) {
    if (typeof fn === "function") _resolveChatId = fn;
  }

  /** Refuse — with the SAME toast paste/drop show — and return true when this
   *  conversation cannot take an attachment at all. The "+" menu dialogs call
   *  this before uploading: without it a co-drive upload still succeeded
   *  server-side (the file lands in the personal workspace, which the
   *  co-session's ephemeral sandbox never mounts), and the outgoing message
   *  then told the agent to read ``uploads/<name>`` from a sandbox that could
   *  never reach it. */
  function refuseIfCoDrive() {
    return _refusedForCoDrive();
  }

  /** Refuse — with the SAME toast ``add()`` shows — and return true when the
   *  strip is already at ``MAX_ITEMS``. The "+" menu dialogs call this BEFORE
   *  uploading: ``addUploaded()`` already declines a chip past the cap, but
   *  by the time a dialog calls it the file has already been POSTed and
   *  saved server-side, and the dialog has already closed on the "success"
   *  toast — so the sender is told it worked while the next message quietly
   *  omits that file. Checking capacity first turns that into "can't add
   *  more" up front, before any request is made, matching what happens when
   *  the strip is already full for a paste or a drop. */
  function refuseIfFull() {
    if (_items.length < MAX_ITEMS) return false;
    showToast(`Up to ${MAX_ITEMS} attachments per message.`, "warn");
    return true;
  }

  /** The filename a §6 DIALOG upload should bind, sanitized the same way a
   *  pasted one is.
   *
   *  The paste path gets this for free inside add(); the "+" menu dialogs
   *  build their own FormData and would otherwise send the name the OS gave
   *  the file. ``_SAFE_FILENAME_RE`` in app/api/chat_uploads.py rejects that
   *  name for a single space, so picking a document called "AI Value
   *  Backlog_Report_v1.pdf" in Add Image/Document failed with a message about
   *  "disallowed characters" while pasting the very same file worked (#2184).
   *  Sharing ``_seq`` with the paste path is deliberate: it keeps two uploads
   *  of the browser's generic "image.png" from colliding no matter which of
   *  the two routes they arrive by.
   */
  function uploadName(file, now = new Date()) {
    _seq += 1;
    return safeUploadName(file && file.name, file && file.type, now, _seq);
  }

  return {
    add,
    addUploaded,
    count,
    readyUploads,
    canAdd,
    stripLines,
    take,
    restore,
    settle,
    setCoDrive,
    setChatId,
    getChatId,
    setChatIdResolver,
    refuseIfCoDrive,
    refuseIfFull,
    composeText,
    splitUploadLines,
    uploadName,
    // Exposed for tests (tests/test_chat_paste_attachments_ui.py runs these
    // under node against the shipped source).
    _pure: {
    safeUploadName, kindFor, composeText, splitUploadLines, stripLines, filesFromTransfer, stampFor,
    dragHasFiles: _dragHasFiles, urlFromTransfer,
  },
  };
})();

// A paste/drop upload before any session exists gets one now (TEAG-212) —
// see `_ensureUploadChatId` and `_resolveChatId`'s own comments.
ChatAttachments.setChatIdResolver(_ensureUploadChatId);

// Artifacts staged from "+ → Artifact" (#2983 PR D) show as chips in their
// own strip beside the attachments; the classic script owns the list, this
// module lends it the inline-icon factory.
if (window.ChatArtifactPicker) {
  window.ChatArtifactPicker.bindStrip(
    $("chat-artifact-chips"),
    (name) => iconEl(name),
    (item) => _showBesideChatButton(item, "cloud-chat-artifact-dock-btn is-chip"),
  );
}
// Gap C (TEAG-126) for the chips: a 401 mid-submit stashed them with the
// draft; re-staged here, after the strip exists.
if (_recoveredDraftArtifacts.length && window.ChatArtifactPicker) {
  window.ChatArtifactPicker.restore(_recoveredDraftArtifacts);
  _recoveredDraftArtifacts = [];
}

// Gap C (TEAG-126): a 401 mid-submit stashed the draft's already-uploaded
// attachments with the text; the files still sit in the workspace, only the
// chips died with the page. Rebuilt here, after the module above exists.
if (_recoveredDraftAttachments.length) {
  ChatAttachments.restore(
    _recoveredDraftAttachments.map((a) => ({
      uploadName: String(a.uploadName || a.path || "file"),
      path: String(a.path),
      kind: a.kind || "document",
      uploadId: a.uploadId || null,
      uploadChatId: a.uploadChatId || null,
      status: "ready",
      promise: null,
      previewUrl: null,
      error: null,
      warningShown: true,
    })),
  );
  _recoveredDraftAttachments = [];
}

// ---------------------------------------------------------------------------
// §6 "+" upload menu and file-upload dialogs
// ---------------------------------------------------------------------------
// Three upload paths:
//   data   → POST /api/chat/uploads  kind=data   (+ optional register_as_table)
//   store  → POST /api/store/entities             (mirrors store_upload.html)
//   media  → POST /api/chat/uploads  kind=image|document
//
// Menu is a popover anchored inside the composer form (position: relative).
// Dialogs are full-screen overlays (position: fixed, z-index: 50).

(function () {
  // ── helpers ──────────────────────────────────────────────────────────────

  function escHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );
  }

  function fmtSize(n) {
    if (n < 1024) return n + " B";
    if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
    return (n / 1048576).toFixed(1) + " MB";
  }

  // ── "+" button + menu ─────────────────────────────────────────────────────

  const plusBtn  = $("chat-plus-btn");
  const plusMenu = $("chat-plus-menu");

  function closePlusMenu() {
    if (!plusMenu || !plusBtn) return;
    plusMenu.hidden = true;
    plusBtn.classList.remove("is-open");
    plusBtn.setAttribute("aria-expanded", "false");
  }

  function openPlusMenu() {
    if (!plusMenu || !plusBtn) return;
    plusMenu.hidden = false;
    plusBtn.classList.add("is-open");
    plusBtn.setAttribute("aria-expanded", "true");
    // Focus first item for keyboard users.
    const first = plusMenu.querySelector("[role=menuitem]");
    if (first) first.focus();
  }

  if (plusBtn) {
    plusBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (plusMenu && !plusMenu.hidden) { closePlusMenu(); return; }
      openPlusMenu();
    });
  }

  // Close on Esc or outside click.
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && plusMenu && !plusMenu.hidden) {
      closePlusMenu();
      if (plusBtn) plusBtn.focus();
    }
  });
  document.addEventListener("click", (e) => {
    if (!plusMenu || plusMenu.hidden) return;
    if (plusMenu.contains(e.target) || e.target === plusBtn) return;
    closePlusMenu();
  });

  // Keyboard nav inside the menu (arrow keys).
  if (plusMenu) {
    plusMenu.addEventListener("keydown", (e) => {
      const items = Array.from(plusMenu.querySelectorAll("[role=menuitem]"));
      const idx   = items.indexOf(document.activeElement);
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (idx < items.length - 1) items[idx + 1].focus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (idx > 0) items[idx - 1].focus();
      } else if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        if (items[idx]) items[idx].click();
      } else if (e.key === "Escape") {
        closePlusMenu();
        if (plusBtn) plusBtn.focus();
      }
    });
  }

  // ── generic dialog helpers ────────────────────────────────────────────────

  // Per-overlay Esc-handler cleanup, so closing via Cancel / backdrop / a
  // successful upload also detaches the document listener — not just Escape
  // (otherwise handlers accumulate across repeated opens).
  const _overlayCleanups = {};

  // Open an upload overlay.  Returns a cleanup fn.
  function openOverlay(overlayId) {
    const overlay = $(overlayId);
    if (!overlay) return;
    closePlusMenu();
    overlay.hidden = false;
    // Focus the first focusable element in the panel.
    const first = overlay.querySelector(
      'button, [href], input, [tabindex]:not([tabindex="-1"])'
    );
    if (first) first.focus();

    // Esc closes. Replace any stale handler for this overlay first.
    if (_overlayCleanups[overlayId]) _overlayCleanups[overlayId]();
    function onKey(e) {
      if (e.key === "Escape") closeOverlay(overlayId);
    }
    document.addEventListener("keydown", onKey);
    _overlayCleanups[overlayId] = function cleanup() {
      document.removeEventListener("keydown", onKey);
      delete _overlayCleanups[overlayId];
    };
    return _overlayCleanups[overlayId];
  }

  function closeOverlay(overlayId) {
    const overlay = $(overlayId);
    if (overlay) overlay.hidden = true;
    // Detach the Esc handler however the overlay was closed.
    if (_overlayCleanups[overlayId]) _overlayCleanups[overlayId]();
  }

  // Wire all [data-close-upload] buttons inside a given overlay.
  function wireCloseButtons(overlayId) {
    const overlay = $(overlayId);
    if (!overlay) return;
    overlay.querySelectorAll("[data-close-upload]").forEach((btn) => {
      btn.addEventListener("click", () => closeOverlay(overlayId));
    });
    // Click on backdrop (the overlay itself, not the panel) also closes.
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) closeOverlay(overlayId);
    });
  }

  // Generic drop-zone wiring.
  function wireDropZone(dropEl, fileInput, onFile) {
    if (!dropEl || !fileInput) return;

    // Click anywhere on the zone → open picker.
    dropEl.addEventListener("click", (e) => {
      if (e.target.tagName !== "BUTTON") fileInput.click();
    });
    dropEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); }
    });

    fileInput.addEventListener("change", () => {
      if (fileInput.files && fileInput.files[0]) onFile(fileInput.files[0]);
    });

    dropEl.addEventListener("dragenter", (e) => { e.preventDefault(); dropEl.classList.add("is-dragover"); });
    dropEl.addEventListener("dragover",  (e) => { e.preventDefault(); e.stopPropagation(); dropEl.classList.add("is-dragover"); });
    dropEl.addEventListener("dragleave", (e) => {
      if (dropEl.contains(e.relatedTarget)) return;
      dropEl.classList.remove("is-dragover");
    });
    dropEl.addEventListener("drop", (e) => {
      e.preventDefault();
      dropEl.classList.remove("is-dragover");
      const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (f) onFile(f);
    });

    // …and anywhere else in the dialog, which is the other half of the same
    // gesture. The zone is a modest box inside a full-screen overlay, and a
    // file released a few pixels outside it used to VANISH: the page-level
    // drop handler (§5b `_onDrop`) declines every drop that lands on an open
    // upload overlay — correctly, since the dialog owns it — and then had
    // nobody to hand it to, so it cancelled the browser's default and
    // returned. No chip, no toast, no error, no request: the exact "I picked
    // a file and nothing happened" this dialog was reported for (#2592).
    // Treated as a drop on the zone itself so there is one code path, and
    // the file shows up in the zone where the reader is looking.
    const panel = dropEl.closest ? dropEl.closest(".cloud-chat-upload-panel") : null;
    if (panel) {
      panel.addEventListener("dragover", (e) => {
        e.preventDefault();
        // The zone lights up for a drag anywhere in the dialog, because the
        // zone is where the file is about to land — an affordance that is
        // missing exactly where the reader most needs telling.
        dropEl.classList.add("is-dragover");
      });
      panel.addEventListener("dragleave", (e) => {
        if (panel.contains && panel.contains(e.relatedTarget)) return;
        dropEl.classList.remove("is-dragover");
      });
      panel.addEventListener("drop", (e) => {
        dropEl.classList.remove("is-dragover");
        // Already handled by the zone's own listener above — this one only
        // exists for the rest of the panel.
        if (dropEl === e.target || (dropEl.contains && dropEl.contains(e.target))) return;
        const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
        if (!f) return;
        e.preventDefault();
        onFile(f);
      });
    }
  }

  function showDropFile(dropEl, filenameEl, file) {
    dropEl.classList.add("has-file");
    if (filenameEl) {
      // textContent is already XSS-safe; escHtml would double-escape and show
      // literal entities (e.g. "a&amp;b.csv"). Assign the raw name.
      filenameEl.textContent = file.name + " (" + fmtSize(file.size) + ")";
      filenameEl.hidden = false;
    }
  }

  function clearDropFile(dropEl, filenameEl) {
    dropEl.classList.remove("has-file");
    if (filenameEl) { filenameEl.textContent = ""; filenameEl.hidden = true; }
  }

  /** The tone for a response, read from the same body `requestErrorCopy`
   *  reads. Cloned, because a Response body can only be consumed once and
   *  both of them want it. */
  async function _responseTone(res) {
    let code = "";
    try {
      const body = await res.clone().json();
      const d = body && body.detail;
      if (d && typeof d === "object") code = String(d.kind || d.code || "");
      else if (typeof d === "string") code = d;
    } catch (_) { /* empty or non-JSON error body */ }
    return requestErrorTone(res.status, code);
  }

  function showDialogError(errorEl, msg, tone = "warn") {
    if (!errorEl) return;
    // The slot used to be the tinted box itself (textContent straight in).
    // It now HOSTS the shared .notice, so a dialog says things the same way
    // the transcript and the toasts do.
    errorEl.textContent = "";
    if (window.agnesNotice) {
      errorEl.appendChild(window.agnesNotice(msg, tone, { placement: "inline" }));
    } else {
      errorEl.textContent = msg;
    }
    errorEl.hidden = false;
  }

  function clearDialogError(errorEl) {
    if (!errorEl) return;
    errorEl.textContent = "";
    errorEl.hidden = true;
  }

  function setSubmitBusy(btn, busy, label) {
    if (!btn) return;
    btn.disabled = busy;
    if (busy) {
      btn.innerHTML = '<span class="cloud-chat-upload-spinner" aria-hidden="true"></span>' + escHtml(label || "Uploading…");
    } else {
      btn.textContent = label || "Upload";
    }
  }

  // ── Dialog 1: Data file ───────────────────────────────────────────────────

  const DATA_OVERLAY = "chat-upload-data-overlay";
  wireCloseButtons(DATA_OVERLAY);

  const dataDropEl      = $("chat-data-drop");
  const dataFileInput   = $("chat-data-file");
  const dataFilenameEl  = $("chat-data-drop-filename");
  const dataRegisterCb  = $("chat-data-register");
  const dataTableNameRow = $("chat-data-table-name-row");
  const dataTableNameIn = $("chat-data-table-name");
  const dataErrorEl     = $("chat-data-error");
  const dataSubmitBtn   = $("chat-data-submit");

  let _dataFile = null;

  // Show/hide table-name field when checkbox changes.
  if (dataRegisterCb) {
    dataRegisterCb.addEventListener("change", () => {
      if (dataTableNameRow) dataTableNameRow.hidden = !dataRegisterCb.checked;
    });
  }

  function resetDataDialog() {
    _dataFile = null;
    if (dataDropEl) clearDropFile(dataDropEl, dataFilenameEl);
    if (dataFileInput) dataFileInput.value = "";
    if (dataRegisterCb) dataRegisterCb.checked = false;
    if (dataTableNameRow) dataTableNameRow.hidden = true;
    if (dataTableNameIn) dataTableNameIn.value = "";
    if (dataErrorEl) clearDialogError(dataErrorEl);
    if (dataSubmitBtn) { dataSubmitBtn.disabled = true; dataSubmitBtn.textContent = "Upload"; }
  }

  wireDropZone(dataDropEl, dataFileInput, (file) => {
    const MAX = 20 * 1024 * 1024;
    if (file.size > MAX) {
      showDialogError(dataErrorEl, "File is too large — max 20 MB per upload.", "warn");
      return;
    }
    clearDialogError(dataErrorEl);
    _dataFile = file;
    showDropFile(dataDropEl, dataFilenameEl, file);
    if (dataSubmitBtn) dataSubmitBtn.disabled = false;
    // Auto-fill table name from filename stem.
    if (dataTableNameIn) {
      const stem = file.name.replace(/\.[^.]+$/, "").replace(/[^A-Za-z0-9_]/g, "_").replace(/_+/g, "_").replace(/^_|_$/g, "") || "upload";
      dataTableNameIn.value = stem;
    }
  });

  if (dataSubmitBtn) {
    dataSubmitBtn.addEventListener("click", async () => {
      if (!_dataFile) return;
      // A co-drive sandbox never mounts the personal workspace this endpoint
      // writes to — the same refusal the paste/drop path already shows.
      if (ChatAttachments.refuseIfCoDrive()) return;
      // Checked BEFORE uploading, not just at addUploaded() time: past this
      // point the file is already saved server-side and the dialog closes on
      // its own success toast, so a cap hit after the fact reads as "it
      // worked" while the chip silently never lands.
      if (ChatAttachments.refuseIfFull()) return;
      clearDialogError(dataErrorEl);
      setSubmitBusy(dataSubmitBtn, true, "Uploading…");

      try {
        // May run before any session exists (fresh landing page) — create
        // one now so the upload's chat_id matches the one the user actually
        // ends up in, rather than an empty id the real session (created on
        // send) could never match (TEAG-212, #2869).
        const chatId = await _ensureUploadChatId();
        const uploadName = ChatAttachments.uploadName(_dataFile);
        const fd = new FormData();
        // Third argument = the filename the server sees. Without it the OS's
        // own name goes up and a space in it is a 400 (#2184).
        fd.append("file", _dataFile, uploadName);
        fd.append("kind", "data");
        // `chat_id` is required server-side (TEAG-212) — `_ensureUploadChatId`
        // above already creates one when none exists yet.
        fd.append("chat_id", chatId || "");
        if (dataRegisterCb && dataRegisterCb.checked) {
          fd.append("register_as_table", "true");
          const tname = (dataTableNameIn && dataTableNameIn.value.trim()) || "";
          if (tname) fd.append("table_name", tname);
        }

        const res = await fetch("/api/chat/uploads", {
          method: "POST", body: fd, credentials: "same-origin",
        });

        if (res.ok) {
          const data = await res.json();
          const tableRequested = !!(dataRegisterCb && dataRegisterCb.checked);
          closeOverlay(DATA_OVERLAY);
          resetDataDialog();
          if (tableRequested && !data.table_name) {
            showToast(data.hint || "File uploaded, but it could not be registered as a table.", "warn", { durationMs: 9000 });
          } else {
            showToast(data.hint || "File uploaded to your workspace.", "ok", { durationMs: 5000 });
          }
          // Same sentence the composer chip shows: on an engine-backed instance
          // a file over the per-turn ceiling cannot reach a conversation that is
          // already running. The green toast alone read as "delivered".
          if (data.delivery_warning) {
            showToast(data.delivery_warning, "warn", { durationMs: 9000 });
          }
          // Without this the upload succeeded but the conversation never
          // learned about it: no chip, no attachment on the next message —
          // just a toast that flashed and disappeared (TEAG-211).
          ChatAttachments.addUploaded({
            uploadName,
            path: data.workspace_path || `uploads/${uploadName}`,
            kind: "data",
            deliveryWarning: data.delivery_warning || null,
            uploadChatId: chatId,
            uploadId: data.upload_id || null,
          });
        } else {
          let msg = "Upload failed.";
          if (res.status === 413) {
            msg = "File too large — max 20 MB per chat upload.";
          } else if (res.status === 415) {
            msg = "File type not allowed for data uploads. Use CSV, Parquet, or Excel.";
          } else {
            msg = await requestErrorCopy(res.clone(), msg);
          }
          showDialogError(dataErrorEl, msg, await _responseTone(res));
        }
      } catch (err) {
        showDialogError(dataErrorEl, "Upload failed: " + String(err));
      } finally {
        setSubmitBusy(dataSubmitBtn, false, "Upload");
      }
    });
  }

  // ── Dialog 2: Store submission ────────────────────────────────────────────

  const STORE_OVERLAY = "chat-upload-store-overlay";
  wireCloseButtons(STORE_OVERLAY);

  const storeDropEl     = $("chat-store-drop");
  const storeFileInput  = $("chat-store-file");
  const storeFilenameEl = $("chat-store-drop-filename");
  const storeErrorEl    = $("chat-store-error");
  const storeSubmitBtn  = $("chat-store-submit");
  const storeTiles      = $("chat-store-type-tiles");
  const storeStackCb    = $("chat-store-stack");
  const storeShareCb    = $("chat-store-share");

  let _storeFile = null;

  // The primary action names the destination the checkboxes actually chose:
  // sharing is the only one that leaves the uploader's account, so it takes
  // the label. Everything else is a Library save.
  function storeSubmitLabel() {
    return (storeShareCb && storeShareCb.checked) ? "Submit to Store" : "Save to Library";
  }

  if (storeShareCb) {
    storeShareCb.addEventListener("change", () => {
      if (storeSubmitBtn && !storeSubmitBtn.disabled) {
        storeSubmitBtn.textContent = storeSubmitLabel();
      }
    });
  }

  // Store type-tile interaction (radio + visual active class).
  if (storeTiles) {
    storeTiles.querySelectorAll("label").forEach((lbl) => {
      lbl.addEventListener("click", () => {
        storeTiles.querySelectorAll("label").forEach((l) => l.classList.remove("is-active"));
        lbl.classList.add("is-active");
      });
    });
  }

  function resetStoreDialog() {
    _storeFile = null;
    if (storeDropEl) clearDropFile(storeDropEl, storeFilenameEl);
    if (storeFileInput) storeFileInput.value = "";
    if (storeErrorEl) clearDialogError(storeErrorEl);
    // Destination defaults: Library + Stack on, sharing off (Private is the
    // default for anything uploaded through chat).
    if (storeStackCb) storeStackCb.checked = true;
    if (storeShareCb) storeShareCb.checked = false;
    if (storeSubmitBtn) { storeSubmitBtn.disabled = true; storeSubmitBtn.textContent = storeSubmitLabel(); }
    // Reset type to skill.
    if (storeTiles) {
      storeTiles.querySelectorAll("label").forEach((l) => l.classList.remove("is-active"));
      const first = storeTiles.querySelector("label");
      if (first) first.classList.add("is-active");
      const radio = storeTiles.querySelector('input[value="skill"]');
      if (radio) radio.checked = true;
    }
  }

  wireDropZone(storeDropEl, storeFileInput, (file) => {
    const MAX = 50 * 1024 * 1024;
    if (file.size > MAX) {
      showDialogError(storeErrorEl, "File too large — max 50 MB for store submissions.", "warn");
      return;
    }
    if (!/\.(zip|skill)$/i.test(file.name)) {
      showDialogError(storeErrorEl, "Only .zip or .skill files are accepted for store submissions.", "warn");
      return;
    }
    clearDialogError(storeErrorEl);
    _storeFile = file;
    showDropFile(storeDropEl, storeFilenameEl, file);
    if (storeSubmitBtn) {
      storeSubmitBtn.disabled = false;
      storeSubmitBtn.textContent = storeSubmitLabel();
    }
  });

  if (storeSubmitBtn) {
    storeSubmitBtn.addEventListener("click", async () => {
      if (!_storeFile) return;
      clearDialogError(storeErrorEl);
      const share = !!(storeShareCb && storeShareCb.checked);
      const wantStack = !!(storeStackCb && storeStackCb.checked);
      setSubmitBusy(storeSubmitBtn, true, share ? "Submitting…" : "Saving…");

      try {
        // Step 1: run /preview to extract frontmatter (name, description).
        const type = storeTiles
          ? (storeTiles.querySelector('input[name="chat-store-type"]:checked') || {}).value || "skill"
          : "skill";

        const previewFd = new FormData();
        previewFd.append("file", _storeFile);
        previewFd.append("type", type);
        const previewRes = await fetch("/api/store/entities/preview", {
          method: "POST", body: previewFd, credentials: "same-origin",
        });

        let name = "", description = "", title = "";
        if (previewRes.ok) {
          const preview = await previewRes.json();
          name        = preview.name        || "";
          description = preview.description || "";
          title       = preview.title       || name;
        } else {
          // Validation failed (e.g. wrong type or malformed zip) — surface error.
          let msg = "Bundle validation failed.";
          try {
            const j = await previewRes.json();
            if (j && j.detail) {
              msg = typeof j.detail === "object"
                ? (j.detail.code || "validation_failed")
                : String(j.detail);
            }
          } catch (_) {}
          showDialogError(storeErrorEl, msg + " Check the bundle layout and try again.");
          return;
        }

        // Step 2: create the entity. Mirror the shape from store_upload.html.
        const fd = new FormData();
        fd.append("file", _storeFile);
        fd.append("type", type);
        fd.append("name", name);
        fd.append("description", description);
        fd.append("title", title || name);
        // The "Share with everyone" checkbox IS the access choice: unchecked
        // keeps the entity private to its author's Library, checked submits it
        // to the Store for review. Same field the /skills builder writes.
        fd.append("access", share ? "everyone" : "private");
        // No photo, docs, category, video_url in the quick-submit path — the user
        // can edit those on the item's page in the Library afterwards.

        const res = await fetch("/api/store/entities", {
          method: "POST", body: fd, credentials: "same-origin",
        });

        if (res.ok) {
          const entity = await res.json();

          // Step 3: the Stack checkbox. A private entity is installable by its
          // own author; a shared one is still under review, so the install is
          // refused with 409 until it is approved — say so instead of
          // pretending it landed.
          let stackOk = false, stackPending = false;
          if (wantStack) {
            try {
              const ir = await fetch(
                "/api/store/entities/" + encodeURIComponent(entity.id) + "/install",
                { method: "POST", credentials: "same-origin" },
              );
              stackOk = ir.ok;
              stackPending = ir.status === 409;
            } catch (_) { /* network — reported as "not added" below */ }
          }

          closeOverlay(STORE_OVERLAY);
          resetStoreDialog();

          let msg = share
            ? "Submitted to the Store for review. It's in your Library now."
            : "Saved to your Library, private to you.";
          if (wantStack && stackOk) {
            msg += " Added to your stack.";
          } else if (wantStack && stackPending) {
            msg += " Add it to your stack once the review approves it.";
          } else if (wantStack) {
            msg += " Could not add it to your stack — do it from the Library.";
          }
          showToast(msg, "ok", { durationMs: 6000 });
          setTimeout(() => {
            window.open("/library?new=" + encodeURIComponent(entity.id), "_blank", "noopener");
          }, 600);
        } else {
          let msg = share ? "Submission failed." : "Save failed.";
          if (res.status === 409) {
            msg = "A Store entity with this name already exists under your account.";
          } else {
            // The two review verdicts have their own sentences; everything
            // else — including a 429 — goes through the shared mapper rather
            // than printing `d.code` (a bare token) or `String(d)` (which is
            // "[object Object]" for every structured refusal).
            const peek = res.clone();
            let verdict = "";
            try {
              const j = await peek.json();
              const d = j && j.detail;
              if (d && typeof d === "object") verdict = String(d.code || "");
            } catch (_) {}
            if (verdict === "validation_failed") {
              msg = "Bundle did not pass review. Fix the issues and upload again.";
            } else if (verdict === "security_blocked") {
              msg = "Upload blocked: security review found risky patterns.";
            } else {
              msg = await requestErrorCopy(res.clone(), msg);
            }
          }
          showDialogError(storeErrorEl, msg, await _responseTone(res));
        }
      } catch (err) {
        showDialogError(storeErrorEl, "Upload failed: " + String(err));
      } finally {
        setSubmitBusy(storeSubmitBtn, false, storeSubmitLabel());
      }
    });
  }

  // ── Dialog 3: Image / Document ────────────────────────────────────────────

  const MEDIA_OVERLAY = "chat-upload-media-overlay";
  wireCloseButtons(MEDIA_OVERLAY);

  const mediaDropEl     = $("chat-media-drop");
  const mediaFileInput  = $("chat-media-file");
  const mediaFilenameEl = $("chat-media-drop-filename");
  const mediaErrorEl    = $("chat-media-error");
  const mediaSubmitBtn  = $("chat-media-submit");

  let _mediaFile = null;

  // Derive kind from mime / extension.
  function _mediaKind(file) {
    const ct = (file.type || "").toLowerCase();
    if (ct.startsWith("image/")) return "image";
    if (ct === "application/pdf") return "document";
    const ext = (file.name || "").toLowerCase().match(/\.[^.]+$/);
    if (ext && [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"].includes(ext[0])) return "image";
    return "document";  // txt, md, pdf → document
  }

  function resetMediaDialog() {
    _mediaFile = null;
    if (mediaDropEl) clearDropFile(mediaDropEl, mediaFilenameEl);
    if (mediaFileInput) mediaFileInput.value = "";
    if (mediaErrorEl) clearDialogError(mediaErrorEl);
    if (mediaSubmitBtn) { mediaSubmitBtn.disabled = true; mediaSubmitBtn.textContent = "Upload"; }
  }

  wireDropZone(mediaDropEl, mediaFileInput, (file) => {
    const MAX = 20 * 1024 * 1024;
    if (file.size > MAX) {
      showDialogError(mediaErrorEl, "File too large — max 20 MB per chat upload.", "warn");
      return;
    }
    clearDialogError(mediaErrorEl);
    _mediaFile = file;
    showDropFile(mediaDropEl, mediaFilenameEl, file);
    if (mediaSubmitBtn) mediaSubmitBtn.disabled = false;
  });

  if (mediaSubmitBtn) {
    mediaSubmitBtn.addEventListener("click", async () => {
      if (!_mediaFile) return;
      // A co-drive sandbox never mounts the personal workspace this endpoint
      // writes to — the same refusal the paste/drop path already shows.
      if (ChatAttachments.refuseIfCoDrive()) return;
      // Checked BEFORE uploading, not just at addUploaded() time: past this
      // point the file is already saved server-side and the dialog closes on
      // its own success toast, so a cap hit after the fact reads as "it
      // worked" while the chip silently never lands.
      if (ChatAttachments.refuseIfFull()) return;
      clearDialogError(mediaErrorEl);
      setSubmitBusy(mediaSubmitBtn, true, "Uploading…");

      try {
        // May run before any session exists (fresh landing page) — create
        // one now so the upload's chat_id matches the one the user actually
        // ends up in, rather than an empty id the real session (created on
        // send) could never match (TEAG-212, #2869).
        const chatId = await _ensureUploadChatId();
        const kind = _mediaKind(_mediaFile);
        const uploadName = ChatAttachments.uploadName(_mediaFile);
        const fd = new FormData();
        // Third argument = the filename the server sees. Without it the OS's
        // own name goes up and a space in it is a 400 (#2184).
        fd.append("file", _mediaFile, uploadName);
        fd.append("kind", kind);
        // `chat_id` is required server-side (TEAG-212) — `_ensureUploadChatId`
        // above already creates one when none exists yet.
        fd.append("chat_id", chatId || "");

        const res = await fetch("/api/chat/uploads", {
          method: "POST", body: fd, credentials: "same-origin",
        });

        if (res.ok) {
          const data = await res.json();
          closeOverlay(MEDIA_OVERLAY);
          resetMediaDialog();
          showToast(data.hint || "File uploaded to your workspace.", "ok", { durationMs: 5000 });
          // Same sentence the composer chip shows: on an engine-backed instance
          // a file over the per-turn ceiling cannot reach a conversation that is
          // already running. The green toast alone read as "delivered".
          if (data.delivery_warning) {
            showToast(data.delivery_warning, "warn", { durationMs: 9000 });
          }
          // Without this the upload succeeded but the conversation never
          // learned about it: no chip, no attachment on the next message —
          // just a toast that flashed and disappeared (TEAG-211).
          ChatAttachments.addUploaded({
            uploadName,
            path: data.workspace_path || `uploads/${uploadName}`,
            kind,
            deliveryWarning: data.delivery_warning || null,
            uploadChatId: chatId,
            uploadId: data.upload_id || null,
          });
        } else {
          let msg = "Upload failed.";
          if (res.status === 413) {
            msg = "File too large — max 20 MB per chat upload.";
          } else {
            // 415 used to be a fixed list here that had already gone stale
            // (it never mentioned Word, and would have needed a manual edit
            // for every future addition like pptx/rtf — #2492). The server's
            // detail names the rejected type and the real accepted list.
            msg = await requestErrorCopy(res.clone(), msg);
          }
          showDialogError(mediaErrorEl, msg, await _responseTone(res));
        }
      } catch (err) {
        showDialogError(mediaErrorEl, "Upload failed: " + String(err));
      } finally {
        setSubmitBusy(mediaSubmitBtn, false, "Upload");
      }
    });
  }

  // ── Dialog 4: Attach an existing upload from another chat (TEAG-212) ──────
  //
  // An upload is scoped to the chat it landed in (server-side, TEAG-212);
  // this dialog is the explicit, user-driven way to widen that — never
  // automatic. GET /api/chat/uploads lists the caller's OWN uploads across
  // their OWN chats (never another user's); POST .../attach widens the
  // chosen upload's visibility to include the current chat. No file is
  // re-uploaded: attaching drops a ready chip straight in, referencing the
  // same on-disk file the original upload already put in the workspace.

  const EXISTING_OVERLAY   = "chat-upload-existing-overlay";
  wireCloseButtons(EXISTING_OVERLAY);

  const existingStatusEl = $("chat-existing-status");
  const existingEmptyEl  = $("chat-existing-empty");
  const existingListEl   = $("chat-existing-list");
  const existingErrorEl  = $("chat-existing-error");

  function _fmtWhen(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  /** One row: filename, which chat it came from, when, and a button to use
   *  it here. Built with createElement/textContent throughout — filenames
   *  and chat ids are caller-controlled but still untrusted-by-origin data
   *  reaching the DOM. */
  function _renderExistingRow(upload) {
    const li = document.createElement("li");
    li.className = "cloud-chat-existing-upload-row";

    const info = document.createElement("span");
    info.className = "cloud-chat-existing-upload-info";

    const name = document.createElement("span");
    name.className = "cloud-chat-existing-upload-name";
    name.textContent = upload.filename;
    info.appendChild(name);
    const conversion = typeof ChatConversionBadge !== "undefined" ? ChatConversionBadge.render(upload.conversion) : null;
    if (conversion) info.appendChild(conversion);

    const meta = document.createElement("span");
    meta.className = "cloud-chat-existing-upload-meta";
    const already = (upload.visible_chat_ids || []).includes(currentChatId);
    const when = _fmtWhen(upload.created_at);
    // The sidebar cache is the only client-side source for a chat's title —
    // best-effort: an archived or not-yet-loaded origin chat falls back to
    // the generic label rather than an empty one (#2869:
    // the row named its origin only as "another conversation", never which).
    const origin = _sessionsCache.find((s) => s.id === upload.owner_chat_id);
    const originLabel = origin && origin.title ? `"${origin.title}"` : "another conversation";
    meta.textContent = already
      ? "Already available in this conversation"
      : `From ${originLabel}${when ? " · " + when : ""}`;
    info.appendChild(meta);

    li.appendChild(info);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-secondary cloud-chat-existing-upload-use";
    if (already) {
      btn.textContent = "Already here";
      btn.disabled = true;
    } else {
      btn.textContent = "Use here";
      btn.addEventListener("click", () => _attachExisting(upload, btn));
    }
    li.appendChild(btn);

    return li;
  }

  async function _attachExisting(upload, btn) {
    // Checked BEFORE attaching, same as the other three upload paths: past
    // this point the file's visibility already widened server-side and the
    // dialog closes on its own success toast, so a cap hit after the fact
    // would read as "it worked" while `restore()` — built for putting an
    // already-capped batch BACK after a failed send, not for adding a new
    // item — silently grew the strip past MAX_ITEMS (#2869).
    // A co-drive sandbox never mounts the personal workspace this endpoint
    // widens visibility into — the same refusal the paste/drop/dialog paths
    // already show (#2869, round 6).
    if (ChatAttachments.refuseIfCoDrive()) return;
    if (ChatAttachments.refuseIfFull()) return;
    clearDialogError(existingErrorEl);
    btn.disabled = true;
    const originalLabel = btn.textContent;
    btn.textContent = "Attaching…";
    try {
      // May run on the fresh landing page, before any session exists — the
      // attach endpoint 404s on a null chat_id, so create one first (same
      // gate as the three upload paths above, TEAG-212).
      const chatId = await _ensureUploadChatId();
      const res = await fetch(`/api/chat/uploads/${encodeURIComponent(upload.id)}/attach`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ chat_id: chatId }),
      });
      if (!res.ok) {
        const msg = await requestErrorCopy(res, "Could not attach that file.");
        showDialogError(existingErrorEl, msg, await _responseTone(res));
        btn.disabled = false;
        btn.textContent = originalLabel;
        return;
      }
      const data = await res.json();
      // The reader may have switched chats while this request was in
      // flight — the server already widened visibility onto the chat
      // CAPTURED above, not whatever chat is open now, so inserting a chip
      // here would name a file the now-current chat's sandbox was never
      // granted (#2869, round 6). The file is still
      // attached where it was asked to be; the reader can attach it again
      // from the picker if that's the conversation they meant.
      if (ChatAttachments.getChatId() !== chatId) {
        showToast(`${data.filename} was attached to the other conversation, not this one.`, "warn");
        closeOverlay(EXISTING_OVERLAY);
        return;
      }
      // A reused file rides neither an engine turn nor a fresh-sandbox
      // tarball build — both only ever run for a NEW upload — so one too
      // big for the per-turn cap has no delivery channel into an
      // already-running engine sandbox at all (#2869, round 6). Toasted
      // now, same as a fresh oversized upload's dialog success, since
      // `warningShown` below starts true.
      if (data.delivery_warning) {
        showToast(data.delivery_warning, "warn", { durationMs: 9000 });
      }
      // Re-checked here, not just at the top: the first check only refuses
      // a click that was already over the cap — it cannot see a SECOND
      // row's attach that started concurrently and is only now resolving
      // (each row has its own button, so both requests can be in flight at
      // once). The file is already attached server-side either way; this
      // only decides whether the strip also gets a chip for it now, same
      // as a paste/drop landing on an already-full strip (#2869, round 7).
      //
      // Left OPEN, not closed, and the button left USABLE, not "Already
      // here" — a closed dialog with a disabled row was a dead end: the
      // next open renders this row from a fresh list where the server
      // already reports it visible here, so the row shows "Already here"
      // and refuses the very retry that would have added the chip once
      // there was room (round 8). `attach` is idempotent (re-widening an
      // already-widened set is a no-op), so clicking the SAME button again
      // after freeing a slot repeats this whole call and succeeds.
      if (ChatAttachments.refuseIfFull()) {
        btn.disabled = false;
        btn.textContent = originalLabel;
        return;
      }
      // Drop it straight in as a ready chip — the file is already on disk
      // (the flat per-user uploads directory), so there is nothing to
      // upload; only the visibility just changed server-side.
      ChatAttachments.restore([
        {
          id: `att-existing-${data.id}`,
          uploadId: data.id,
          uploadName: data.filename,
          uploadChatId: chatId,
          path: `uploads/${data.filename}`,
          kind: ChatAttachments._pure.kindFor(data.filename, ""),
          status: "ready",
          promise: null,
          previewUrl: null,
          error: null,
          deliveryWarning: data.delivery_warning || null,
          conversion: upload.conversion || null,
          warningShown: true,
        },
      ]);
      showToast(`${data.filename} is ready to use in this conversation.`, "ok");
      closeOverlay(EXISTING_OVERLAY);
    } catch (err) {
      showDialogError(existingErrorEl, "Could not attach that file: " + String(err));
      btn.disabled = false;
      btn.textContent = originalLabel;
    }
  }

  async function _loadExistingUploads() {
    clearDialogError(existingErrorEl);
    existingListEl.replaceChildren();
    existingEmptyEl.hidden = true;
    existingStatusEl.hidden = false;
    try {
      const res = await fetch("/api/chat/uploads", { credentials: "same-origin" });
      if (!res.ok) {
        const msg = await requestErrorCopy(res, "Could not load your previous uploads.");
        showDialogError(existingErrorEl, msg, await _responseTone(res));
        return;
      }
      const uploads = await res.json();
      if (!Array.isArray(uploads) || uploads.length === 0) {
        existingEmptyEl.hidden = false;
        return;
      }
      existingListEl.replaceChildren(...uploads.map(_renderExistingRow));
    } catch (err) {
      showDialogError(existingErrorEl, "Could not load your previous uploads: " + String(err));
    } finally {
      existingStatusEl.hidden = true;
    }
  }

  // ── Dialog 5: Attach an artifact (Ask Agnes in Artifacts, #2983 PR D) ────
  //
  // A searchable picker over the artifacts the reader can read — the same
  // `GET /api/artifacts?view=all` list /artifacts shows, filtered client-side
  // as they type (`ChatArtifactPicker.filterRows`) and re-queried server-side
  // (`q=`) when the typed text is longer than the loaded page would cover.
  // The box also takes a pasted artifact link: `ChatArtifactPicker.parseRef`
  // extracts only the REFERENCE, and the server resolves it as the sender
  // when the message goes — a link to something the reader cannot read is
  // refused then, naming nothing. Picking stages a chip above the composer
  // (`ChatArtifactPicker.stage`); nothing is read or charged before Send.
  // Rows are built with createElement/textContent — titles and owner
  // names are other people's strings reaching the DOM.

  const ARTIFACT_OVERLAY = "chat-artifact-overlay";
  wireCloseButtons(ARTIFACT_OVERLAY);

  const artifactSearchEl = $("chat-artifact-search");
  const artifactStatusEl = $("chat-artifact-status");
  const artifactEmptyEl = $("chat-artifact-empty");
  const artifactListEl = $("chat-artifact-list");
  const artifactErrorEl = $("chat-artifact-error");
  const artifactPasteBtn = $("chat-artifact-paste-submit");
  const ARTIFACT_PAGE = 50;
  let _artifactRows = [];
  // The query `_artifactRows` answers ("" = the unqueried initial page).
  let _artifactRowsQuery = "";
  let _artifactLoadSeq = 0;

  /** Stage one item and tell the reader what happened; closes the dialog on
   *  success so the chip is the next thing they see. */
  function _stageArtifact(item) {
    const picker = window.ChatArtifactPicker;
    if (!picker || !item) return;
    const outcome = picker.stage(item);
    if (outcome === "added") {
      showToast(`${picker.chipLabel(item)} will go with your next message.`, "ok");
      closeOverlay(ARTIFACT_OVERLAY);
    } else if (outcome === "duplicate") {
      showToast("That artifact is already attached.", "warn");
    } else if (outcome === "full") {
      showToast(`At most ${picker.MAX} artifacts per message — remove one first.`, "warn");
    } else {
      showDialogError(artifactErrorEl, "That is not an artifact id or link.");
    }
  }

  function _renderArtifactRow(row) {
    const picker = window.ChatArtifactPicker;
    const li = document.createElement("li");
    li.className = "cloud-chat-existing-upload-row cloud-chat-artifact-row";
    const info = document.createElement("span");
    info.className = "cloud-chat-existing-upload-info";
    const name = document.createElement("span");
    name.className = "cloud-chat-existing-upload-name";
    name.textContent = (typeof row.title === "string" && row.title.trim()) || "Untitled artifact";
    info.appendChild(name);
    const meta = document.createElement("span");
    meta.className = "cloud-chat-existing-upload-meta";
    const bits = [];
    if (row.owner_name || row.owner_email) bits.push(String(row.owner_name || row.owner_email));
    if (Number.isInteger(row.head_version)) bits.push(`v${row.head_version}`);
    const when = _fmtWhen(row.updated_at);
    if (when) bits.push(when);
    meta.textContent = bits.join(" · ");
    info.appendChild(meta);
    li.appendChild(info);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-secondary cloud-chat-existing-upload-use";
    const already = picker && picker.list().some((i) => i.id === row.id || i.ref === row.id);
    if (already) {
      btn.textContent = "Attached";
      btn.disabled = true;
    } else {
      btn.textContent = "Attach";
      btn.addEventListener("click", () => _stageArtifact(picker.itemFromRow(row)));
    }
    li.appendChild(btn);
    return li;
  }

  /** The reference a pasted value names, or null when the box holds search
   *  text. A link (`http…`, or a path) is always a reference; a bare token
   *  counts only at id length (`secrets.token_urlsafe(18)` is 24 chars), so
   *  a short word like "revenue" — which the ref charset also admits — is
   *  searched, not attached. */
  function _pastedArtifactRef(query) {
    const picker = window.ChatArtifactPicker;
    const q = String(query || "").trim();
    if (!picker || !q) return null;
    const ref = picker.parseRef(q);
    if (!ref) return null;
    const isLink = /^https?:\/\//i.test(q) || q.startsWith("/");
    return isLink || q.length >= 20 ? ref : null;
  }

  function _paintArtifactRows() {
    const picker = window.ChatArtifactPicker;
    const query = artifactSearchEl ? artifactSearchEl.value : "";
    const pastedRef = _pastedArtifactRef(query);
    // A pasted link (or id) is offered as its own action rather than matched
    // against titles — it names something the list may not hold.
    if (artifactPasteBtn) artifactPasteBtn.hidden = !pastedRef;
    // Rows loaded for a query are the server's answer (it also matches
    // summary, keywords and tags); only the unqueried list is narrowed here.
    const rows = picker ? picker.rowsToShow(_artifactRows, _artifactRowsQuery, pastedRef ? "" : query) : _artifactRows;
    artifactListEl.replaceChildren(...rows.map(_renderArtifactRow));
    artifactEmptyEl.hidden = rows.length > 0 || !!pastedRef;
  }

  async function _loadArtifacts(q) {
    const seq = ++_artifactLoadSeq;
    clearDialogError(artifactErrorEl);
    artifactStatusEl.hidden = false;
    try {
      const qs = new URLSearchParams({ view: "all", include_trashed: "false", limit: String(ARTIFACT_PAGE) });
      if (q) qs.set("q", q.slice(0, 200));
      else qs.set("sort", "updated");
      const res = await fetch(`/api/artifacts?${qs.toString()}`, { credentials: "same-origin" });
      if (seq !== _artifactLoadSeq) return;
      if (!res.ok) {
        const msg = await requestErrorCopy(res, "Could not load your artifacts.");
        showDialogError(artifactErrorEl, msg, await _responseTone(res));
        return;
      }
      const body = await res.json();
      if (seq !== _artifactLoadSeq) return;
      _artifactRows = Array.isArray(body && body.data) ? body.data : [];
      _artifactRowsQuery = q ? q.trim() : "";
      _paintArtifactRows();
    } catch (err) {
      if (seq !== _artifactLoadSeq) return;
      showDialogError(artifactErrorEl, "Could not load your artifacts: " + String(err));
    } finally {
      if (seq === _artifactLoadSeq) artifactStatusEl.hidden = true;
    }
  }

  let _artifactSearchTimer = null;
  function _openArtifactPicker() {
    if (artifactSearchEl) artifactSearchEl.value = "";
    if (artifactPasteBtn) artifactPasteBtn.hidden = true;
    artifactListEl.replaceChildren();
    artifactEmptyEl.hidden = true;
    _loadArtifacts("");
    if (artifactSearchEl) artifactSearchEl.focus();
  }

  function _stagePastedArtifact() {
    const picker = window.ChatArtifactPicker;
    const ref = _pastedArtifactRef(artifactSearchEl ? artifactSearchEl.value : "");
    if (picker && ref) _stageArtifact(picker.itemFromRef(ref, _artifactRows));
    return !!ref;
  }

  if (artifactSearchEl) {
    artifactSearchEl.addEventListener("input", () => {
      _paintArtifactRows();
      // The loaded page is the newest 50; search text re-asks the server,
      // which searches every artifact the reader can read. A pasted
      // reference is not a search.
      clearTimeout(_artifactSearchTimer);
      const q = artifactSearchEl.value.trim();
      if (_pastedArtifactRef(q)) return;
      _artifactSearchTimer = setTimeout(() => _loadArtifacts(q), 250);
    });
    artifactSearchEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && _stagePastedArtifact()) e.preventDefault();
    });
  }
  if (artifactPasteBtn) artifactPasteBtn.addEventListener("click", _stagePastedArtifact);

  // ── Wire menu items → dialogs ─────────────────────────────────────────────

  if (plusMenu) {
    plusMenu.querySelectorAll("[data-upload-action]").forEach((item) => {
      const action = item.dataset.uploadAction;
      const handler = () => {
        closePlusMenu();
        if (action === "data") {
          resetDataDialog();
          openOverlay(DATA_OVERLAY);
        } else if (action === "store") {
          resetStoreDialog();
          openOverlay(STORE_OVERLAY);
        } else if (action === "media") {
          resetMediaDialog();
          openOverlay(MEDIA_OVERLAY);
        } else if (action === "artifact") {
          openOverlay(ARTIFACT_OVERLAY);
          _openArtifactPicker();
        } else if (action === "existing") {
          openOverlay(EXISTING_OVERLAY);
          _loadExistingUploads();
        }
      };
      item.addEventListener("click", handler);
      item.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); handler(); }
      });
    });
  }

  // ── Session files (#1611) ─────────────────────────────────────────────────
  // The way OUT for files the agent generated in the session workspace: the
  // header "Files" button opens an overlay listing the session's files
  // (GET .../files), each row with a preview action (GET .../files/preview,
  // rendered by the shared modal in static/js/file_preview.js), a download
  // link (GET .../files/download — served attachment+nosniff), a
  // save-to-Library action (POST .../files/save-artefact) and — for
  // .html/.htm/.md/.markdown files — a Publish action (POST
  // .../files/publish, plan Task 11 / spec §19). Rows are built with
  // createElement + textContent — file names/paths are agent-chosen
  // strings, never innerHTML.

  const PUBLISHABLE_FILE_EXTS = ["html", "htm", "md", "markdown"];
  function _fileExt(name) {
    const dot = name.lastIndexOf(".");
    return dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
  }

  /** A small, dynamically-built form (title / visibility / design system) —
   *  the "Publish" action's own dialog, built the same way modal.js builds
   *  confirm/alert/prompt (same `.modal-backdrop`/`.modal-card`/
   *  `.modal-actions` global classes) since this repo's design-system
   *  contract keeps page CSS out of chat.js and there is no chat template
   *  this task owns to carry static dialog markup instead.
   *  Resolves `{title, visibility, design_system}` or `null` on cancel. */
  function openPublishDialog(defaultTitle) {
    return new Promise((resolve) => {
      const backdrop = document.createElement("div");
      backdrop.className = "modal-backdrop is-open";
      backdrop.setAttribute("role", "dialog");
      backdrop.setAttribute("aria-modal", "true");
      backdrop.dataset.noEscClose = "1"; // this dialog owns its own Escape handling below

      const card = document.createElement("div");
      card.className = "modal-card";
      card.innerHTML =
        '<h3>Publish</h3>' +
        '<p class="sub">Creates an Artifact at a stable link.</p>' +
        '<label for="pub-dlg-title">Title</label>' +
        '<input type="text" id="pub-dlg-title" placeholder="Derived from the content when left blank">' +
        '<label for="pub-dlg-visibility">Visibility</label>' +
        '<select id="pub-dlg-visibility">' +
        '<option value="">Instance default</option>' +
        '<option value="instance">Instance — everyone signed in (per sharing)</option>' +
        (window.AGNES_ARTIFACT_PUBLIC_LINKS === false ? "" : '<option value="public">Public — anyone with the link</option>') +
        '</select>' +
        '<label for="pub-dlg-design-system">Design system</label>' +
        '<select id="pub-dlg-design-system"><option value="">None</option></select>';
      backdrop.appendChild(card);

      const titleInput = card.querySelector("#pub-dlg-title");
      const visSelect = card.querySelector("#pub-dlg-visibility");
      const dsSelect = card.querySelector("#pub-dlg-design-system");
      titleInput.value = defaultTitle || "";

      // Best-effort: an unreachable/disabled catalogue just leaves "None".
      fetch("/api/design-systems", { credentials: "same-origin" })
        .then((r) => (r.ok ? r.json() : { data: [] }))
        .then((body) => {
          (body.data || []).forEach((d) => {
            // `design_system` is provenance and must pin a VERSION:
            // `ArtifactsService._require_design_system` only accepts
            // `<ref>@<number>`, so a bare slug 422s. A system with no
            // version yet has nothing to render against, so it is not
            // offered at all.
            if (!d.head_version) return;
            const opt = document.createElement("option");
            opt.value = `${d.id}@${d.head_version}`;
            opt.textContent = `${d.name} (${d.slug}) \u00b7 v${d.head_version}`;
            dsSelect.appendChild(opt);
          });
        })
        .catch(() => {});

      const actions = document.createElement("div");
      actions.className = "modal-actions";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-secondary";
      cancelBtn.textContent = "Cancel";
      const okBtn = document.createElement("button");
      okBtn.type = "button";
      okBtn.className = "btn btn-primary";
      okBtn.textContent = "Publish";
      actions.appendChild(cancelBtn);
      actions.appendChild(okBtn);
      card.appendChild(actions);

      let done = false;
      function settle(value) {
        if (done) return;
        done = true;
        document.removeEventListener("keydown", onKey, true);
        backdrop.remove();
        resolve(value);
      }
      function onKey(e) {
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); settle(null); }
        else if (e.key === "Enter" && e.target !== dsSelect && e.target !== visSelect) {
          e.preventDefault();
          settle({ title: titleInput.value.trim() || null, visibility: visSelect.value || null, design_system: dsSelect.value || null });
        }
      }
      backdrop.addEventListener("click", (e) => { if (e.target === backdrop) settle(null); });
      cancelBtn.addEventListener("click", () => settle(null));
      okBtn.addEventListener("click", () => settle({
        title: titleInput.value.trim() || null,
        visibility: visSelect.value || null,
        design_system: dsSelect.value || null,
      }));
      document.addEventListener("keydown", onKey, true);

      document.body.appendChild(backdrop);
      titleInput.focus();
    });
  }

  const filesListEl = $("chat-files-list");
  const filesStatusEl = $("chat-files-status");
  const filesErrorEl = $("chat-files-error");

  function setFilesStatus(msg) {
    if (!filesStatusEl) return;
    filesStatusEl.textContent = msg || "";
    filesStatusEl.hidden = !msg;
  }

  // Deck preview widget island (ADR-FE-7). Decks go to the React pane when
  // it is on the page and mounted; otherwise to the text modal as before.
  const DECK_ISLAND = '[data-agnes-island="deck-preview"][data-ready]';
  function isDeck(f) {
    return /\.pptx$/i.test(f.name || f.path || "");
  }
  function openDeckPreview(chatId, f, auto) {
    if (!isDeck(f) || !document.querySelector(DECK_ISLAND)) return false;
    // Every deck of the chat goes along, so the pane can switch between them
    // without the reader hunting for the other chip.
    const decks = _chatDecks.some((d) => d.path === f.path)
      ? _chatDecks
      : [..._chatDecks, { path: f.path, name: f.name, version: saveStamp(f) }];
    document.dispatchEvent(new CustomEvent("agnes:deck-preview-open", {
      detail: {
        chatId: chatId,
        path: f.path,
        name: f.name,
        auto: !!auto,
        // Which save of the file this is: closing one version of a deck does
        // not keep the agent's next save of it from opening by itself.
        version: saveStamp(f),
        decks: decks,
      },
    }));
    return true;
  }

  function openPreview(chatId, f) {
    if (openDeckPreview(chatId, f, false)) return;
    if (typeof window.openFilePreview !== "function") return;
    window.openFilePreview({
      previewUrl:
        "/api/chat/sessions/" + encodeURIComponent(chatId) +
        "/files/preview?path=" + encodeURIComponent(f.path),
      filename: f.name,
      sizeLabel: fmtSize(f.size_bytes),
      downloadHref:
        "/api/chat/sessions/" + encodeURIComponent(chatId) +
        "/files/download?path=" + encodeURIComponent(f.path),
      downloadName: f.name,
    });
  }

  function fileDetail(f) {
    const parts = [];
    const dir = f.path.endsWith(f.name) ? f.path.slice(0, f.path.length - f.name.length) : "";
    if (dir && dir !== "outputs/") parts.push(dir);
    parts.push(fmtSize(f.size_bytes));
    if (f.modified_at) parts.push(fmtFileWhen(f.modified_at));
    return parts.filter(Boolean).map((p) => p.replace(/ /g, "\u00a0")).join(" · ");
  }

  function fmtFileWhen(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    const now = new Date();
    if (d.toDateString() === now.toDateString()) {
      return "Today, " + d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
    }
    const day = { month: "short", day: "numeric" };
    if (d.getFullYear() !== now.getFullYear()) day.year = "numeric";
    return d.toLocaleDateString(undefined, day);
  }

  function sessionFileUrl(chatId, f, kind) {
    return "/api/chat/sessions/" + encodeURIComponent(chatId) +
      "/files/" + kind + "?path=" + encodeURIComponent(f.path);
  }

  function followLink(href, attrs) {
    const a = document.createElement("a");
    a.href = href;
    Object.entries(attrs).forEach(([k, v]) => a.setAttribute(k, v));
    a.hidden = true;
    document.body.appendChild(a);
    a.click();
    a.remove();
  }

  function downloadSessionFile(chatId, f) {
    followLink(sessionFileUrl(chatId, f, "download"), { download: f.name });
  }

  async function saveSessionFileToLibrary(chatId, f) {
    clearDialogError(filesErrorEl);
    try {
      const res = await fetch(
        "/api/chat/sessions/" + encodeURIComponent(chatId) + "/files/save-artefact",
        {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: f.path }),
        }
      );
      if (res.ok) {
        const data = await res.json();
        showToast("Saved to your Library", "ok");
        return data.library_url || "/library";
      }
      let msg = "Could not save to Library.";
      try {
        const j = await res.json();
        if (j && j.detail) msg = String(j.detail);
      } catch (_) {}
      showDialogError(filesErrorEl, msg);
    } catch (err) {
      showDialogError(filesErrorEl, "Could not save to Library: " + String(err));
    }
    return null;
  }

  async function publishSessionFile(chatId, f) {
    const opts = await openPublishDialog(f.name.replace(/\.[^.]+$/, ""));
    if (!opts) return;
    clearDialogError(filesErrorEl);
    try {
      const res = await fetch(
        "/api/chat/sessions/" + encodeURIComponent(chatId) + "/files/publish",
        {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: f.path, ...opts }),
        }
      );
      if (res.ok) {
        const data = await res.json();
        const link = data.url || "";
        showToast(link ? "Published — " + link : "Published to your Artifacts", "ok", { durationMs: 8000 });
        if (link && navigator.clipboard) {
          try { await navigator.clipboard.writeText(link); } catch (_) {}
        }
        return;
      }
      let msg = "Could not publish.";
      try {
        const j = await res.json();
        const d = j && j.detail;
        if (d && typeof d === "object") msg = d.message || d.error || msg;
        else if (typeof d === "string" && d) msg = d;
      } catch (_) {}
      showDialogError(filesErrorEl, msg);
    } catch (err) {
      showDialogError(filesErrorEl, "Could not publish: " + String(err));
    }
  }

  const FILE_ICON_DOWNLOAD =
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M8 2v8.5"/><path d="M4.5 7.5 8 11l3.5-3.5"/><path d="M2.5 13.5h11"/></svg>';

  const _fileSaves = new Map();
  const _fileSavesPending = new Map();

  function renderFileRow(chatId, f) {
    const li = document.createElement("li");
    li.className = "cloud-chat-files-row";
    const pathKey = chatId + "\n" + f.path;
    const saveKey = pathKey + "\n" + (saveStamp(f) || "");
    const state = { publishing: false };
    const saveState = () => ({ libraryUrl: _fileSaves.get(saveKey), saving: _fileSavesPending.has(pathKey) });
    const publishable = PUBLISHABLE_FILE_EXTS.includes(_fileExt(f.name));

    const icon = document.createElement("span");
    icon.className = "cloud-chat-files-icon";
    icon.setAttribute("aria-hidden", "true");
    const dot = f.name.lastIndexOf(".");
    const ext = dot > 0 ? f.name.slice(dot + 1).slice(0, 4) : "";
    icon.textContent = ext || "file";

    const meta = document.createElement("div");
    meta.className = "cloud-chat-files-meta";
    const name = document.createElement("span");
    name.className = "cloud-chat-files-name";
    name.textContent = f.name;
    name.setAttribute("role", "button");
    name.setAttribute("tabindex", "0");
    name.setAttribute("data-tip", f.name);
    name.addEventListener("click", () => openPreview(chatId, f));
    name.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openPreview(chatId, f); }
    });
    const hint = document.createElement("span");
    hint.className = "cloud-chat-files-hint";
    hint.textContent = fileDetail(f);
    meta.appendChild(name);
    meta.appendChild(hint);

    const pill = document.createElement("span");
    pill.className = "cloud-chat-files-saved";
    pill.setAttribute("role", "status");

    function showSaveState() {
      const st = saveState();
      if (st.libraryUrl) {
        pill.textContent = "Saved to Library";
        pill.classList.remove("is-pending");
        li.classList.add("is-saved");
        meta.appendChild(pill);
      } else if (st.saving) {
        pill.textContent = "Saving to Library…";
        pill.classList.add("is-pending");
        meta.appendChild(pill);
      } else {
        pill.remove();
      }
    }

    async function save() {
      if (saveState().saving || saveState().libraryUrl) return;
      _fileSavesPending.set(pathKey, { row: showSaveState });
      showSaveState();
      const url = await saveSessionFileToLibrary(chatId, f);
      const latest = (_fileSavesPending.get(pathKey) || {}).row || showSaveState;
      _fileSavesPending.delete(pathKey);
      if (url) _fileSaves.set(saveKey, url);
      latest();
    }

    function openLibrary() {
      followLink(saveState().libraryUrl, { target: "_blank", rel: "noopener" });
    }

    async function publish() {
      if (state.publishing) return;
      state.publishing = true;
      try {
        await publishSessionFile(chatId, f);
      } finally {
        state.publishing = false;
      }
    }

    if (_fileSavesPending.has(pathKey)) _fileSavesPending.get(pathKey).row = showSaveState;
    showSaveState();
    li.appendChild(icon);
    li.appendChild(meta);

    const actions = document.createElement("div");
    actions.className = "cloud-chat-files-actions";
    const dl = document.createElement("a");
    dl.className = "cloud-chat-files-btn";
    dl.innerHTML = FILE_ICON_DOWNLOAD;
    dl.setAttribute("data-tip", "Download");
    dl.setAttribute("aria-label", "Download " + f.name);
    dl.href = sessionFileUrl(chatId, f, "download");
    dl.setAttribute("download", f.name);
    actions.appendChild(dl);
    if (window.chatRowMenu) {
      const more = window.chatRowMenu.trigger({
        label: f.name,
        heading: () => ({ title: f.name, subtitle: fileDetail(f) }),
        actions: () => [
          { id: "preview", label: "Preview", run: () => { more.focus(); openPreview(chatId, f); } },
          { id: "download", label: "Download", run: () => downloadSessionFile(chatId, f) },
          saveState().libraryUrl
            ? { id: "library", label: "Open in Library", run: openLibrary }
            : { id: "save", label: saveState().saving ? "Saving to Library…" : "Save to Library", run: save },
          publishable ? { id: "publish", label: "Publish as artifact…", run: publish } : null,
        ],
      });
      more.classList.add("cloud-chat-files-more");
      actions.appendChild(more);
    }
    li.appendChild(actions);
    return li;
  }

  /** Fetch the listing. Returns the file array (empty on failure — callers
   *  that run unattended, like the turn-end check, must not surface an error
   *  banner for a background poll). */
  async function fetchSessionFiles(chatId, { quiet = false } = {}) {
    try {
      const res = await fetch(
        "/api/chat/sessions/" + encodeURIComponent(chatId) + "/files",
        { credentials: "same-origin" }
      );
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      // `supported: false` is an engine-backed session (kai-agent) whose
      // engine exposes no files channel for this chat. Carried through as a
      // flag rather than rendered here: this function is also the unattended
      // turn-end poll, which must not paint into the drawer.
      return {
        files: data.files || [],
        truncated: !!data.truncated,
        supported: data.supported !== false,
        ok: true,
      };
    } catch (err) {
      if (!quiet) showDialogError(filesErrorEl, "Could not load session files: " + String(err));
      return { files: [], truncated: false, supported: true, ok: false };
    }
  }

  function closeFileRowMenu() {
    if (window.chatRowMenu && filesListEl && filesListEl.querySelector('.chat-rowmenu-btn[aria-expanded="true"]')) {
      window.chatRowMenu.close();
    }
  }

  function renderFileList(chatId, files, truncated, supported = true) {
    if (!filesListEl) return;
    closeFileRowMenu();
    filesListEl.replaceChildren();
    if (!supported) {
      // Engine-backed session whose engine has no files channel — an honest
      // notice, not an empty list that reads as "your agent produced nothing".
      setFilesStatus(
        "Files for this conversation live in the engine's sandbox, and the engine connected " +
          "to this instance doesn't expose them yet. Ask the assistant to include the content " +
          "in its reply, or ask your operator about an engine upgrade."
      );
      return;
    }
    if (!files.length) {
      setFilesStatus(
        "No files here yet — when the assistant generates a document in this conversation, it shows up in this list."
      );
      return;
    }
    setFilesStatus(truncated ? "Showing the most recent files only." : "");
    files.forEach((f) => filesListEl.appendChild(renderFileRow(chatId, f)));
  }

  function updateFilesBadge(count) {
    const badge = $("chat-files-count");
    if (!badge) return;
    badge.textContent = String(count);
    badge.hidden = count === 0;
    const btn = $("chat-session-files");
    if (btn) {
      if (count > 0) btn.dataset.filesLabel = count === 1 ? "1 file" : `${count} files`;
      else delete btn.dataset.filesLabel;
      btn.setAttribute("aria-label", count > 0 ? `Session files, ${count}` : "Session files");
    }
  }

  async function loadSessionFiles() {
    if (!filesListEl) return;
    const chatId = currentChatId;
    if (!chatId) return;
    clearDialogError(filesErrorEl);
    setFilesStatus("Loading…");
    filesListEl.replaceChildren();
    const seq = ++_filesSeq;
    const { files, truncated, supported, ok } = await fetchSessionFiles(chatId);
    // Third writer of the auto-open baseline, and it must claim the sequence
    // like the other two: an open-time seed still in flight would otherwise
    // land on top of what the user is looking at right now. The guard comes
    // BEFORE the render, not just before the baseline write — painting rows
    // for a conversation the user has since left puts that conversation's
    // download links under their cursor.
    if (seq !== _filesSeq || currentChatId !== chatId) return;
    if (!ok) {
      // A failed listing knows nothing, so it must not be written into the
      // baseline: `files` is `[]` on failure, and adopting that would make
      // the next turn re-report every pre-existing deliverable as fresh and
      // pop the drawer over the reader. fetchSessionFiles has already
      // surfaced the error banner (this path is not quiet); just retire the
      // "Loading…" line and leave what we knew before intact.
      setFilesStatus("");
      return;
    }
    renderFileList(chatId, files, truncated, supported);
    updateFilesBadge(files.length);
    _filesSessionId = chatId;
    _knownOutputs = knownFrom(files);
    _chatDecks = decksFrom(files);
    _baselineKnown = true;
  }

  // ── drawer open/close ─────────────────────────────────────────────────────

  const drawer = $("chat-files-drawer");

  function drawerOpen() {
    return drawer && !drawer.hidden;
  }

  function openFilesDrawer() {
    if (!drawer) return;
    drawer.hidden = false;
    document.body.classList.add("chat-files-open");
    if (filesBtn) filesBtn.setAttribute("aria-expanded", "true");
    // One right-hand slot, two tenants. This drawer and the definition panel
    // are both fixed to the same edge and both push the thread at desktop
    // width, so two open at once is two panels in one place. Each announces
    // itself; each closes on hearing the other. Neither imports the other —
    // the handshake is the whole contract.
    document.dispatchEvent(new CustomEvent("chat:side-panel-open", { detail: "files" }));
    loadSessionFiles();
  }

  document.addEventListener("chat:side-panel-open", (e) => {
    if (e.detail !== "files" && drawerOpen()) closeFilesDrawer();
  });

  function closeFilesDrawer() {
    if (!drawer) return;
    drawer.hidden = true;
    document.body.classList.remove("chat-files-open");
    if (filesBtn) filesBtn.setAttribute("aria-expanded", "false");
  }

  const filesBtn = $("chat-session-files");
  if (filesBtn) {
    filesBtn.addEventListener("click", () => {
      if (!currentChatId) {
        showToast("Open a conversation first", "info");
        return;
      }
      if (drawerOpen()) { closeFilesDrawer(); return; }
      openFilesDrawer();
    });
  }
  const filesCloseBtn = $("chat-files-close");
  if (filesCloseBtn) filesCloseBtn.addEventListener("click", closeFilesDrawer);
  const filesRefreshBtn = $("chat-files-refresh");
  if (filesRefreshBtn) filesRefreshBtn.addEventListener("click", loadSessionFiles);
  document.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || (e.target.closest && e.target.closest(".chat-rowmenu"))) return;
    if (Array.from(document.querySelectorAll('[aria-modal="true"]')).some((m) => m.getClientRects().length)) return;
    if (e.key === "Escape" && drawerOpen()) {
      closeFilesDrawer();
      if (filesBtn) filesBtn.focus();
    }
  });

  // ── open by itself when a turn lands a deliverable ────────────────────────
  // Only for files under `outputs/` — the directory the workspace prompt
  // reserves for things meant FOR the user. An agent touches plenty of other
  // files mid-task (scratch, a script it wrote to run once); popping a panel
  // for those would interrupt the read for something nobody asked to see.
  // Anything else only moves the count on the button.

  const OUTPUTS_PREFIX = "outputs/";
  let _knownOutputs = new Map();
  // Two different questions, and conflating them was a bug: `_filesSessionId`
  // is which conversation the drawer is BOUND to (claimed synchronously, so
  // the badge/row reset can happen before the listing round-trip), while
  // `_baselineKnown` is whether `_knownOutputs` actually reflects it. A seed
  // that failed or was superseded leaves the drawer bound but ignorant — and
  // an ignorant baseline reports every pre-existing file as fresh.
  let _filesSessionId = null;
  let _baselineKnown = false;
  // Bumped by every baseline write. Two fetches for the same conversation can
  // be in flight at once (the open-time seed and a turn-end poll), and they
  // can land out of order; without this, a slow seed overwrites the newer
  // turn-end baseline and the next turn re-reports files as fresh.
  let _filesSeq = 0;

  function isDeliverable(f) {
    return typeof f.path === "string" && f.path.startsWith(OUTPUTS_PREFIX);
  }

  // The deliverables seen so far, each path mapped to what says which save it
  // is. A deck the agent saves again keeps its path, and only these moving
  // say its slides changed.
  function knownFrom(files) {
    return new Map(
      files.filter(isDeliverable).map((f) => [f.path, { mtime: f.modified_at || null, size: f.size_bytes }]),
    );
  }

  // Saved again since `known`? The host listing carries `modified_at`; the
  // engine's live listing carries none (its harvested fallback does), so a
  // stamp is compared only when both sides have one — a listing switching
  // source is not a new save — and the size, which every listing carries,
  // catches the rest. Without it a re-saved deck on an engine instance never
  // looked rewritten and never came back on screen.
  function savedAgain(known, f) {
    if (known.mtime && f.modified_at && known.mtime !== f.modified_at) return true;
    return typeof known.size === "number" && typeof f.size_bytes === "number" && known.size !== f.size_bytes;
  }

  // Which save of a deck, for "the user closed this one": the size plus the
  // stamp where the listing has one, so a same-size rewrite on a host-backed
  // instance is a new version too. A listing switching source changes this
  // key, but it never matters there: the pane is only asked to open itself
  // after `savedAgain` saw a real new save.
  function saveStamp(f) {
    if (typeof f.size_bytes !== "number") return f.modified_at || undefined;
    return "size:" + f.size_bytes + (f.modified_at ? "@" + f.modified_at : "");
  }

  // The chat's decks, in listing order, for the pane's deck switcher.
  let _chatDecks = [];
  function decksFrom(files) {
    return files
      .filter(isDeck)
      .map((f) => ({ path: f.path, name: f.name, version: saveStamp(f) }));
  }

  // The baseline is established when the conversation OPENS. Deriving it
  // lazily from the first turn-end could not work: that listing is fetched
  // AFTER the turn ran, so the turn's own deliverable was already in the
  // baseline it seeded, and the first turn of a conversation — much the
  // commonest way to get a deliverable — could never auto-open the drawer.
  // Doing it here also retires the stale badge/rows a switch used to leave
  // behind.
  document.addEventListener("agnes:session-open", async (e) => {
    const detail = e.detail || {};
    const chatId = detail.chatId || currentChatId;
    if (!chatId) return;
    // A RE-open of the same conversation is not a switch. `ensureWsReady`
    // re-enters openSession whenever the socket is closed, so this fires
    // mid-turn on a reconnect — and folding the listing into the baseline
    // there would absorb a deliverable written while the socket was down as
    // "already seen", leaving the turn-end that follows with nothing fresh
    // and the drawer shut. Nothing about the conversation changed, and the
    // turn-end poll refreshes the view after every turn, so the honest
    // response to a reconnect is to do nothing at all.
    if (detail.switching === false && _filesSessionId === chatId && _baselineKnown) return;
    // Reset synchronously, before the round-trip: until it lands the badge
    // and any open drawer would otherwise still show the previous
    // conversation's count and rows, whose links carry the old chat id.
    const seq = ++_filesSeq;
    _filesSessionId = chatId;
    _knownOutputs = new Map();
    _chatDecks = [];
    _baselineKnown = false;
    updateFilesBadge(0);
    if (drawerOpen() && filesListEl) {
      filesListEl.replaceChildren();
      setFilesStatus("Loading…");
    }
    // The history pass reuses this listing only while it is in flight: once
    // settled it is a snapshot, and a later redraw (a reconnect) must see the
    // files written since.
    const listing = (detail.switching ? _whenPainted(chatId) : Promise.resolve()).then(() =>
      currentChatId === chatId ? fetchSessionFiles(chatId, { quiet: true }) : { files: [], truncated: false, supported: true, ok: false }
    );
    const entry = { chatId, listing };
    _openListing = entry;
    const { files, truncated, supported, ok } = await listing;
    if (_openListing === entry) _openListing = null;
    // A newer switch (or a turn-end baseline) landed while this was in
    // flight — that one owns the state now.
    if (!ok || seq !== _filesSeq || currentChatId !== chatId) return;
    _knownOutputs = knownFrom(files);
    _chatDecks = decksFrom(files);
    _baselineKnown = true;
    updateFilesBadge(files.length);
    if (drawerOpen()) renderFileList(chatId, files, truncated, supported);
  });

  let _uploadListSeq = 0;
  let _uploadListApplied = 0;
  document.addEventListener("agnes:upload-complete", async () => {
    const chatId = currentChatId;
    if (!chatId) return;
    const mine = ++_uploadListSeq;
    const owner = _filesSeq;
    const { files, truncated, supported, ok } = await fetchSessionFiles(chatId, { quiet: true });
    if (!ok || mine < _uploadListApplied || owner !== _filesSeq || currentChatId !== chatId) return;
    _uploadListApplied = mine;
    updateFilesBadge(files.length);
    if (drawerOpen()) renderFileList(chatId, files, truncated, supported);
  });

  document.addEventListener("agnes:turn-end", async () => {
    const chatId = currentChatId;
    if (!chatId) return;
    // Defensive only: agnes:session-open seeds the baseline for every
    // conversation before a turn can end in it. If some future path reaches a
    // turn-end with no baseline at all, re-seed rather than treat every
    // pre-existing file as new — a spurious auto-open on someone else's old
    // files is worse than one missed.
    if (_filesSessionId !== chatId || !_baselineKnown) {
      const seq = ++_filesSeq;
      const seed = await fetchSessionFiles(chatId, { quiet: true });
      // Same ok/ownership rules as the other two writers. Nothing is
      // assigned until the listing actually succeeds: claiming the session
      // with an empty baseline would make the NEXT turn read every
      // pre-existing file as fresh — the spurious auto-open this branch
      // exists to avoid — and would stop this branch from retrying.
      if (!seed.ok || seq !== _filesSeq || currentChatId !== chatId) return;
      _filesSessionId = chatId;
      _knownOutputs = knownFrom(seed.files);
      _chatDecks = decksFrom(seed.files);
      _baselineKnown = true;
      updateFilesBadge(seed.files.length);
      return;
    }
    const seq = ++_filesSeq;
    const { files, truncated, supported, ok } = await fetchSessionFiles(chatId, { quiet: true });
    // Same in-flight guard as the seed above: a slower open-time fetch must
    // not overwrite this newer baseline, or the next turn re-reports these
    // same files as fresh.
    if (!ok || seq !== _filesSeq || currentChatId !== chatId) return;
    updateFilesBadge(files.length);
    const deliverables = files.filter(isDeliverable);
    const fresh = deliverables.filter((f) => !_knownOutputs.has(f.path));
    // A deck saved again under its old path is not fresh (its chip is already
    // on the answer that first made it), but its slides changed, so it is
    // shown again.
    const rewritten = deliverables.filter(
      (f) => (isDeck(f) || isGalleryImage(f)) && _knownOutputs.has(f.path) && savedAgain(_knownOutputs.get(f.path), f),
    );
    _knownOutputs = knownFrom(files);
    _chatDecks = decksFrom(files);
    // An open pane's deck switcher learns about decks this turn wrote, even
    // when the pane does not move to one of them.
    document.dispatchEvent(new CustomEvent("agnes:deck-list", { detail: { chatId, decks: _chatDecks } }));
    if (drawerOpen()) renderFileList(chatId, files, truncated, supported);
    if (!fresh.length && !rewritten.length) return;
    // The file belongs to the turn that made it, so it is delivered THERE —
    // as a chip on the answer, beside the sentence naming it — rather than by
    // throwing a panel over the conversation. The drawer stays reachable from
    // the header for everything the session has accumulated; it just stops
    // being the thing that interrupts the read.
    // A deck saved again gets a chip on the answer that saved it too: that
    // answer says so, and the reader should not have to scroll back for it.
    renderFileChips(chatId, [...fresh, ...rewritten]);
    // A deck the turn just wrote is shown, not only mentioned — unless the
    // user closed the pane in this chat (the island ignores `auto` then).
    const newestDeck = [...rewritten.filter(isDeck), ...fresh.filter(isDeck)].pop();
    if (newestDeck) openDeckPreview(chatId, newestDeck, true);
  });

  /** Attach file chips to the newest assistant bubble. Hovering (or focusing)
   *  a chip reveals its actions — the resting state stays a quiet mention of
   *  a filename, which is what most turns want. */
  function renderFileChips(chatId, files) {
    const articles = document.querySelectorAll("#chat-messages .msg-assistant");
    const bubble = articles.length
      ? articles[articles.length - 1].querySelector(".msg-bubble")
      : null;
    attachFileChips(bubble, chatId, files);
  }

  // ── chips on a reopened conversation ──────────────────────────────────────
  // A chip is added live, at the end of the turn that wrote the file, and the
  // transcript does not persist it — so a reopened chat showed no way back to
  // its files but the drawer, under an answer still saying "the preview is
  // open on the right". Nothing records which turn wrote which file (the
  // engine listing has no mtime), but the answer that delivers a file names
  // it, so each deliverable goes back on every answer that names it.
  // One named nowhere gets no chip; the drawer still lists it.
  let _openListing = null;

  function restoreFileChips(chatId, files) {
    const bubbles = [...document.querySelectorAll("#chat-messages .msg-assistant .msg-bubble")];
    if (!bubbles.length) return;
    const texts = bubbles.map((b) => b.textContent || "");
    const byBubble = new Map();
    const unchipped = bubbles.map((b) => !b.querySelector(":scope > .cloud-chat-file-chips"));
    for (const f of files.filter((x) => isDeliverable(x) && !HELPER_SCRIPT_RE.test(x.name || x.path || ""))) {
      // The whole name, not a substring: `deck.pptx` must not land on an
      // answer about `old-deck.pptx`. Every answer that names it gets the
      // chip, as live delivery gives one to the first answer and to each that
      // saved the deck again.
      const named = mentionPattern(f.name);
      texts.forEach((t, i) => {
        if (!unchipped[i]) return;
        if (!t.includes(f.path) && !named.test(t)) return;
        if (!byBubble.has(i)) byBubble.set(i, []);
        byBubble.get(i).push(f);
      });
    }
    for (const [i, list] of byBubble) attachFileChips(bubbles[i], chatId, list);
  }

  function mentionPattern(name) {
    const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp("(^|[^\\w.-])" + escaped + "(?![\\w-])");
  }

  document.addEventListener("agnes:history-rendered", async (e) => {
    const chatId = (e.detail || {}).chatId;
    if (!chatId) return;
    const pending = _openListing && _openListing.chatId === chatId ? _openListing.listing : null;
    const { files, ok } = await (pending || fetchSessionFiles(chatId, { quiet: true }));
    if (!ok || currentChatId !== chatId) return;
    restoreFileChips(chatId, files);
  });

  // ── the chip of the deck on screen ────────────────────────────────────────
  let _previewing = null;
  function markPreviewingChip() {
    for (const chip of document.querySelectorAll("#chat-messages .cloud-chat-file-chip")) {
      const on = !!_previewing && _previewing.chatId === currentChatId && chip.dataset.path === _previewing.path;
      chip.classList.toggle("is-previewing", on);
      const open = chip.querySelector(".cloud-chat-file-chip-open");
      if (open) {
        if (on) open.setAttribute("aria-current", "true");
        else open.removeAttribute("aria-current");
      }
    }
  }
  document.addEventListener("agnes:agent-panel-shown", (e) => {
    _syncAgentPanelTrack(!!(e.detail && e.detail.docked));
  });
  document.addEventListener("agnes:deck-preview-shown", (e) => {
    _previewing = e.detail || null;
    _syncDeckPaneTrack(!!_previewing);
    markPreviewingChip();
  });

  const HELPER_SCRIPT_RE = /\.(py|sh|bash|js|mjs|ts|rb|pl|ps1|bat)$/i;

  function withoutHelperScripts(files) {
    const deliverables = files.filter(f => !HELPER_SCRIPT_RE.test(f.name || f.path || ""));
    return deliverables.length ? deliverables : files;
  }

  const GALLERY_IMAGE_EXT = /\.(png|jpe?g|webp|gif)$/i;
  const GALLERY_MAX_TILES = 12;
  const GALLERY_MAX_LOADS = 4;

  function isGalleryImage(f) {
    return isDeliverable(f) && GALLERY_IMAGE_EXT.test(f.name || f.path || "");
  }

  function galleryThumbUrl(chatId, path) {
    return (
      "/api/chat/sessions/" + encodeURIComponent(chatId) +
      "/files/thumb?path=" + encodeURIComponent(path)
    );
  }

  function createLoadQueue(limit) {
    let active = 0;
    const waiting = [];
    function pump() {
      while (active < limit && waiting.length) {
        active += 1;
        const start = waiting.shift();
        let released = false;
        start(() => {
          if (released) return;
          released = true;
          active -= 1;
          pump();
        });
      }
    }
    return {
      enqueue(start) {
        waiting.push(start);
        pump();
      },
    };
  }

  const _galleryQueue = createLoadQueue(GALLERY_MAX_LOADS);
  const _galleryOverflow = new WeakMap();
  const _galleryObserver =
    typeof IntersectionObserver === "function"
      ? new IntersectionObserver((entries) => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            _galleryObserver.unobserve(entry.target);
            if (entry.target._loadThumb) entry.target._loadThumb();
          }
        }, { rootMargin: "200px" })
      : null;

  function buildGalleryTile(chatId, f) {
    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "cloud-chat-gallery-tile is-loading";
    tile.dataset.path = f.path;
    tile.setAttribute("aria-label", f.name);

    const img = document.createElement("img");
    img.className = "cloud-chat-gallery-img";
    img.decoding = "async";
    img.alt = f.name;

    const note = document.createElement("span");
    note.className = "cloud-chat-gallery-note";

    let state = "loading";

    function setState(next, text) {
      state = next;
      tile.classList.remove("is-loading", "is-failed", "is-animated");
      if (next !== "ok") tile.classList.add("is-" + next);
      note.textContent = text || "";
    }

    function showFailure(status, detail) {
      if (status === 415 && detail === "animated") setState("animated", "Animated \u2014 open");
      else setState("failed", "Preview unavailable \u2014 retry");
    }

    function load() {
      setState("loading", "");
      _galleryQueue.enqueue((done) => {
        if (!tile.isConnected) {
          setState("failed", "Preview unavailable \u2014 retry");
          done();
          return;
        }
        fetch(galleryThumbUrl(chatId, f.path), { credentials: "same-origin" })
          .then((r) => {
            if (!r.ok) {
              return r
                .json()
                .catch(() => ({}))
                .then((b) => showFailure(r.status, b && b.detail));
            }
            return r.blob().then(
              (blob) =>
                new Promise((resolve) => {
                  const url = URL.createObjectURL(blob);
                  img.onload = () => {
                    URL.revokeObjectURL(url);
                    setState("ok", "");
                    resolve();
                  };
                  img.onerror = () => {
                    URL.revokeObjectURL(url);
                    img.removeAttribute("src");
                    showFailure(0);
                    resolve();
                  };
                  img.src = url;
                }),
            );
          })
          .catch(() => showFailure(0))
          .finally(done);
      });
    }

    tile.addEventListener("click", () => {
      if (state === "failed") load();
      else if (state !== "loading") openPreview(chatId, f);
    });

    tile._loadThumb = load;
    tile.appendChild(img);
    tile.appendChild(note);
    if (_galleryObserver) _galleryObserver.observe(tile);
    else setTimeout(load, 0);
    return tile;
  }

  function placeGalleryTile(gallery, tile) {
    const more = gallery.querySelector(":scope > .cloud-chat-gallery-more");
    if (more) gallery.insertBefore(tile, more);
    else gallery.appendChild(tile);
  }

  function refreshGalleryMore(gallery, chatId) {
    const existing = gallery.querySelector(":scope > .cloud-chat-gallery-more");
    if (existing) existing.remove();
    const rest = _galleryOverflow.get(gallery) || [];
    if (!rest.length) return;
    const more = document.createElement("button");
    more.type = "button";
    more.className = "cloud-chat-gallery-more";
    more.textContent = "+" + rest.length + " more";
    more.addEventListener("click", () => {
      const pending = _galleryOverflow.get(gallery) || [];
      _galleryOverflow.set(gallery, []);
      more.remove();
      for (const f of pending) placeGalleryTile(gallery, buildGalleryTile(chatId, f));
    });
    gallery.appendChild(more);
  }

  function attachGallery(bubble, chipsRow, chatId, files) {
    const images = files.filter(isGalleryImage);
    if (!images.length) return;
    let gallery = bubble.querySelector(":scope > .cloud-chat-gallery");
    if (!gallery) {
      gallery = document.createElement("div");
      gallery.className = "cloud-chat-gallery";
      bubble.insertBefore(gallery, chipsRow);
      _galleryOverflow.set(gallery, []);
    }
    const overflow = _galleryOverflow.get(gallery);
    for (const f of images) {
      if (gallery.querySelector(`[data-path="${CSS.escape(f.path)}"]`)) continue;
      if (overflow.some((o) => o.path === f.path)) continue;
      const shown = gallery.querySelectorAll(":scope > .cloud-chat-gallery-tile").length;
      if (shown < GALLERY_MAX_TILES && !overflow.length) placeGalleryTile(gallery, buildGalleryTile(chatId, f));
      else overflow.push(f);
    }
    refreshGalleryMore(gallery, chatId);
  }

  function attachFileChips(bubble, chatId, allFiles) {
    if (!bubble || !allFiles.length) return;
    const files = withoutHelperScripts(allFiles);

    let row = bubble.querySelector(":scope > .cloud-chat-file-chips");
    if (!row) {
      row = document.createElement("div");
      row.className = "cloud-chat-file-chips";
      // Sit above the message-actions row, same seam renderNextActions uses,
      // so live and reloaded bubbles agree about the tail's order.
      const actionsRow = bubble.querySelector(":scope > .msg-actions");
      if (actionsRow) bubble.insertBefore(row, actionsRow);
      else bubble.appendChild(row);
    }

    for (const f of files) {
      if (row.querySelector(`[data-path="${CSS.escape(f.path)}"]`)) continue;
      row.appendChild(buildFileChip(chatId, f));
    }
    attachGallery(bubble, row, chatId, files);
    markPreviewingChip();
  }

  if (typeof window !== "undefined") window.__agnesAttachFileChipsToBubble = attachFileChips;

  function buildFileChip(chatId, f) {
    const chip = document.createElement("div");
    chip.className = "cloud-chat-file-chip";
    chip.dataset.path = f.path;

    // A deck's name is its main action: clicking it opens the slides, the way
    // a name opens the file everywhere else. Other files keep a plain label.
    const label = document.createElement(isDeck(f) ? "button" : "span");
    label.className = "cloud-chat-file-chip-label";
    // textContent — an agent chose this filename.
    label.textContent = f.name;
    if (!isDeck(f)) label.title = f.path;
    if (isDeck(f)) {
      label.type = "button";
      label.classList.add("cloud-chat-file-chip-open");
      // The shared fast tooltip (js/components/tooltip.js), not the native one.
      label.dataset.tip = "Preview " + f.name;
      label.addEventListener("click", () => openPreview(chatId, f));
    }

    const size = document.createElement("span");
    size.className = "cloud-chat-file-chip-size";
    size.textContent = fmtSize(f.size_bytes);

    const actions = document.createElement("div");
    actions.className = "cloud-chat-file-chip-actions";

    const dl = document.createElement("a");
    dl.className = "cloud-chat-file-chip-action";
    dl.textContent = "Download";
    dl.href =
      "/api/chat/sessions/" + encodeURIComponent(chatId) +
      "/files/download?path=" + encodeURIComponent(f.path);
    dl.setAttribute("download", f.name);

    const save = document.createElement("button");
    save.type = "button";
    save.className = "cloud-chat-file-chip-action";
    save.textContent = "Save to Library";
    save.addEventListener("click", () => saveChipToLibrary(chatId, f, save));

    let preview = null;
    if (isDeck(f)) {
      preview = document.createElement("button");
      preview.type = "button";
      preview.className = "cloud-chat-file-chip-action";
      preview.textContent = "Preview";
      preview.addEventListener("click", () => openPreview(chatId, f));
    }

    if (preview) actions.appendChild(preview);
    actions.appendChild(dl);
    actions.appendChild(save);
    chip.appendChild(label);
    chip.appendChild(size);
    chip.appendChild(actions);
    return chip;
  }

  async function saveChipToLibrary(chatId, f, btn) {
    btn.disabled = true;
    btn.textContent = "Saving…";
    try {
      const res = await fetch(
        "/api/chat/sessions/" + encodeURIComponent(chatId) + "/files/save-artefact",
        {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path: f.path }),
        }
      );
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      const link = document.createElement("a");
      link.className = "cloud-chat-file-chip-action";
      link.textContent = "In Library ↗";
      link.href = data.library_url || "/library";
      link.target = "_blank";
      link.rel = "noopener";
      btn.replaceWith(link);
      showToast("Saved to your Library", "ok");
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "Save to Library";
      showToast("Could not save to Library", "error");
    }
  }

})();

(async () => {
  renderCapabilities();
  wireSuggestionButtons();
  wireCopyTranscript();
  autosizeComposer();
  // How a browser notification gets back into the conversation it is about.
  // chat.js is a module, so nothing it defines is reachable from a classic
  // script — js/chat_session_status.js falls back to a /chat?session= navigation
  // when this is absent, which is what happens on every page but this one.
  window.agnesOpenSession = (id) => openSession(id);
  // The agent selector + the "who you are talking to" identity. Not awaited: the
  // fetch behind it must never delay the composer becoming usable, and every
  // failure path leaves the plain chat exactly as it is. Called BEFORE the
  // deep-link restore below so `_agentsLoaded` is the real fetch by the time
  // the restore awaits it (an empty session's greeting is read from it) rather
  // than the resolved placeholder.
  initAgentSelect();
  _showAutoNoted();
  _syncMemoryControl();
  // #1973: a `?session=` deep link (which is also what a refresh of an open
  // conversation is) starts restoring HERE — before the sidebar fetch, before
  // the dashboard wiring — so the pre-conversation hero never shows for a
  // conversation that exists and the restore's own fetches are not queued
  // behind anything. Not awaited: the rest of boot must not wait on it either.
  if (
    document.documentElement.dataset.embedded === "pane" &&
    new URLSearchParams(window.location.search).get("agent")
  ) {
    _beginAgentLoad();
    _paintHistoryLoading();
  }
  _restoreInitialSessionEarly();
  const _embeddedAgentOpen = _openEmbeddedAgentEarly();
  // Rail pre-conversation Dashboard (no-op on topnav): greeting fix-up +
  // suggested-next-actions wiring, handed submitUserMessage/openSession so
  // every suggestion starts (or resumes) a conversation through the exact
  // same flow as a typed message.
  // `capabilities` is the same server-rendered snapshot renderCapabilities()
  // reads, passed in rather than re-parsed in the dashboard module so the page
  // has exactly one parser for that blob. The dashboard uses it to decide
  // which suggestions are honest: with no reachable tables, the four data
  // starters ("Compare revenue trends", …) would every one of them fail.
  initChatDashboard({
    submitPrompt: submitUserMessage,
    fillComposer,
    openSession,
    capabilities: readCapabilitySnapshot(),
    // The plain chat's own questions, embedded with the page. Without this
    // the first paint is the fallback set and the row visibly re-lays out
    // once the agent list lands.
    starters: (_reachFor("__default__") || {}).starters,
    // …and WHICH empty it is, when there are none. The row has to be able to
    // tell "nobody has authored a question for this data" from the five other
    // empties, and that is decided server-side.
    state: (_reachFor("__default__") || {}).state,
  });
  // Pre-seeded question (/chat?q=… — the detail pages' "Ask Agnes" links):
  // prefill the composer and focus, but never auto-send — a GET must stay
  // side-effect free (a reload would otherwise re-create sessions).
  const _actionBoot = _takeActionPreviewFromUrl();
  const _seededQ = new URLSearchParams(window.location.search).get("q");
  const _composer = $("chat-input");
  if (_seededQ && _composer && !_composer.value) {
    fillComposer(_seededQ);
  } else if (_seededQ && _composer && _linkedQuestionPending === "" && !_startsWithQuestion(_composer.value, _seededQ)) {
    fillComposer(_withLinkedQuestion(_seededQ, _composer.value));
  } else if (_composer && $("rdb-actions") && !_composerFocusRaisesKeyboard()) {
    // Dashboard empty state — the Agnes input is the page's main affordance.
    _composer.focus();
  }
  if (_seededQ && window.history && window.history.replaceState) {
    const _withoutQ = new URL(window.location.href);
    _withoutQ.searchParams.delete("q");
    window.history.replaceState(window.history.state, "", _withoutQ.pathname + _withoutQ.search + _withoutQ.hash);
  }
  // The composer is usable from here: its handlers were wired as the module
  // evaluated, and this is the last synchronous step of the bootstrap before
  // it waits on the sidebar, which the composer does not need.
  _journeyEndAfterPaint("chat_load");
  // Sidebar list — a failed fetch must not break the page: the history list
  // shows its FAILED state (never the empty one — TCRD-207/DES-153), the
  // dashboard renders its suggestions without the personalized resume row
  // (partial data), and boot continues (deep links + onboarding still work).
  let _sidebarOk = true;
  if (_embeddedAgentOpen) {
    await _embeddedAgentOpen;
    await _whenPainted();
  }
  try {
    await loadSidebar();
  } catch (_) {
    _sidebarOk = false;
    const empty = $("cloud-chat-empty-state");
    if (empty) empty.hidden = true;
    const failed = $("cloud-chat-failed-state");
    if (failed) {
      failed.hidden = false;
      const retryBtn = failed.querySelector("[data-state-retry]");
      if (retryBtn && !retryBtn._wired) {
        retryBtn._wired = true;
        retryBtn.addEventListener("click", () => loadSidebar().catch(() => {}));
      }
    }
  }
  updateDashboardSuggestions(_sidebarOk ? _sessionsCache : null);
  // The early deep-link restore ran before this cache existed — give the
  // header the conversation's real title now that it does (#1973).
  _resyncOpenSessionMeta();
  // Sidebar cache (_sessionsCache) is now populated so openSession can
  // resolve the title; fire the one-shot deep-link open. Captured BEFORE the
  // call: `_maybeOpenInitialSession` consumes `_initialSessionId` (nulls it)
  // synchronously but defers the actual `openSession` into a
  // `requestAnimationFrame` callback, so `currentChatId` below is not yet set
  // even when a session deep-link is about to open.
  const _hadInitialSession = !!_initialSessionId;
  _maybeOpenInitialSession();
  // `/chat?agent=<slug>` — the Chat button on an agent card. Spawns a session
  // running AS that agent. `/chat?artifact=<id>` — the artifact reader's
  // "Discuss with Agnes" action, seeding which artifact the conversation is
  // about (`artifact-discuss` profile). Both params are consumed here in ONE
  // `newChat` call — two separate calls would race to claim `currentChatId`
  // and spawn two sessions. When both are present the artifact wins and the
  // agent slug is dropped: the artifact-discuss profile would replace the
  // named agent's persona while keeping its id and scope, an incoherent mix
  // (a per-artifact agent is the phase-2 pin). Skipped when a session deep-link
  // already claimed the page, since that names a specific existing
  // conversation.
  if (_actionBoot && _actionBoot.conflict) {
    if (window.appToast) {
      window.appToast({ kind: "warn", msg: "This link mixes a report action with another conversation, so nothing was opened. Open the action from the report again." });
    }
  } else if (_actionBoot && !_hadInitialSession && !currentChatId) {
    _openActionPreviewChat(_actionBoot);
  }
  const _agentSlug = _takeAgentSlugFromUrl();
  const _artifactId = _takeArtifactIdFromUrl();
  // `&comment=<thread id>` — "Incorporate into a new version" on an open
  // comment: the same session, a different pre-filled (never sent) request.
  const _foldCommentId = _takeFoldCommentIdFromUrl();
  const _artifactAsk = _takeArtifactAskFromUrl();
  const _artifactVersion = _artifactId ? _takeArtifactVersionFromUrl() : null;
  if (!(currentChatId || _hadInitialSession || _artifactId || _agentSlug || _embeddedAgentOpen || _actionBoot)) _publishAgentConversation(null);
  if ((_agentSlug || _artifactId) && !currentChatId && !_hadInitialSession) {
    if (_artifactId && _artifactAsk) {
      hideCapabilities();
      const _composerGenAtStart = _composerInputGen;
      _adoptOrCreateBoundArtifactChat(_artifactId, { fresh: !!_foldCommentId, version: _artifactVersion })
        .then(({ sessionId, created }) => {
          if (sessionId && (created || _foldCommentId)) _prefillArtifactStarter(_artifactId, _foldCommentId, sessionId, _composerGenAtStart);
        })
        .catch((err) => {
          console.error("chat: could not open the conversation for this artifact", err);
          if (!handleExpiredSession(err) && window.appToast) {
            window.appToast({ kind: requestErrorTone(err.status, err.code || err.message), msg: _artifactStartMessage(err) });
          }
          showCapabilities();
          _syncAgentIdentity();
        });
    } else {
      hideCapabilities();
      const _composerGenAtStart = _composerInputGen;
      _pendingMemoryOff = false;
      (_artifactId
        ? Promise.resolve(null)
        : _agentSlug && _agentConversationsOn() && document.documentElement.dataset.embedded !== "pane"
          ? Promise.resolve({ main: true })
          : _agentsLoaded.then(() => _agentFromRef(_agentSlug)))
        .then((named) => {
          if (named && named.main) {
            _endAgentLoad();
            return openMainConversation(_agentSlug);
          }
          if (named && !named.is_default) return _openAgentConversationOrFail(_agentPostKey(named) || _agentSlug);
          _endAgentLoad();
          return newChat(_artifactId ? null : _agentSlug || null, _artifactId || null);
        })
        .then((sessionId) => { if (_artifactId && sessionId) _prefillArtifactStarter(_artifactId, _foldCommentId, sessionId, _composerGenAtStart); })
        .catch((err) => {
          console.error("chat: could not start a session for this deep link", err);
          _endAgentLoad();
          const refused = !_artifactId && _isAgentRefusal(err);
          if (!refused && !handleExpiredSession(err) && window.appToast) {
            const msg = _artifactId ? _artifactStartMessage(err) : _agentStartMessage(err);
            window.appToast({ kind: requestErrorTone(err.status, err.code || err.message), msg });
          }
          showCapabilities();
          _syncAgentIdentity();
          if (refused && !currentChatId) _setAgentRefusal(true);
        });
    }
  }
  // Chat-driven onboarding — render the journey panel and prime the greeting/
  // gap-resolver hooks. Best-effort: a failure here never blocks the chat.
  initChatOnboarding({
    renderAssistant: (md) => renderMessage({ role: "assistant", content: md }),
    appendNode: (el) => {
      const host = $("chat-messages");
      if (host) host.appendChild(el);
    },
    // The first pass drew the bubble and stopped at the takeover: the card
    // sends for real now, with ITS bubble as the echo (one bubble, one
    // tracker entry — and the one a failure marks not sent).
    resubmit: (text, el, artifacts, selection) => submitUserMessage(text, { echo: false, el: el || null, submitId: _submitIdCarrying(artifacts, selection) }),
    scrollToBottom: () => maybeScrollToBottom(),
    // Unconditionally bring the newest message into view — used as a fallback
    // when maybeScrollToBottom() no-ops (user scrolled up, or the thread was
    // hidden behind the empty-state hero). chat.js owns #chat-messages.
    scrollLastIntoView: () =>
      $("chat-messages")?.lastElementChild?.scrollIntoView({ block: "end" }),
    revealConversation: () => hideCapabilities(),
  }).catch(() => {});
})();

// ---------- Streaming render benchmark hook (opt-in, test only) --------------
// web/gates/chat-stream.spec.ts replays a fixed long answer through the live
// painter and counts what marked.parse and the DOM see (#2951). chat.js is an
// ES module, so nothing here is reachable from the page without an explicit
// export — and this one exists only when the flag was set BEFORE the module
// evaluated (Playwright's addInitScript); a production page never sets it, so
// a production page never carries the hook.
if (window.__AGNES_STREAM_BENCH__ === true) {
  window.__agnesStreamBench = Object.freeze({
    appendToken,
    renderNow: _renderStreamingMarkdown,
    reset: _resetStreamingState,
    currentBody: () => currentAssistantBody,
    renderAnswerMarkdown,
    enhanceTables,
    // web/gates/chat-journeys.spec.ts drives the journey metrics directly:
    // what reaches the wire for an ended, a cancelled and a hidden journey.
    journeys: Object.freeze({
      start: _journeyStart,
      end: _journeyEnd,
      cancel: _journeyCancel,
      tag: _journeyTag,
      retag: _journeyRetag,
      drop: _journeyDrop,
      pending: () => [..._journeys.keys()],
      flush: _journeyFlush,
    }),
  });
}
