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
//       — builds + renders the Suggested-next-actions list once chat.js
//         has the caller's session list (no second request). Pass null
//         when that fetch failed: the personalized resume row is skipped
//         and the static suggestions still render (partial data beats a
//         broken section).
//
// Every function no-ops when the Dashboard markup is absent (topnav chat,
// or an active conversation restored from a deep link) — chat.js calls
// unconditionally.

const $ = (id) => document.getElementById(id);

// Handler handed over by chat.js in initChatDashboard.
let _submitPrompt = null;
let _fillComposer = null;
// The server-rendered capability snapshot (chat.js passes it in). Null means
// "unknown", never "empty" — see buildSuggestedActions().
let _capabilities = null;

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

// ---- Guided task definitions ------------------------------------------------
//
// Conversation starters. Clicking a suggested-action item sends the task's
// `opener` as the first user message, which starts a chat where Agnes asks what
// it needs and guides the user to the goal. Suggested-next-actions rows are
// derived from these via buildSuggestedActions() below.
//
// Task shape:
//   id           stable slug
//   title        row title
//   description  relevance line (kept for the button's aria-label)
//   icon         inline SVG string
//   available    render enabled; false → disabled with the unavailable hint
//   opener       first user message that kicks off the guided conversation
//
// Openers ground Agnes in COMPANY knowledge first (catalog / metric definitions
// / memory over generic model knowledge) and ask it to say so honestly when
// something can't be found instead of inventing an answer.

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

// The four GENERIC task cards that stood here are gone: "Summarize a
// document", "Find an owner or expert", "Explain a metric or term", "Compare
// revenue trends".
//
// They were CATEGORIES, and a category cannot be answered — only narrowed —
// which is why all four of their openers began "Ask me which…". Clicking a
// suggestion produced an interview: a click, a sandbox spawn and a model turn
// to arrive at a form the reader could have skipped by typing. They were also
// identical on every deployment, so on any given instance some of them named
// data that does not exist there.
//
// What replaces them is authored per deployment and resolved server-side —
// the `example_questions` an admin wrote on each data package, filtered to the
// packages this caller can reach (`_chat_default_starters` in the router,
// embedded as `__default__`). Every one is answerable as typed, and none can
// name data the reader cannot see, because the package it came from is in
// their accessible set by construction.
//
// `TASKS` is kept as an empty list rather than deleted: `buildSuggestedActions`
// still falls through to it, and an instance where no admin has authored a
// question shows NOTHING rather than four questions it cannot answer — the
// same standard the zero-data sets below already hold.
const TASKS = [];

// ---- Zero-data starters ---------------------------------------------------
//
// Every entry in TASKS above needs company data to succeed: "Compare revenue
// trends" against an instance with no reachable tables cannot do anything but
// apologise. Offering all four anyway is the page's last dishonest offer, so
// when the caller can reach nothing these take their place.
//
// Split by what the caller can actually DO about it. An admin can connect a
// source; a member cannot, and telling them to would be a dead end — their
// route is asking whoever can. Both sets stay answerable with no data at all:
// they ask Agnes about itself and about this workspace, not about numbers.

// The openers here are what the READER appears to have typed.
//
// They were written while a card auto-sent nothing the reader could see: 45-
// to 70-word instructions addressed at the model ("I am an admin setting this
// instance up and nothing is connected yet. Walk me through… Be concrete
// about the order."). A click now sends, so that paragraph renders in the
// user's own bubble, in their own voice, telling the assistant how to behave.
// Nobody types that. The governance card was rewritten to a short human
// question for exactly this reason; the zero-state four had been left behind.
//
// Short, and the same sentence the card shows wherever the card's title is
// already a whole question — a bubble that matches the button you pressed is
// the least surprising thing the page can do.
const ADMIN_ZERO_TASKS = [
  {
    id: "zero-how-to-connect",
    title: "How do I connect our data?",
    description: "What Agnes needs from your warehouse, and in what order",
    icon: ICONS.doc,
    available: true,
    opener: "How do I connect our data, and what happens after that before my team can ask anything?",
  },
  {
    id: "zero-what-possible",
    title: "What will people be able to ask?",
    description: "What Agnes can answer once data is connected",
    icon: ICONS.chat,
    available: true,
    opener: "Once our data is connected, what will my team be able to ask you — and what will you still not be able to answer?",
  },
];

