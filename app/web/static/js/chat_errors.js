// app/web/static/js/chat_errors.js
//
// One home for "what do we SAY when a request or a turn fails".
//
// Extracted from chat.js so three things can share it without duplicating a
// single sentence: the chat transcript, the upload dialogs, and the dev-only
// preview at /_debug/error-surfaces. A designer changing this copy sees the
// change in the preview, in chat, and in every upload dialog at once — which
// is the only way those three stay consistent.
//
// Pure functions, no DOM: importable from a page that has no chat on it, and
// runnable under plain `node` (which is how the guards in
// tests/test_chat_upstream_rate_limit_copy.py exercise them).

// A static file has no server templating, so the instance's configurable
// product brand (see app.instance_config.get_instance_brand_short) is not
// otherwise reachable here — a hardcoded "Agnes" in this module leaks into
// a white-labeled deployment's own transcripts. chat.html sets this global
// (`window.AGNES_BRAND_SHORT`) before loading this module; a module-scope
// read is fine because a browser tab does not need to observe a live config
// change mid-session — a page reload already refreshes it.
export const BRAND = (typeof window !== "undefined" && window.AGNES_BRAND_SHORT) || "Agnes";

const speaker = () => (typeof window !== "undefined" && window.__agnesSpeaker) || BRAND;

/** The sentences themselves, named once.
 *
 *  Three functions in this module answer overlapping questions, and each of
 *  them used to carry its own wording for the same condition — the per-user
 *  conversation cap had three different sentences across chat, the agent
 *  picker and the upload dialogs, one of which told the reader to "close"
 *  a conversation using a control that does not exist. A shared constant is
 *  what stops that recurring.
 *
 *  Written to be true in every context they render in: the transcript, an
 *  upload dialog, and a toast on a rename. That rules out naming the thing
 *  the reader was doing ("your file" is wrong on a rename), so they name the
 *  CAUSE and the way out instead. */
export const SAY = {
  // A finished conversation and one waiting on a question card no longer
  // hold a slot (TEAG-214 / #2833) — every conversation this can still name
  // is genuinely running right now, so deleting one no longer throws away an
  // answer the reader already has (the old reason this stayed unsaid). It
  // still throws away whatever that turn was doing, so it rides alongside
  // waiting rather than replacing it.
  conversationCap:
    "You already have the maximum number of conversations running. " +
    "Wait for one to finish, or delete it, then try again.",
  monthlyBudget:
    "This agent has used up its monthly token budget, so it cannot answer until the next month. " +
    "The agent's owner can raise the monthly token cap in the agent's boundaries settings.",
  // Agnes's own per-sender throttle — the reader really is going too fast.
  senderThrottle:
    "You're sending messages faster than this workspace allows. Wait a few minutes and try again.",
  // The provider's per-minute token/request quota, or Vertex's
  // RESOURCE_EXHAUSTED. Transient by construction, and the broker has already
  // retried before anything reaches a reader.
  // "rate-limited upstream" was accurate and unreadable: upstream of WHAT,
  // to a reader who just asked about revenue? Says who is busy and whose
  // fault it is not, in words that need no diagram.
  upstreamRateLimit:
    "The AI model is busy right now. Nothing is wrong on your side, " +
    "so try again in a moment.",
  // The sandbox's own client (or the broker's own outbound call) could not
  // reach its target AT ALL — connection refused, DNS failure, an abort
  // mid-connect, or a 502/503 a reverse proxy answers while the app
  // container is mid-restart. A real report read "Cannot reach sandbox
  // egress upstream at https://<host>/api/broker/anthropic: This operation
  // was aborted" verbatim — a host and an abort name nothing a reader can
  // act on. "restarting" (matched by `_TRANSIENT_RE` below) keeps this a
  // warn, not an error: nothing is broken, the reader just waits it out.
  // "workspace", not "instance" — a deployment word this module's own
  // vocabulary already avoids (see monthlyBudget above).
  instanceUnavailable: "This workspace is restarting or temporarily unavailable — try again in a minute.",
  runBudget:
    "This run reached its run budget, so the agent was stopped. " +
    "The agent's owner can raise the run budget in the agent's execution settings.",
  rateLimited: "You're sending messages too quickly. Wait a moment and try again.",
  turnPaused:
    "This answer was paused to prevent runaway spend: it was using an unusually large amount of AI in one go. " +
    "Any background tasks it had started were stopped. " +
    'Send "continue" to pick up where it left off.',
  turnPausedWithAction:
    "This answer was paused to prevent runaway spend: it was using an unusually large amount of AI in one go. " +
    "Any background tasks it had started were stopped. Continue picks up where it left off.",
  noAccess: "You don't have access to do that.",
  // The OTHER 403. An admin viewing Agnes as a colleague (app/auth/view_as.py)
  // is refused every write by the read-only middleware — the colleague's
  // grant is fine, the MODE is what stops the send. Said as "no access", an
  // admin read it as a missing group grant and went looking for one.
  viewAsReadOnly:
    `You're viewing ${BRAND} as another user, and view-as is read-only. Exit view-as to do this as yourself.`,
  serverFault: `${BRAND} couldn't process that. Try again in a moment.`,
  // TEAG-126: the server told us this exact submit never made it into the
  // conversation — an exception between receiving it and persisting it,
  // answered as a frame instead of just dropping the socket (chat.js's
  // `_restoreUndeliveredSubmits` is what marks the bubble as not sent, with
  // its Resend and Discard; this is only the sentence). Said the same way
  // whether a reconnect or this frame is what caught it, so the reader sees
  // one sentence for "I don't know if that went through" everywhere it can
  // happen.
  undeliveredSubmit: "Your last message did not reach Agnes. It is marked as not sent — use Resend to try again, or Discard it.",
  // The row was saved but the hand-off to the agent failed: no refill, a
  // resend would be a second copy of a message that is already on screen.
  undeliveredSubmitPersisted: `Your message was saved, but ${BRAND} did not receive it. Send it again if you still want an answer.`,
};

