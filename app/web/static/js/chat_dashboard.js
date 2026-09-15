// chat_dashboard.js — the rail pre-conversation Dashboard behavior.
//
// The rail layout's /chat empty state IS the Dashboard: one hero (greeting,
// Knowledge Layer banner, the real composer, Stack context line) and one
// "Suggested next actions" list below it — markup in chat.html's rail
// blocks, styles in css/chat_dashboard.css. This module owns the
// Dashboard-specific behavior and is driven by chat.js, which passes in
// the pieces of the one true chat lifecycle:
//
//   initChatDashboard({ submitPrompt, openSession })
//       — greeting fix-up + handler wiring. submitPrompt is chat.js's
//         submitUserMessage; openSession its in-place session opener.
//         Guided actions submit through them directly, so every suggestion
//         starts (or resumes) a conversation through the exact same flow
//         as a typed message. No navigation, no handoff, no second
//         composer.
//
//   updateDashboardSuggestions(sessions)
//       — fetches and renders the Suggested-next-actions list from
//         GET /api/chat/suggestions (spec §5.4; app/chat/suggestions.py
//         owns the selection now — this module only renders the wire
//         shape it returns). `sessions` is accepted for call-site
//         compatibility with chat.js but not consumed: the row is the
//         caller's server-selected starter set, not a personalized
//         resume list.
//
// Every function no-ops when the Dashboard markup is absent (topnav chat,
// or an active conversation restored from a deep link) — chat.js calls
// unconditionally.

const $ = (id) => document.getElementById(id);

// Handler handed over by chat.js in initChatDashboard.
let _submitPrompt = null;

// ---- Greeting -------------------------------------------------------------
// The server renders the salutation from ITS clock; re-derive from the
// browser clock so users in another timezone see the right time of day.
function fixGreeting() {
  const el = $("rdb-greeting-tod");
  if (!el) return;
  const h = new Date().getHours();
  const evening = h < 5 || h >= 18;
  el.textContent = h >= 5 && h < 12 ? "Good morning" : h >= 12 && h < 18 ? "Good afternoon" : "Good evening";
  // The sun/moon glyph rides the same correction — both are in the DOM and
  // `data-tod` shows one (see `.cld-greet` in style-custom.css), so the words
  // and the picture can never disagree about what time it is.
  const greet = el.closest("[data-tod]");
  if (greet) greet.setAttribute("data-tod", evening ? "night" : "day");
}

// ---- Suggested next actions -------------------------------------------------
//
// The selection used to be a fixed client-side task model, picked by
// `_capabilities.tables_total` / `.is_admin` (see app/chat/suggestions.py's
// module docstring for the full rule this module used to implement and now
// only renders). It moved server-side behind GET /api/chat/suggestions —
// this module's job is fetching that endpoint and rendering what comes
// back, nothing else.
//
// Wire shape: {"items": [{"id", "label", "icon", "action": {"kind", "text"},
// "sources": [...]}]}. `icon` is one of app/chat/suggestions.py's
// ICON_KEYS — a semantic NAME, not markup, so each client (this page, the
// desktop) draws its own icon from the same name.

const ICONS = {
  doc: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M6 3h8l4 4v14H6V3Z" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M14 3v4h4M9 12h6M9 16h6" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  person:
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="8" r="3.5" stroke="currentColor" stroke-width="1.7"/><path d="M5 20c1.2-3.2 3.8-4.8 7-4.8s5.8 1.6 7 4.8" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  chart:
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M4 19h16" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><path d="m5 14 4-4 3.5 3L18 7" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  compare:
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="3" y="5" width="7.5" height="14" rx="1.5" stroke="currentColor" stroke-width="1.7"/><rect x="13.5" y="5" width="7.5" height="14" rx="1.5" stroke="currentColor" stroke-width="1.7"/></svg>',
  calendar:
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="4" y="5" width="16" height="15" rx="2" stroke="currentColor" stroke-width="1.7"/><path d="M4 9.5h16M8 3v4M16 3v4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M21 12a8 8 0 0 1-8 8H4l1.6-3.2A8 8 0 1 1 21 12Z" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>',
  bars: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M4 20h16" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><rect x="5.5" y="11" width="3.4" height="6" rx="1" stroke="currentColor" stroke-width="1.6"/><rect x="10.8" y="7" width="3.4" height="10" rx="1" stroke="currentColor" stroke-width="1.6"/><rect x="16.1" y="13" width="3.4" height="4" rx="1" stroke="currentColor" stroke-width="1.6"/></svg>',
  search:
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="11" cy="11" r="6" stroke="currentColor" stroke-width="1.7"/><path d="m20 20-3.4-3.4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  x: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
};

/** One server item -> the shape `_renderActionCard` reads. Every server
 *  item is always clickable (the endpoint only ever returns the caller's
 *  own honest set — there is no "unavailable" item on the wire), so
 *  `available` is always true here; `reason` has no server-side
 *  equivalent (the endpoint carries no description field) and stays
 *  empty — it is DOM-only and hidden in CSS regardless (see
 *  `.rdb-action-reason` in chat_dashboard.css). */
function _actionFromItem(item, i) {
  return {
    id: item.id,
    kind: "task",
    task: { opener: item.action?.text || "" },
    title: item.label,
    reason: "",
    icon: ICONS[item.icon] || "",
    priority: 10 + i,
    available: true,
  };
}