const MEMBER_ZERO_TASKS = [
  {
    id: "zero-what-is-here",
    title: "What is in this workspace?",
    description: "What exists here, and what you can reach",
    icon: ICONS.search,
    available: true,
    opener: "What is in this workspace, and what can I reach myself?",
  },
  {
    id: "zero-get-access",
    title: "How do I get access?",
    description: "Who grants it, and what to ask them for",
    icon: ICONS.person,
    available: true,
    opener: "How does access work here, and what exactly should I ask my admin for?",
  },
];

// ---- Admin starters, on an instance that HAS data -------------------------
//
// The four member starters are about the numbers; an admin's own questions are
// about who can reach them. These are the governance gaps that actually bite —
// a table in no package cannot be shared or pulled, and a package granted to
// nobody is invisible to every analyst — both of which instances discover late.
//
// Each opener tells Agnes to CHECK rather than assert, and to say so when it
// cannot: an admin acting on an invented access answer is worse served than one
// told the question needs the admin pages.
//
// Only the FIRST of these reaches the chat landing (see buildSuggestedActions):
// an admin there is a person about to ask a data question, and four governance
// chores in the page's best space told them this product is an access console.
// The rest are kept as a set because they belong together and are the obvious
// content for an admin-side surface to offer.

const ADMIN_TASKS = [
  {
    id: "admin-who-sees-what",
    title: "Who can see what?",
    description: "Which groups reach which packages, and who is in them",
    icon: ICONS.person,
    available: true,
    // The card PREFILLS this, so it has to read as something a person would
    // type. It was a 46-word instruction to the model ("Check the real state
    // rather than guessing, and tell me plainly if you cannot read some of
    // it") — fine when the card auto-sent and nobody saw it, unreadable
    // sitting in the composer. The hedges went with it: telling the reader, in
    // their own words, that the assistant invents things unless nagged is an
    // expensive thing to put in their input box.
    opener: "Which groups can reach which data packages, and how many people are in each?",
  },
  {
    id: "admin-unreachable",
    title: "What can nobody reach?",
    description: "Tables in no package, and packages granted to no group",
    icon: ICONS.search,
    available: true,
    opener:
      "Find the things nobody can reach in this instance: registered tables that are in no data "
      + "package, and packages that are granted to no group. Both are invisible to analysts. List "
      + "what you find and say which fix each one needs — and if you cannot check, say so.",
  },
  {
    id: "admin-definitions",
    title: "What are we missing definitions for?",
    description: "Metrics people will ask about that have no canonical answer",
    icon: ICONS.chart,
    available: true,
    opener:
      "Look at what data is registered here and tell me which important metrics have no canonical "
      + "definition in the catalog yet — the ones where two people would compute a different "
      + "number. Do not invent definitions; just tell me where the gaps are.",
  },
  {
    id: "admin-try-as-analyst",
    title: "What would an analyst see?",
    description: "The same workspace from a member's side",
    icon: ICONS.compare,
    available: true,
    opener:
      "Describe what someone on my team with ordinary (non-admin) access would find in this "
      + "workspace right now — what they could ask about, and what they would hit a wall on. Base "
      + "it on the real grants, not on what is theoretically installed.",
  },
];

// ---- Suggested next actions — the personalization boundary -----------------
//
// TODO(personalization): replace buildSuggestedActions() with a backend
// recommendation source (e.g. GET /api/me/suggested-actions) that ranks
// actions from the caller's Stack (knowledge sources, skills) and accessible
// company context. The renderer only consumes the typed shape — swapping the
// source requires no UI change.
//
// Today it is the fixed set of guided-task defaults (honest capability
// statements, NOT presented as AI-generated recommendations).
//
// Suggested-action shape (what the renderer reads):
//   id           stable slug
//   kind         "task" (dialog-backed prompt)
//   title        card title
//   reason       short description (muted, under the title)
//   icon         inline SVG string
//   priority     ascending sort rank
//   available    false → disabled card with an unavailable hint
//   task         the TASKS entry to run