export function rateLimitedCopy(retryAfterSeconds, serverSentence) {
  const n = Number(retryAfterSeconds);
  if (Number.isFinite(n) && n >= 1) {
    const seconds = Math.ceil(n);
    return `You're sending messages too quickly. Wait ${seconds} ${seconds === 1 ? "second" : "seconds"} and try again.`;
  }
  return serverSentence || SAY.rateLimited;
}

/** The cap sentence WITH the numbers, when the refusal carried them.
 *
 *  `SAY.conversationCap` has to be true on every surface that shows it, so it
 *  can only say "the maximum" — and "the maximum" is the one thing a reader
 *  at the cap already knows. The server counts both numbers at the moment it
 *  refuses (`ConcurrencyCapHit.active` / `.cap`) and now sends them, so the
 *  surfaces that get them say which maximum: three open, three allowed, and
 *  the way out is the same either way.
 *
 *  Falls back to the plain sentence whenever the numbers are absent or not
 *  finite — an older server, a body that did not parse, an upload dialog
 *  that never had them. A count of zero is not a cap anyone can be at, so it
 *  falls back too rather than printing "0 of 0".
 */
export function conversationCapCopy(open, cap) {
  const n = Number(open);
  const c = Number(cap);
  if (!Number.isFinite(n) || !Number.isFinite(c) || n < 1 || c < 1) return SAY.conversationCap;
  return (
    `You have ${n} conversation${n === 1 ? "" : "s"} running and this workspace allows ${c} at a time. ` +
    "Wait for one to finish, or delete it, then try again."
  );
}