// ---- Suggested next actions — renderer --------------------------------------

function _runAction(action) {
  if (!action.available) return;
  if (action.kind === "task" && _submitPrompt && action.task?.opener) {
    // Start the conversation: send the opener as the first user message, and
    // Agnes replies asking what it needs / what to do next to reach the goal.
    _submitPrompt(action.task.opener);
  }
}

/** One guided-task row: pale-mint icon tile + bold title, centred under the
 *  composer. The whole row is the button.
 *
 *  It used to carry a trailing "Start →" as well, which was the row saying
 *  twice what it does: four rows under an input, each already a button, do not
 *  need a per-row verb — and the four repeated CTAs pulled the eye down the
 *  right margin, away from the titles that actually differ. */
function _renderActionCard(action) {
  const li = document.createElement("li");
  li.className = "rdb-action-card";

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "rdb-action";
  btn.dataset.action = action.id;
  btn.disabled = !action.available;
  btn.setAttribute(
    "aria-label",
    `${action.title} — ${action.available ? action.reason : "not available on this instance"}`,
  );

  const icon = document.createElement("span");
  icon.className = "rdb-action-icon";
  icon.setAttribute("aria-hidden", "true");
  icon.innerHTML = action.icon;

  // Title + description stacked; the description is DOM-only (hidden in CSS,
  // read by the button's aria-label).
  const txt = document.createElement("span");
  txt.className = "rdb-action-txt";
  const title = document.createElement("span");
  title.className = "rdb-action-title";
  title.textContent = action.title;
  const reason = document.createElement("span");
  reason.className = "rdb-action-reason";
  reason.textContent = action.available ? action.reason : "Not available on this instance";
  txt.append(title, reason);

  btn.append(icon, txt);

  if (action.available) {
    btn.addEventListener("click", () => _runAction(action));
  }
  li.appendChild(btn);
  return li;
}

/** Fetch + render the Suggested-next-actions card row. Idempotent — safe to
 *  call on init and again from chat.js. `sessions` is unused (kept for the
 *  chat.js call signature); the row is the server's own selection.
 *
 *  Three states, matching the markup in chat.html's #rdb-actions section:
 *    - items      -> #rdb-actions-list populated, #rdb-actions-empty and
 *                    #rdb-actions-failed both hidden.
 *    - empty      -> the server returned zero items (should not happen in
 *                    practice — every branch of build_suggestions returns
 *                    at least one — but the empty state is honest if it
 *                    ever does): #rdb-actions-empty shown.
 *    - failed     -> the fetch itself failed (network error, non-2xx, bad
 *                    JSON): #rdb-actions-failed shown, with a retry button.
 *                    This is NEVER collapsed into the empty state — "no
 *                    suggestions" and "couldn't ask the server" are
 *                    different facts and read very differently to a user
 *                    staring at an empty composer.
 */
export async function updateDashboardSuggestions(_sessions) {
  const section = $("rdb-actions");
  const list = $("rdb-actions-list");
  if (!section || !list) return; // topnav, or dashboard markup not on this page
  const loading = $("rdb-actions-loading");
  const empty = $("rdb-actions-empty");
  const failed = $("rdb-actions-failed");

  if (loading) loading.hidden = false;
  if (empty) empty.hidden = true;
  if (failed) failed.hidden = true;
  list.innerHTML = "";

  let items;
  try {
    const resp = await fetch("/api/chat/suggestions");
    if (!resp.ok) throw new Error(`GET /api/chat/suggestions -> ${resp.status}`);
    const body = await resp.json();
    items = Array.isArray(body?.items) ? body.items : [];
  } catch (err) {
    console.warn("chat suggestions fetch failed", err);
    if (loading) loading.hidden = true;
    if (failed) failed.hidden = false;
    return;
  }

  if (loading) loading.hidden = true;
  const actions = items.map((item, i) => _actionFromItem(item, i));
  if (empty) empty.hidden = actions.length > 0;
  for (const action of actions) list.appendChild(_renderActionCard(action));
}

// ---- init ---------------------------------------------------------------------

/** Wire the Dashboard empty state. No-ops when its markup is absent
 *  (topnav chat). ``submitPrompt`` is chat.js's submitUserMessage.
 *  ``capabilities`` is accepted for call-site compatibility with chat.js
 *  (which still reads the embedded snapshot for the capability panel
 *  elsewhere on the page) but is no longer read here — the suggestion
 *  selection it used to drive lives server-side now
 *  (GET /api/chat/suggestions, app/chat/suggestions.py). Kicks off the
 *  suggestions fetch (not awaited: boot must not wait on it) and wires the
 *  failed-state retry button once. `openSession` is accepted for call-site
 *  compatibility. */
export function initChatDashboard({ submitPrompt }) {
  if (!$("rdb-actions")) return;
  _submitPrompt = submitPrompt;
  fixGreeting();
  const retry = $("rdb-actions-retry");
  if (retry && !retry.dataset.wired) {
    retry.dataset.wired = "1";
    retry.addEventListener("click", () => updateDashboardSuggestions(null));
  }
  updateDashboardSuggestions(null);
}