/** Named subset of a task list, in the order asked for. Missing ids are
 *  dropped rather than throwing: a set that has lost an entry should offer
 *  three questions, not none. */
function _pickTasks(list, ids) {
  return ids.map((id) => list.find((t) => t.id === id)).filter(Boolean);
}

/** Build the caller's suggested-action list — the four guided
 *  conversation-starter cards. `sessions` is accepted for signature
 *  compatibility with chat.js but no longer consumed: the dashboard row is a
 *  fixed set of guided tasks, and resuming a past conversation lives in the
 *  rail's Chats history, so there is no per-session "resume" card here. */
function buildSuggestedActions(_sessions) {
  // With no reachable tables the data starters cannot succeed, so the honest
  // set depends on who is looking. `_capabilities` is null when the snapshot
  // was absent or unparseable — that is not evidence of an empty instance, so
  // it falls through to the normal set rather than accusing a working
  // workspace of being empty.
  const total = _capabilities ? (_capabilities.tables_total || 0) : null;
  const isAdmin = !!(_capabilities && _capabilities.is_admin);
  let tasks;
  if (total === 0) {
    // Nothing reachable: the data starters can only apologise. Split by what
    // the caller can act on — an admin can connect a source, a member cannot.
    tasks = isAdmin ? ADMIN_ZERO_TASKS : MEMBER_ZERO_TASKS;
  } else if (isAdmin) {
    // Data exists, but nothing authored reached us — see the note on TASKS.
    // An admin still has one question that needs no authoring and is always
    // answerable: which groups reach which packages. A table in no package is
    // invisible to every analyst, and instances discover that late.
    //
    // Four governance chores used to stand here, on the landing page of a
    // data-analysis product, under a heading saying "Ask Agnes anything". One
    // is a useful specialism; four made the page contradict itself about what
    // Agnes is for, to the reader who runs the internal demo.
    tasks = _pickTasks(ADMIN_TASKS, ["admin-who-sees-what"]);
  } else {
    // A member with no authored questions gets NOTHING rather than a generic
    // set — `TASKS` is empty by design. Four questions this deployment cannot
    // answer are worse than an empty slot.
    tasks = TASKS;
  }
  return tasks.map((task, i) => ({
    id: task.id,
    kind: "task",
    task,
    title: task.title,
    reason: task.description,
    icon: task.icon,
    priority: 10 + i,
    available: task.available,
  }));
}

// ---- Suggested next actions — renderer --------------------------------------

/** The blanks an author left in a starter — every one of them, in order.
 *
 *  Returns `{text, spans}` with the braces stripped and each span the range
 *  the blank now occupies in `text`, or `null` when there are none.
 *
 *  The pattern is `[^{}]+` between literal braces, and that is load-bearing
 *  twice over. It cannot backtrack: the earlier `\s*([^}]+?)\s*` had two
 *  quantifiers competing for the same whitespace, so a question containing
 *  `{{` with no closing braces — a pasted multi-line draft is the realistic
 *  route — took 1.2s at 2 000 trailing spaces and 76s at 8 000. Every reader
 *  of that instance would have had the landing page freeze, because this runs
 *  twice per card on render. Excluding `{` as well as `}` also makes
 *  `{{{a}}}` and `{{a{b}}` parse as the malformed text they are instead of
 *  silently eating a brace.
 *
 *  ALL of them, not just the first: "Compare {{metric}} in {{period}}"
 *  rendered as "Compare metric in {{period}}", leaking the very authoring
 *  syntax the marking exists to hide. */
export function resolvePlaceholders(raw) {
  const src = raw || "";
  const re = /\{\{([^{}]+)\}\}/g;
  let out = "";
  let last = 0;
  const spans = [];
  let m;
  while ((m = re.exec(src)) !== null) {
    const hint = m[1].trim();
    if (!hint) continue; // `{{   }}` names nothing — leave it as written
    out += src.slice(last, m.index);
    spans.push([out.length, out.length + hint.length]);
    out += hint;
    last = m.index + m[0].length;
  }
  if (!spans.length) return null;
  return { text: out + src.slice(last), spans };
}