// Plain-language copy for a failed turn. Chat pasted `frame.kind` +
// `frame.message` straight into the stream, so the product's core action
// failed with "Something went wrong: engine_error — engine turn failed:
// 503: kai_integration_not_configured" — no cause a non-technical reader can
// act on, no next step, and a second truncated copy in a toast.
//
// The same error families already have written copy in
// components/builder_preview.js (`errorCopy`), which the preview surface has
// been using all along. This is that mapping, worded for chat: same families,
// same order, so the two surfaces cannot describe one failure differently.
/** One sentence for a failed fetch that is NOT a chat turn — an upload, a
 *  session create, a row action.
 *
 *  Every such call site used to end in `String(j.detail)`, which has two
 *  failure modes the reader sees: a `detail` that is an OBJECT (which every
 *  rate-limit and cap refusal is) renders as "[object Object]", and a `detail`
 *  that is a machine token renders the token. A 429 during an upload showed
 *  the first one.
 *
 *  `fallback` is the caller's own context-specific sentence, used when the
 *  server said nothing a person can read. The server's own `detail` is
 *  surfaced only when it looks like prose (it contains a space) — a bare
 *  `access_denied` is not an explanation. */
export async function requestErrorCopy(res, fallback) {
  let refusal = { status: res.status };
  try {
    const body = await res.json();
    const d = body && body.detail;
    if (d && typeof d === "object") refusal = { ...d, status: res.status };
    else if (typeof d === "string") refusal = { status: res.status, hint: d };
    // The `view_as_read_only` / `requires_postgres_backend` shape: the
    // machine code rides at the top level and `detail` is the human
    // sentence. Read it when the detail names no code of its own.
    if (body && typeof body.error === "string" && !refusal.kind && !refusal.code) refusal.code = body.error;
  } catch (_) { /* empty or non-JSON error body */ }
  return refusalCopy(refusal, fallback);
}

/** The same mapping, for a caller that already HAS the parsed refusal rather
 *  than a `Response` to read it off.
 *
 *  `chat.js`'s `api()` parses every error body once and throws an `Error`
 *  carrying `status`, `code` and `detail` — the body is gone by the time a
 *  catch runs, so `requestErrorCopy` is unreachable there and the landing's
 *  send path grew its own single sentence instead ("Agnes couldn't be reached
 *  just now", for every failure including ones the server had explained in
 *  full — #2593). Splitting the parse from the mapping is what lets both
 *  callers share one set of sentences, which is this module's entire reason
 *  for existing.
 *
 *  `refusal` is `{status, kind|code, hint|message, open, cap}` — whatever the
 *  body carried, all optional. */
export function refusalCopy(refusal, fallback) {
  const r = refusal || {};
  const status = typeof r.status === "number" ? r.status : 0;
  const code = String(r.kind || r.code || "");
  const detailText = String(r.hint || r.message || "");
  if (status === 429) {
    if (code === "concurrency_cap") return conversationCapCopy(r.open, r.cap);
    if (code === "run_budget_exhausted") return SAY.runBudget;
    if (/budget/i.test(code)) return SAY.monthlyBudget;
    // Agnes's own sender throttle answers 429 too, and it is the one 429 that
    // really is about how fast the reader is going.
    if (code === "rate_limit") return SAY.senderThrottle;
    return SAY.upstreamRateLimit;
  }
  // Two 403s: a grant the reader does not hold, and a write refused because
  // this browser is in read-only view-as (app/middleware/view_as_readonly.py).
  // Only the first is "no access"; the second names the mode and the way out.
  if (status === 403) return code === "view_as_read_only" ? SAY.viewAsReadOnly : SAY.noAccess;
  if (status >= 500) return SAY.serverFault;
  if (detailText && detailText.includes(" ")) return detailText;
  return fallback;
}
/* ── Tone ────────────────────────────────────────────────────────────────
 *
 * One classifier for "is this a FAILURE or a WAIT", used by every surface.
 *
 * The distinction is the reader's, not the protocol's: red should mean
 * "something is broken and you cannot fix it", and nothing else. Most of what
 * reaches these functions is not that. A quota that refills, a cap you can
 * free, a file that is too big, a permission you do not have — none of them
 * are faults, and painting them red taught readers to distrust the product
 * over things it handled correctly.
 *
 * Every call site used to decide its own tone, and almost all of them passed
 * "error" literally: an upload dialog was red for every refusal including a
 * rate limit, and "Up to 4 attachments per message." — a limit, stated
 * calmly, nothing gone wrong — arrived in the same red as a crashed runner.
 */

