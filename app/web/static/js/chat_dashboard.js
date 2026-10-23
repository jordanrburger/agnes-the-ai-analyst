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

// The instance's configurable product brand — see chat_errors.js's own
// `BRAND` for the mechanism (a window global chat.html sets before either
// module's import graph runs). Reused here rather than re-read, so a
// white-labeled deployment's own name shows up in the Dashboard's static
// suggestion copy too, not just the transcript.
import { BRAND } from "./chat_errors.js";

const $ = (id) => document.getElementById(id);

// Handler handed over by chat.js in initChatDashboard.
let _submitPrompt = null;
let _fillComposer = null;
// The server-rendered capability snapshot (chat.js passes it in). Null means
// "unknown", never "empty" — the distinction every render path branches on.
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
// server-resolved now (`_chat_agent_reach`) and arrive already filtered; the
// client-side builder these fed is gone, because only the server can see
// grants, readiness and the tool floor.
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

// Only the glyphs something renders. `chart`, `compare`, `calendar`, `bars`
// and `x` went with the card sets that used them — the four generic
// categories and the four admin governance questions.
const ICONS = {
  doc: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M6 3h8l4 4v14H6V3Z" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/><path d="M14 3v4h4M9 12h6M9 16h6" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  person:
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="8" r="3.5" stroke="currentColor" stroke-width="1.7"/><path d="M5 20c1.2-3.2 3.8-4.8 7-4.8s5.8 1.6 7 4.8" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M21 12a8 8 0 0 1-8 8H4l1.6-3.2A8 8 0 1 1 21 12Z" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/></svg>',
  search:
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="11" cy="11" r="6" stroke="currentColor" stroke-width="1.7"/><path d="m20 20-3.4-3.4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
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
// packages this caller can reach and gated on the capability the question
// needs (`_chat_default_starters` / `_chat_agent_reach` in the router,
// embedded per agent). Every one is answerable as typed, and none can name
// data the reader cannot see, because the package it came from is in their
// accessible set by construction.
//
// NOTHING is defined client-side any more except the two sets below, which are
// questions about the PRODUCT rather than about data — the only kind that
// survives on an instance with no data at all. There is no generic fallback:
// an instance where no admin has authored a question shows no suggestions,
// which is the whole standard this row is held to.

// ---- Zero-data starters ---------------------------------------------------
//
// Every data question needs data: "Compare revenue trends" against an
// instance with no reachable tables cannot do anything but apologise. When the
// caller can reach nothing, these take their place.
//
// Split by what the caller can actually DO about it. An admin can connect a
// source; nobody else can — connecting a source, registering a table and
// creating a data package are all `require_admin` — and telling them to would
// be a dead end. Their route is asking whoever can.
//
// Both sets stay answerable with NO data and with only the instance-wide tool
// floor: they ask Agnes about itself and about this workspace, which
// `documentation_api`, `catalog`, `collections_list`, `stack_browse` and
// `effective_access` all serve, and every one of those is in
// `FOUNDATION_TOOL_NAMES`. That is the same offer rule the authored questions
// pass — a suggestion is only shown when the selected agent could complete it
// — applied to the one case where the content is not authored.

// The openers here are what the READER appears to have typed.
//
// They were written while a card auto-sent nothing the reader could see: 45-
// to 70-word instructions addressed at the model ("I am an admin setting this
// instance up and nothing is connected yet. Walk me through… Be concrete
// about the order."). A click now sends, so that paragraph renders in the
// user's own bubble, in their own voice, telling the assistant how to behave.
// Nobody types that.
//
// Short, and the same sentence the card shows wherever the card's title is
// already a whole question — a bubble that matches the button you pressed is
// the least surprising thing the page can do.
const ADMIN_ZERO_TASKS = [
  {
    id: "zero-how-to-connect",
    title: "How do I connect our data?",
    description: `What ${BRAND} needs, and in what order`,
    icon: ICONS.doc,
    available: true,
    opener: "How do I connect our data, and what happens after that before my team can ask anything?",
  },
  {
    id: "zero-what-possible",
    title: "What will people be able to ask?",
    description: `What ${BRAND} can answer once data is connected`,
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

// The four ADMIN GOVERNANCE cards that stood here are gone, including the one
// that still reached the landing ("Who can see what? — Which groups can reach
// which data packages, and how many people are in each?").
//
// Not because it was off-topic — it was, on the landing page of a
// data-analysis product, but that was survivable. Because **no tool can answer
// it.** The instance-wide tool floor (`FOUNDATION_TOOL_NAMES`) carries
// `effective_access`, which reports the CALLER's own visibility and whose own
// docstring says the admin variant — auditing someone else's grant graph — is
// deliberately not exposed to an agent. There is no groups-to-packages read on
// the agent surface at all. So the one suggestion an admin was reliably
// offered could only be answered by inventing the answer or by refusing, and
// a page that offers a question its own agent must refuse is worse than a page
// that offers nothing. The three unreferenced siblings went with it ("What can
// nobody reach?", "What are we missing definitions for?", "What would an
// analyst see?") — same problem, and they had no caller.
//
// That answer belongs at /admin/access, which the rail already carries.
//
// A tool that CAN answer it arrived later — `admin_access_picture`
// (app/api/mcp/foundation_tools.py) folds packages -> granted groups ->
// member counts plus what nobody can reach — so these are no longer
// unanswerable, and for one round they were offered again. They came back out.
// Answerable was never the whole test: this is the landing page of a
// data-analysis product, and a governance chore is not what the first screen
// should be asking on behalf of a reader who came to ask about their business.
// Anyone who wants the access picture can type the question, and the tool
// answers it.
//
// The state that used to hold them — readable data with no authored question
// behind it — is filled by questions derived from the canonical METRIC
// definitions instead (`_chat_metric_questions` in router.py): specific,
// about the reader's own numbers, and answerable by running the definition's
// own SQL.

// ---- Suggested next actions — the shape the renderer reads ----------------
//
// Two kinds reach the renderer and they are not interchangeable:
//
//   kind: "prompt"  an AUTHORED question, resolved and gated server-side. The
//                   question is the whole card; `source` names the governed
//                   set it came from.
//   kind: "task"    one of the two zero-data product questions above. A short
//                   title over a line saying what it does.
//
//   id           stable slug
//   title        the question, or the task's title
//   reason       relevance line (muted, under the title)
//   source       {kind, name} — provenance, prompts only
//   icon         inline SVG string
//   available    false → disabled card with an unavailable hint
//   task         the zero-data entry to run, tasks only
//
// There is no client-side ranking, no generation and no fallback set. What is
// offerable was decided by the router, which is the only side that can see
// grants, readiness and the tool floor.

/** The product questions for a caller who can reach no data at all.
 *
 *  The ONLY client-side content left, and the only kind that survives with no
 *  data: they ask about Agnes and about this workspace. Split by what the
 *  reader can act on — see the note on the two sets. */
function zeroInstanceActions(isAdmin) {
  return (isAdmin ? ADMIN_ZERO_TASKS : MEMBER_ZERO_TASKS).map((task) => ({
    id: task.id,
    kind: "task",
    task,
    title: task.title,
    reason: task.description,
    icon: task.icon,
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
  // A card with nothing behind it cannot happen from the server's own
  // starters (a blank question never reaches the block) but CAN from a
  // malformed embed, and returning here silently is a button that does
  // nothing when pressed — the exact failure this screen is not allowed to
  // have. Say so, where the click was.
  if (!text) {
    showSuggestionFailure("That suggestion is missing its question. Type what you need instead.");
    return;
  }

  const slot = action.kind === "prompt" ? resolvePlaceholders(text) : null;
  if (slot) {
    // The first blank is where the cursor goes; the rest stay marked in the
    // card and visible in the composer for the reader to work through.
    if (_fillComposer) _fillComposer(slot.text, { select: slot.spans[0] });
    else if (_submitPrompt) _submitPrompt(slot.text);
    else showSuggestionFailure("The composer isn't ready yet. Reload the page and try again.");
    return;
  }
  if (_submitPrompt) _submitPrompt(text);
  else if (_fillComposer) _fillComposer(text); // no submit wired — old behaviour
  // Neither handler wired means chat.js never finished booting. The reader
  // pressed a button; something has to answer.
  else showSuggestionFailure("The chat isn't ready yet. Reload the page and try again.");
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
  // The relevance line rides along. It is VISIBLE now — provenance under a
  // question, what it does under a task — and a label built from the title
  // alone reopens exactly the sighted/announced split that making the line
  // visible was meant to close (see chat_dashboard.css).
  const said = action.reason ? `${spoken} — ${action.reason}` : spoken;
  btn.setAttribute(
    "aria-label",
    action.available
      ? (spoken === action.title
          ? said
          : `${said} — fill in the highlighted ${slotCount === 1 ? "word" : "words"} before sending`)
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

/** The deliberate EMPTY. One quiet line where the cards would be, for the one
 *  state the reach line above cannot explain.
 *
 *  Every other empty has a cause the hero already states — nothing connected,
 *  nothing shared with you, this agent has no data, its data cannot be read,
 *  your grant on it is gone — and repeating it here would be the page saying
 *  one thing twice. `unauthored` is the exception: reach is fine, the reader
 *  can see the package names, and the absence of questions under them is
 *  otherwise indistinguishable from a row that never finished loading.
 *
 *  No call to action, for anybody — for now, and no longer for the original
 *  reason. `example_questions` had no authoring surface at all when this was
 *  written (`PATCH /api/data-packages/{id}` was the only writer), so a button
 *  would have landed an admin on a page that could not do the thing it
 *  promised. There IS one now: "Questions to suggest" in the package drawer.
 *  Whether an admin should be offered it from HERE is a content decision, not
 *  a technical block — this row has no audience to branch on, and the hero
 *  above it is already the page's one call to action. Left as a statement
 *  until that is decided, rather than grown a second CTA by default. */
function _renderSuggestionNote(list, state) {
  if (state !== "unauthored") return false;
  const li = document.createElement("li");
  li.className = "rdb-action-note";
  // No "yet", still — but for the reader now, not for the schema. Most people
  // seeing this line cannot author a question for this data, and "yet"
  // promises them somebody else's action. (It used to say there was no door at
  // all; there is one now, in the package drawer.)
  li.textContent = "No suggested questions for this data.";
  list.appendChild(li);
  return true;
}

/** A clicked suggestion, or a send, that could not start. The composer's own
 *  failures show in the status pill at the top of the surface; a suggestion's
 *  cannot, because the reader is looking at the bottom of a 700px column and
 *  the pill is off in the opposite corner. So the failure lands where the
 *  click did.
 *
 *  Never a silent return: every path out of `_runAction` that does not start a
 *  turn comes through here.
 *
 *  `opts.tone` is "error" (the default, and what this box has always been) or
 *  "warn". The distinction is chat_errors.js's, and it is the reader's rather
 *  than the protocol's: red means "broken, and not yours to fix". A refusal
 *  the reader can clear themselves — the per-user conversation cap is the one
 *  that prompted this — is not that, and arriving in the same red as a crashed
 *  runner is what taught readers to distrust the product over things it
 *  handled correctly.
 *
 *  `opts.items` are short strings listed under the sentence. The cap refusal
 *  uses them to NAME the conversations holding the slots: "wait for one, or
 *  delete it" is only actionable if the reader knows which ones are counted
 *  — and by the time this fires, every one named is genuinely running
 *  (TEAG-214 / #2833 stopped a finished or awaiting-answer conversation from
 *  holding a slot at all), so there is no "look the same but aren't" case
 *  left, and deleting a named one no longer throws away an answer already
 *  delivered. */
export function showSuggestionFailure(message, onRetry, opts) {
  const section = $("rdb-actions");
  const list = $("rdb-actions-list");
  if (!section || !list) return;
  section.hidden = false;
  let box = $("rdb-actions-failure");
  if (!box) {
    box = document.createElement("div");
    box.id = "rdb-actions-failure";
    box.className = "rdb-actions-failure";
    box.setAttribute("role", "alert");
    section.appendChild(box);
  }
  box.textContent = "";
  box.classList.toggle("is-warn", !!(opts && opts.tone === "warn"));
  const text = document.createElement("span");
  text.className = "rdb-actions-failure-text";
  text.textContent = message;
  box.append(text);
  const items = (opts && opts.items) || [];
  if (items.length) {
    const ul = document.createElement("ul");
    ul.className = "rdb-actions-failure-list";
    for (const item of items) {
      const li = document.createElement("li");
      // User-authored conversation titles — textContent, never innerHTML.
      li.textContent = item;
      ul.append(li);
    }
    box.append(ul);
  }
  if (onRetry) {
    const again = document.createElement("button");
    again.type = "button";
    again.className = "rdb-actions-failure-retry";
    again.textContent = "Try again";
    again.addEventListener("click", () => {
      _clearSuggestionFailure();
      onRetry();
    });
    box.append(again);
  }
  box.hidden = false;
}

function _clearSuggestionFailure() {
  const box = $("rdb-actions-failure");
  if (box) {
    box.textContent = "";
    // The tone is part of the message, not of the box: left behind, the next
    // failure inherits whichever colour the last one happened to use.
    box.classList.remove("is-warn");
    box.hidden = true;
  }
}

/** Render the Suggested-next-actions card row. Idempotent — safe to call on
 *  init and again from chat.js. `sessions` is unused (kept for the chat.js
 *  call signature).
 *
 *  `agentStarters` is the selected agent's OWN offerable questions, resolved
 *  and gated server-side (`_chat_agent_reach`): authored per data package, in
 *  the agent's scope, in the caller's grants, behind a readable source, and
 *  needing only a capability this instance has. Each is
 *  `{text, source, requires}` — the client neither derives nor filters them,
 *  because only the server can see any of those four things.
 *
 *  `opts.state` is which of the agent's outcomes this is (`ready`,
 *  `unscoped`, `unauthored`, `scope_empty`, `scope_gone`, `all_blocked`,
 *  `all_revoked`, `no_reach`). The row used to infer it from "the starter
 *  list is empty", which cannot tell six different empties apart — and the
 *  client's guess disagreed with the server's more than once. */
let _lastStarters = null;
let _lastState = null;
let _lastProvenance = true;
let _lastNamed = false;
let _chatStarters = null;
let _chatStartersPending = document.documentElement?.dataset?.look === "next";

export const CHAT_STARTERS_EVENT = "agnes:chat-starters";
const CHAT_STARTERS_WAIT_MS = 5000;

setTimeout(() => {
  if (!_chatStartersPending) return;
  _chatStartersPending = false;
  updateDashboardSuggestions(null);
}, CHAT_STARTERS_WAIT_MS);

function _adoptChatStarters(items) {
  _chatStartersPending = false;
  _chatStarters = Array.isArray(items) ? items.filter((item) => item && typeof item.label === "string" && item.label.trim()) : null;
}

document.addEventListener(CHAT_STARTERS_EVENT, (e) => {
  _adoptChatStarters(e.detail && e.detail.items);
  updateDashboardSuggestions(null);
});

export function updateDashboardSuggestions(sessions, agentStarters, opts) {
  // STICKY. Two other callers repaint this row without knowing anything about
  // agents — `initChatDashboard` on boot and chat.js once the sidebar loads —
  // and either one landing after the hero resolved would wipe the selected
  // agent's questions back to the generic set. Passing `undefined` means "keep
  // whatever is current"; passing an explicit array (including `[]`) sets it.
  if (agentStarters === undefined) agentStarters = _lastStarters;
  else _lastStarters = agentStarters;
  // WHICH state the selected agent is in — sticky alongside the starters for
  // the same reason. (`opts.named` is accepted and ignored: it existed for the
  // client-side fallback that decided whether a named agent could inherit the
  // instance's task set, and there is no fallback left to decide.)
  if (opts && "state" in opts) _lastState = opts.state || null;
  // Whether the per-row "from X" is worth printing — false when the reach line
  // above already names the one source everything came from (see chat.js).
  if (opts && "provenance" in opts) _lastProvenance = opts.provenance !== false;
  if (opts && "named" in opts) _lastNamed = !!opts.named;
  const section = $("rdb-actions");
  const list = $("rdb-actions-list");
  if (!section || !list) return; // topnav, or dashboard markup not on this page
  const loading = $("rdb-actions-loading");
  if (loading) loading.hidden = true;
  // A repaint is a new state; last turn's failure is not part of it.
  _clearSuggestionFailure();

  // P1. An agent's starters used to win outright, which walked straight past
  // the zero-reach guard — so an instance with nothing connected rendered
  // "Nothing is connected yet" directly above four confident questions about
  // revenue. `tables_total` is RBAC-filtered per caller, so this catches the
  // case the server-side readiness gate cannot see: data exists, but not for
  // THIS reader.
  //
  // `_capabilities` is null when the snapshot was absent or unparseable —
  // that is not evidence of an empty instance, so it gates nothing.
  // `?? null`, not `|| 0`: the server sends null when the registry could not
  // be read, and reading that as zero swapped every reader's questions for the
  // no-data set on a blip. Both null cases — no snapshot, unreadable
  // registry — mean "do not conclude".
  const reachable = _capabilities ? (_capabilities.tables_total ?? null) : null;
  const isAdmin = !!(_capabilities && _capabilities.is_admin);
  const starters = (agentStarters || []).filter((s) => s && s.text);

  let actions = [];
  if (reachable !== 0 && !_lastNamed && _chatStartersPending) {
    list.innerHTML = "";
    section.hidden = false;
    return;
  }
  if (reachable === 0) {
    // Nothing this reader can reach, whichever agent is selected: the only
    // answerable questions left are about the product.
    actions = zeroInstanceActions(isAdmin);
  } else if (!_lastNamed && _chatStarters && _chatStarters.length) {
    actions = _chatStarters.map((item) => ({
      id: `chat-starter-${item.id}`,
      kind: "prompt",
      title: item.label,
      reason: item.reason || "",
      icon: ICONS.chat,
      available: true,
      prompt: item.label,
    }));
  } else if (starters.length) {
    actions = starters.map((s, i) => {
      const text = s.text;
      const src = s.source || null;
      return {
        id: `agent-starter-${i}`,
        kind: "prompt",
        title: text,
        // PROVENANCE, not a derived subtitle. It says which governed set the
        // question comes from, which is the reader's cue for whether to trust
        // the answer before they have one — and it is the visible half of an
        // agent switch: the same slot, different sources under it.
        // …unless the question already says it. A metric-derived question
        // NAMES its metric ("How has Monthly Recurring Revenue changed over
        // the last 12 months?"), and "from Monthly Recurring Revenue" under
        // that is the same words twice in two type sizes.
        reason:
          _lastProvenance && src && src.name && !text.includes(src.name)
            ? `from ${src.name}`
            : "",
        icon: ICONS.chat,
        available: true,
        prompt: text,
      };
    });
  }

  list.innerHTML = "";
  for (const action of actions) list.appendChild(_renderActionCard(action));
  const noted = actions.length === 0 && _renderSuggestionNote(list, _lastState);
  // Nothing to suggest and nothing to say about it collapses the whole section
  // rather than swapping in a panel that announces the absence. The hero's
  // reach line says why.
  section.hidden = actions.length === 0 && !noted;
}

// ---- init ---------------------------------------------------------------------

/** Wire the Dashboard empty state. No-ops when its markup is absent
 *  (topnav chat). ``submitPrompt`` is chat.js's submitUserMessage. Renders the
 *  guided-action cards immediately so they paint with the page (no loading
 *  flash); chat.js may call updateDashboardSuggestions() again — it's
 *  idempotent. `openSession` is accepted for call-site compatibility. */
export function initChatDashboard({ submitPrompt, fillComposer, capabilities, starters, state }) {
  if (!$("rdb-actions")) return;
  _submitPrompt = submitPrompt;
  _fillComposer = fillComposer || null;
  _capabilities = capabilities || null;
  if (window.agnesChatStarters) _adoptChatStarters(window.agnesChatStarters);
  fixGreeting();
  // Seed from the embedded default block, not from nothing.
  //
  // This painted a generic set first and swapped to the real questions once
  // /api/v1/agents resolved. On localhost that is 12ms; on a deployment it is
  // a network round trip, and the reader watches the block under the composer
  // jump from one card to four. The right answer is already in the DOM when
  // the page arrives, so there is nothing to wait for.
  updateDashboardSuggestions(
    null,
    starters || undefined,
    starters || state ? { named: false, state: state || null } : undefined,
  );
}