function _runAction(action) {
  if (!action.available) return;
  // SEND, unless the question has a blank in it.
  //
  // These prefilled for a release, on the argument that a starter should be a
  // first draft the reader can edit. In practice it made every suggestion a
  // two-step: click, then look back up at the composer, then find the send
  // button — for a question that was already complete and already answerable.
  // The reader had asked for that question by clicking it. Making them
  // confirm it twice is not consent, it is friction.
  //
  // The exception is a question the author left a blank in — "…in
  // {{period}}" — where sending would ask a question nobody wrote. Those
  // prefill with the blank selected, so the next keystroke replaces it. That
  // is the only case, it is declared in the content rather than inferred
  // here, and every plain question is unaffected.
  const text = action.prompt || action.task?.opener;
  if (!text) return;

  const slot = action.kind === "prompt" ? resolvePlaceholders(text) : null;
  if (slot) {
    // The first blank is where the cursor goes; the rest stay marked in the
    // card and visible in the composer for the reader to work through.
    if (_fillComposer) _fillComposer(slot.text, { select: slot.spans[0] });
    else if (_submitPrompt) _submitPrompt(slot.text);
    return;
  }
  if (_submitPrompt) _submitPrompt(text);
  else if (_fillComposer) _fillComposer(text); // no submit wired — old behaviour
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
  // `--prompt` for an agent's own starter: the question IS the card, where a
  // guided task is a short title over a separate line saying what it does. The
  // two need different type rules (see chat_dashboard.css) — a task title is
  // three words and may ellipsize, a question that ellipsizes cannot be read.
  btn.className = action.kind === "prompt" ? "rdb-action rdb-action--prompt" : "rdb-action";
  btn.dataset.action = action.id;
  btn.disabled = !action.available;
  const slotCount = ((action.kind === "prompt" && resolvePlaceholders(action.title)) || { spans: [] }).spans.length;
  const spoken = action.kind === "prompt" ? (resolvePlaceholders(action.title) || {}).text || action.title : action.title;
  btn.setAttribute(
    "aria-label",
    action.available
      ? (spoken === action.title ? spoken : `${spoken} — fill in the highlighted ${slotCount === 1 ? "word" : "words"} before sending`)
      : `${spoken} — not available on this instance`,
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
  // A declared blank is shown as a BLANK, never as `{{quarter}}`. Template
  // syntax on the face of a card is authoring machinery leaking into the
  // product, and the reader cannot be expected to know that braces are the
  // one thing on this page that will not send when clicked. Marked instead —
  // the word, underlined — so the card looks like the sentence it will put in
  // the composer, and looks different from the three that just send.
  const slot = action.kind === "prompt" ? resolvePlaceholders(action.title) : null;
  if (slot) {
    let at = 0;
    for (const [from, to] of slot.spans) {
      if (from > at) title.append(document.createTextNode(slot.text.slice(at, from)));
      const blank = document.createElement("span");
      blank.className = "rdb-action-blank";
      blank.textContent = slot.text.slice(from, to);
      title.append(blank);
      at = to;
    }
    if (at < slot.text.length) title.append(document.createTextNode(slot.text.slice(at)));
  } else {
    title.textContent = action.title;
  }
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

/** Render the Suggested-next-actions card row. Idempotent — safe to call on
 *  init and again from chat.js. `sessions` is unused (kept for the chat.js
 *  call signature).
 *
 *  `agentStarters` is the selected agent's OWN questions — the
 *  `example_questions` of the data packages in its scope, resolved server-side
 *  (see `_chat_agent_reach`). When there are any they replace the
 *  deployment-wide task set, which is the whole reason the landing used to
 *  withhold suggestions from a named agent: that set is computed from what the
 *  INSTANCE holds and offered to everyone, so under an agent's name it read as
 *  the agent's own with nothing behind it. These are admin-authored, per
 *  package, and in scope by construction.
 *
 *  An agent with no named scope passes none and falls back to the generic set,
 *  which is the honest answer for it — it reaches whatever its owner does. */
let _lastStarters = null;
let _lastNamed = false;

export function updateDashboardSuggestions(sessions, agentStarters, opts) {
  // STICKY. Two other callers repaint this row without knowing anything about
  // agents — `initChatDashboard` on boot and chat.js once the sidebar loads —
  // and either one landing after the hero resolved would wipe the selected
  // agent's questions back to the generic set. Passing `undefined` means "keep
  // whatever is current"; passing an explicit array (including `[]`) sets it.
  if (agentStarters === undefined) agentStarters = _lastStarters;
  else _lastStarters = agentStarters;
  // Whether a NAMED agent is selected, sticky alongside the starters for the
  // same reason. Not derivable from the starters: an agent whose data cannot
  // be read, an agent nobody finished, and the plain chat on a bare instance
  // all arrive here as an empty array, and only the last of them may fall
  // back to the instance-wide task set.
  if (opts && "named" in opts) _lastNamed = !!opts.named;
  const section = $("rdb-actions");
  const list = $("rdb-actions-list");
  if (!section || !list) return; // topnav, or dashboard markup not on this page
  const loading = $("rdb-actions-loading");
  if (loading) loading.hidden = true;

  // P1. An agent's starters used to win outright, which walked straight past
  // the `total === 0` guard inside buildSuggestedActions — so an instance with
  // nothing connected rendered "Nothing is connected yet" directly above four
  // confident questions about revenue. `tables_total` is RBAC-filtered per
  // caller, so this catches the case the server-side readiness gate cannot
  // see: data exists, but not for THIS reader.
  const reachable = _capabilities ? (_capabilities.tables_total || 0) : null;
  const useAgentStarters = !!(agentStarters && agentStarters.length) && reachable !== 0;

  // A NAMED agent with nothing to offer offers nothing. The fallback below
  // belongs to the plain chat alone: under an agent's name it produced the
  // admin governance card "Who can see what?" for an agent that has nothing
  // to do with access control — the page answering a question about this
  // agent with a task belonging to the instance. The reach line above
  // already says why the list is empty, and it can be specific about this
  // agent in a way a generic card cannot.
  const namedWithNothing = _lastNamed && !useAgentStarters && reachable !== 0;

  const actions = namedWithNothing
    ? []
    : useAgentStarters
    ? agentStarters.map((q, i) => ({
        id: `agent-starter-${i}`,
        kind: "prompt",
        title: q,
        // No `reason`: the question IS the whole content here, where a guided
        // task has a title and a separate line saying what it does. Padding it
        // with a derived subtitle would be inventing copy.
        reason: "",
        icon: ICONS.chat,
        priority: 10 + i,
        available: true,
        prompt: q,
      }))
    : buildSuggestedActions(sessions);

  list.innerHTML = "";
  for (const action of actions) list.appendChild(_renderActionCard(action));
  // Nothing to suggest collapses the whole section rather than swapping in a
  // panel that announces the absence. The hero's reach line says why.
  section.hidden = actions.length === 0;
}

// ---- init ---------------------------------------------------------------------

/** Wire the Dashboard empty state. No-ops when its markup is absent
 *  (topnav chat). ``submitPrompt`` is chat.js's submitUserMessage. Renders the
 *  guided-action cards immediately so they paint with the page (no loading
 *  flash); chat.js may call updateDashboardSuggestions() again — it's
 *  idempotent. `openSession` is accepted for call-site compatibility. */
export function initChatDashboard({ submitPrompt, fillComposer, capabilities, starters }) {
  if (!$("rdb-actions")) return;
  _submitPrompt = submitPrompt;
  _fillComposer = fillComposer || null;
  _capabilities = capabilities || null;
  fixGreeting();
  // Seed from the embedded default set, not from nothing.
  //
  // This painted `buildSuggestedActions()` first — one governance card for an
  // admin, none for a member — and swapped to the four real questions once
  // /api/v1/agents resolved. On localhost that is 12ms; on a deployment it is
  // a network round trip, and the reader watches the block under the composer
  // jump from one card to four. The right answer is already in the DOM when
  // the page arrives, so there is nothing to wait for.
  updateDashboardSuggestions(null, starters || undefined, starters ? { named: false } : undefined);
}