// Transient or self-resolving: the reader waits, or the system is mid-restart.
// Nothing is broken and nothing needs deciding. The connection-refused/
// aborted-connect markers are the SAME family `instanceUnavailable` above
// matches on — a raw ``5\d\d`` NUMBER is deliberately left OUT of this list
// (it stays in `_FAULT_RE` below): a bare 502/503 elsewhere in a message is
// still exactly the "genuinely broken" case that regex exists for, and
// widening this one to any 5xx would repaint those red-for-a-reason
// messages too, not just a failed connection ATTEMPT.
const _TRANSIENT_RE =
  /(^|\D)(429|529)(\D|$)|overloaded|turn_paused|rate.?limit|resource_exhausted|quota|concurrency_cap|job_session_busy|context_clear_refused|budget|server_restarting|restarting|timeout|timed out|max_session_tokens|cannot reach|econnrefused|connection refused|operation was aborted|enotfound|getaddrinfo|network is unreachable|socket hang up|delivery_failed/i;
// The reader's own next step, or somebody's: a smaller file, a different
// type, fewer attachments, a grant to ask for, a setting an admin has not
// filled in yet. A caution, not a fault — `not_configured` in particular is
// the product not being finished being set up, which is nobody's crash.
// "limit" and "maximum" are the safety net for a sentence we authored
// ourselves and forgot to tone (a size or count cap); the call sites that
// know their own cause should still pass the tone explicitly rather than
// leave it to a regex reading our own prose back to us.
const _ACTIONABLE_RE =
  /(^|\D)(40[0-9]|41[0-9]|42[0-9])(\D|$)|too large|too big|not allowed|unsupported|access_denied|forbidden|csrf|validation_failed|invalid|no header|\blimit\b|\bmaximum\b|\bup to\b|\baccepted\b|not_configured|no_provider|provider_unavailable|not configured|unknown command/i;
// Genuinely broken, and not the reader's to fix.
const _FAULT_RE = /(^|\D)5\d\d(\D|$)|subprocess_crashed|signal \d|crashed|internal/i;

/** Shared decision. `text` is everything we know as one string; `status` is
 *  the HTTP status when there is one. Returns a `.notice` tone. */
function _tone(text, status) {
  if (typeof status === "number" && status >= 500) return "error";
  if (_TRANSIENT_RE.test(text)) return "warn";
  if (typeof status === "number" && status >= 400 && status < 500) return "warn";
  if (_FAULT_RE.test(text)) return "error";
  if (_ACTIONABLE_RE.test(text)) return "warn";
  return "error";
}

/** Tone for a failed TURN (an error frame from the runner).
 *
 *  `renderSystemNote` tinted every error frame with the danger palette, so a
 *  rate limit arrived in the transcript in the same red as a crashed runner. */
export function chatErrorTone(raw, kind) {
  if (/human_input_timeout|turn_paused/i.test(String(kind == null ? "" : kind))) return "info";
  return _tone(`${String(kind == null ? "" : kind)} ${String(raw == null ? "" : raw)}`);
}

const _NOT_RETRYABLE =
  /human_input_timeout|turn_paused|delivery_failed|agent_access|companion_access|session_plugins_changed|session_tokens|daily_budget|budget|job_session_busy|^artifact|^selection_/i;

export function chatErrorRetryable(kind) {
  return !_NOT_RETRYABLE.test(String(kind == null ? "" : kind).trim());
}

/** Tone for a failed REQUEST (an upload, a rename, a session create).
 *
 *  Pass the status and, when the body carried one, the server's error code.
 *  Callers that already have a written sentence and no status — a client-side
 *  size check, say — can pass the sentence as `code`; the classifier reads
 *  everything it is given as one string. */
export function requestErrorTone(status, code) {
  return _tone(String(code == null ? "" : code), typeof status === "number" ? status : undefined);
}

/** The no-answer stop, said for a surface that has a Continue control.
 *
 *  The server's own sentence (runner.TURN_STOPPED_NO_ANSWER) tells the reader
 *  to type the word "continue", which is the right instruction everywhere it
 *  is the ONLY way back — Slack, Telegram, a client too old to draw a button.
 *  Next to a button that does the same thing it is busywork, which is exactly
 *  what was reported on it. So the words that describe a control live with
 *  the control, and the server keeps authoring the text-only version. */
export const NO_ANSWER_STOP_WITH_ACTION =
  `No answer provided, so ${BRAND} stopped here. Reply with your answer, or pick up from this point.`;

/** `opts.canResume` says a Continue control is being rendered beside this
 *  sentence — see NO_ANSWER_STOP_WITH_ACTION. Every other caller passes
 *  nothing and gets the copy it always got. */
export function chatErrorCopy(raw, kind, opts) {
  const msg = String(raw == null ? "" : raw).trim();
  const k = String(kind == null ? "" : kind).trim();
  const both = `${k} ${msg}`;
  if (k === "session_plugins_changed") {
    return msg || "This conversation's plugins have changed. Its history and saved files remain readable; start a new conversation to keep working.";
  }
  /* Mistyping a command, or reaching for a skill this session was never
     given, is the most ordinary way to get an error frame — and entirely the
     reader's to fix. The generic copy below framed it as Agnes breaking and
     then quoted the engine at them, which names no next step. A skill has to
     be in the Library AND added, before the sandbox has heard of it; a
     session already open predates anything saved since it started. */
  const unknownCmd = both.match(/unknown command:\s*(\/?[\w:.-]+)/i);
  if (unknownCmd) {
    return "There is no " + unknownCmd[1] + " command in this chat. Check the " +
      "spelling, and that the skill is in your Library and added to your stack — " +
      "a chat already open will not see one saved since it started, so start a " +
      "new chat after adding it.";
  }
  /* Nobody answered a question card, so the turn was stopped on purpose
     (app/chat/runner.py: TURN_STOPPED_NO_ANSWER). Keyed on the KIND and
     placed ahead of every other branch that reads the word "timeout",
     because the generic one below blames the reader's question for being
     too broad — here the question was fine and the person was simply away,
     which is the whole point of not guessing. The server's own sentence is
     authored copy, not engine output or user text, so it is shown verbatim —
     unless a Continue control is on screen, which is the one case whose
     wording belongs with the control (NO_ANSWER_STOP_WITH_ACTION). */
  if (/^turn_paused$/i.test(k)) {
    if (opts && opts.canResume) return SAY.turnPausedWithAction;
    return msg || SAY.turnPaused;
  }
  if (/human_input_timeout/i.test(k)) {
    if (opts && opts.canResume) return NO_ANSWER_STOP_WITH_ACTION;
    return msg || `No answer provided, so ${speaker()} stopped here. ` +
      "Reply and it will pick up from this point.";
  }
  // ws_stream's reader_loop (app/api/chat.py): an exception between
  // receiving this submit and persisting it — the socket used to just
  // close on it (TEAG-126), which looked identical to the message never
  // having reached the tab at all. Keyed on the kind alone: there is no
  // sender-facing detail to add to it.
  if (/delivery_failed/i.test(k)) {
    return opts && opts.persisted ? SAY.undeliveredSubmitPersisted : SAY.undeliveredSubmit;
  }
  /* A message refused for the artifacts attached to it ("+ → Artifact",
     app/api/chat.py `_ARTIFACT_ATTACH_MESSAGES`): the server's sentence is
     authored copy that already says what to do and names no artifact, so it
     is shown verbatim — the generic fallback would frame a refused
     attachment as the engine breaking. */
  if (/^artifact/i.test(k) && msg) {
    return msg;
  }
  if (/^job_session_busy$/i.test(k) && msg) {
    return msg;
  }
  if (/^context_clear_refused$/i.test(k) && msg) {
    return msg;
  }
  if (/^rate_limited$/i.test(k)) {
    return rateLimitedCopy(opts && opts.retryAfterSeconds, msg);
  }
  if (/^run_budget_exhausted$/i.test(k)) {
    return SAY.runBudget;
  }
  if (/not_configured|no_provider|provider_unavailable|integration/i.test(both)) {
    return `${BRAND} needs a chat engine to answer, and an admin hasn't set one up yet.`;
  }
  if (/concurrency_cap/i.test(both)) {
    return SAY.conversationCap;
  }
  // Agnes's OWN sender limits (enforce_sender_limits in app/chat/manager.py),
  // delivered to the sender's own sockets only (so "you" is the reader),
  // matched on the frame's kind before the agent-budget family below: they
  // are not engine errors, so the fallback's "The engine reported:" would
  // send the reader — and whoever they ask — to the wrong place. The
  // per-conversation one is a budget of tokens billed across every turn,
  // not a context limit, so the copy must not suggest the answer was too
  // long or that the conversation should have been compacted (TCRD-291).
  if (/max_session_tokens/i.test(both)) {
    return "This conversation has reached its token budget, so it can't take another turn. " +
      "Start a new conversation to keep going. An admin can raise the per-conversation budget.";
  }
  if (/daily_budget/i.test(both)) {
    // Keyed on the SENDER (enforce_sender_limits sums the sender's own day),
    // so it is "your" cap, not the instance's.
    return "You've reached your daily spend cap on this instance. Try again tomorrow, or ask an admin to raise it.";
  }
  // Anchored on the frame's KIND, not on `both`: the provider's own
  // rate-limit errors carry the literal string "rate_limit_error" in their
  // body, and matching that against the message told a user hitting an
  // UPSTREAM quota that they were typing too fast — blaming the reader for a
  // capacity problem two systems away.
  if (/rate_limit/i.test(k)) {
    return SAY.senderThrottle;
  }
  // Agnes's own per-agent monthly budget. Keyed on its code so it stays ahead
  // of the upstream-rate-limit branch below, which a bare 429 also matches.
  if (/run_budget_exhausted/i.test(both)) {
    return SAY.runBudget;
  }
  if (/budget_exhausted/i.test(both) || /budget/i.test(k)) {
    return SAY.monthlyBudget;
  }
  // Upstream provider rate limiting: a per-minute token/request quota on the
  // model API, or Vertex's RESOURCE_EXHAUSTED. Transient by construction — the
  // quota refills on its own, usually within seconds, and the broker has
  // already retried before this frame was emitted. Previously a bare 429 fell
  // into the monthly-budget branch above and told the room the instance was
  // out of money for the month, which is both wrong and unfixable by the
  // reader; it is neither.
  if (/(^|\D)(429|529)(\D|$)|rate.?limit|resource_exhausted|quota|overloaded/i.test(both)) {
    return SAY.upstreamRateLimit;
  }
  if (/runner_not_ready|did not become ready/i.test(both)) {
    return "The chat engine did not start in time. The first conversation after a restart " +
      "is the slow one, so trying again usually works — if it keeps failing, ask an admin " +
      "to check the chat engine.";
  }
  // Distinct from the generic "took too long" family right after this one,
  // which is about an ANSWER stalling mid-turn, not a failed connection
  // attempt — order matters here.
  if (/cannot reach|econnrefused|connection refused|operation was aborted|enotfound|getaddrinfo|network is unreachable|socket hang up|\b50[23]\b/i.test(both)) {
    return SAY.instanceUnavailable;
  }
  if (/timeout|timed out/i.test(both)) {
    return "That took too long and was stopped. Try a narrower question, or ask again.";
  }
  // Unrecognised: say plainly that it failed and keep the detail visible
  // rather than inventing a cause we do not know.
  return `${speaker()} could not finish that answer. Try again, and if it keeps happening, ask an admin to check the chat engine.`;
}

export function chatErrorDetail(raw, kind) {
  const msg = String(raw == null ? "" : raw).trim();
  const k = String(kind == null ? "" : kind).trim();
  if (!msg && !k) return "";
  return k && msg ? `${k}: ${msg}` : k || msg;
}
