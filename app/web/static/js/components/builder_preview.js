/* =====================================================================
 * builder_preview.js — a real session with the thing you are building.
 *
 * The other half of the builder shell. `builder_shell.js` is pure view
 * functions; this is deliberately NOT — a preview is a session, a socket and
 * a stream of tokens, and pretending otherwise would push that state back
 * into each page to keep separately.
 *
 * Both builders need the identical thing: open a chat session bound to a
 * slug, stream the answer, translate engine failures into something the
 * author can act on. What differs is only WHICH agent it runs as, and that
 * is one callback:
 *
 *   var preview = BuilderPreview({
 *     resolveSlug:  function () { return Promise<string>; },
 *     resolveLabel: 'Saving configuration…',   // what resolveSlug is doing
 *     onUpdate:     function () { … repaint the transcript … },
 *     onHandBack:   function (text) { … put an unsent message back … },
 *   });
 *
 * /agents resolves to the agent being edited (saving it first — the agent
 * runs server-side, so it can only answer as a configuration the server
 * has). /skills resolves by pointing a scratch agent at the draft template
 * and returning its slug.
 *
 * `preview.state` is the pane's model: {session, msgs, phase, busy, err,
 * stream, draft, slug, question, approval}. Read it, render it, never write
 * it — every mutation happens here and is followed by `onUpdate`.
 *
 * `phase` is the ONE field that says something is happening: null, or
 * {kind, tool?, label?} with kind one of resolving / opening / starting /
 * thinking / tool / processing. `busy` is derived from it (a getter), so
 * there is no second flag to fall out of step with it — the old `busy` went
 * false at `onopen` and true again a tick later in `send`, a window a
 * separate phase machine would have had to paper over. `phaseLabel(phase)`
 * is what the busy row says while no text has streamed yet.
 *
 * The same service also carries the /agents builder CONVERSATION, which is
 * a session too — on the caller's default agent with the `agent-builder`
 * profile (`sessionExtras` carries the profile and its context, `sessionKey`
 * keeps one session per agent, `onAssistant` hands each final reply to the
 * page for server-side parsing). That is why it knows the two card
 * round-trips: an AskUserQuestion (`question_request` → `answerQuestion`)
 * and a tool approval (`approval_request` → `decideApproval`).
 *
 * Answers are rendered by the CALLER — as markdown through the one
 * sanitizer (markdown_safe.js), see BuilderShell.message.
 * ===================================================================== */

(function (window) {
  'use strict';

  function blankState() {
    return { session: null, socket: null, msgs: [], phase: null, err: null,
             stream: '', draft: '', slug: null, key: null,
             /* The card the turn is parked on, if any — an AskUserQuestion
                (`question_request`) or a tool the engine will not run unasked
                (`approval_request`). One of each at most: the engine raises
                the next only once this one is answered. */
             question: null, approval: null,
             /* The server's kind behind `err` when a frame refused a turn
                (`user_message_nack.reason`, `error.kind`) — what lets a page
                tell a companion's terminal refusal (`companion_access`) from
                a retryable failure. Cleared with `err`. */
             errKind: null,
             /* The submit in flight: `{id, text, extra, index}` — its
                `client_msg_id`, what it sent, and where its user row sits
                in `msgs`. A refusal BEFORE the server persisted it (a nack,
                or an `error` naming this id with `persisted: false`, or a
                sender-limit kind) takes that row back out of the transcript
                and hands text + extra to the page (`opts.onRefused`), so
                the composer and a staged chip can be restored. Cleared by
                the ack, the answer, or the next send.
                Not to be confused with a user ROW's own `pending: true` (see
                `send`): that flag means "not on the socket yet" and lives on
                the row object; this record means "on the socket, not yet
                acknowledged" and lives on the state. */
             pending: null,
             ran: [],
             get busy() { return this.phase !== null; } };
  }

  /* What the busy row says before any text has streamed. `resolving` carries
     the page's own label (see `resolveLabel` below); the protocol phases are
     this module's, because it is the one that knows the protocol.
     `processing` is the page turning a finished reply into what the
     transcript shows — to the reader that is still the assistant thinking. */
  var PHASE_LABELS = {
    opening: 'Opening a session…',
    starting: 'Getting the agent ready…',
    thinking: 'Thinking…',
    processing: 'Thinking…',
    tool_input: function (tool) { return 'Running ' + bareTool(tool) + '…'; },
    compacting: 'Compacting the conversation…',
  };
  function bareTool(tool) { return String(tool || 'a tool').split('__').pop(); }
  function phaseLabel(phase) {
    if (!phase) return '';
    if (phase.kind === 'resolving') return phase.label;
    /* An MCP tool arrives namespaced (`mcp__<server>__<tool>`); the reader
       wants the tool, not the plumbing it came through. */
    if (phase.kind === 'tool') return 'Running ' + bareTool(phase.tool) + '…';
    var label = PHASE_LABELS[phase.kind];
    return typeof label === 'function' ? label(phase.tool) : label;
  }
  function activityTrail(ran) {
    var counts = new Map();
    (ran || []).forEach(function (call) { counts.set(call.tool, (counts.get(call.tool) || 0) + 1); });
    if (!counts.size) return '';
    var sameBare = new Map();
    counts.forEach(function (n, tool) { var b = bareTool(tool); sameBare.set(b, (sameBare.get(b) || 0) + 1); });
    var names = [];
    counts.forEach(function (n, tool) {
      var name = sameBare.get(bareTool(tool)) > 1 ? String(tool) : bareTool(tool);
      names.push(n > 1 ? name + ' ×' + n : name);
    });
    return 'ran ' + names.join(', ');
  }

  /* Opaque per-submit id, the same role as the web chat's `client_msg_id`:
     the server records it on the row and NAMES it in its refusal, which is
     what tells "never persisted, take it back" from "the answer failed". */
  function newSubmitId() {
    return 'bp-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
  }

  /* Frame kinds the manager raises BEFORE persisting the message
     (enforce_sender_limits) — an older server, or one whose nack went to
     another seat, sends the `error` alone, and it still means the message
     never landed. */
  var PRE_PERSIST_KINDS = /^(daily_budget|max_session_tokens|rate_limit)$/i;

  /* Engine errors arrive as internal kinds (`kai_integration_not_configured`,
     `concurrency_cap`, `runner_not_ready`). Pasted verbatim they read as a
     broken page and send the author looking for a mistake in a configuration
     that is in fact fine — what is missing is usually instance-level plumbing
     only an admin can supply. So the ones we recognise get a sentence that
     says whose problem it is and what to do.

     THE FALLBACK NAMES THE REASON. It used to send the reader to devtools,
     which is worth nothing to anyone who does not have them open — a preview
     failing on a deployed instance told its author, and the person they
     reported it to, precisely nothing. The recognised
     cases exist so the common failures read as prose; an unrecognised one is
     not a reason to withhold what the engine said. `kind` is taken as well as
     `message` because several frames carry the useful half in the kind and an
     empty string in the message. */
  /* An engine error often arrives with the useful sentence wrapped in the
     upstream's JSON — `engine refused the turn (500): {"detail":"...set the
     SAME value here and on the Agnes process..."}`. That sentence is the whole
     answer; the braces around it are noise, and a reader who has to parse JSON
     out of an error banner is barely better off than one sent to the console.
     Unwrap `detail`/`message`/`error` when the tail parses, keep the prefix
     that says which step failed, and leave anything else exactly as it came. */
  function unwrapDetail(msg) {
    var open = msg.indexOf('{');
    if (open < 0 || msg.lastIndexOf('}') < open) return msg;
    var parsed;
    try { parsed = JSON.parse(msg.slice(open)); } catch (e) { return msg; }
    if (!parsed || typeof parsed !== 'object') return msg;
    var inner = parsed.detail || parsed.message || parsed.error;
    if (inner && typeof inner === 'object') inner = inner.hint || inner.message || inner.detail;
    if (typeof inner !== 'string' || !inner.trim()) return msg;
    return (msg.slice(0, open).trim() + ' ' + inner.trim()).trim();
  }

  /* `noun` names the thing that failed for the reader — "The preview" on the
     preview pane, "The assistant" on the builder conversation. Same copy
     otherwise: the failures are the engine's and read the same either way.
     `extra` is the rest of a structured refusal, when there is one — the
     concurrency cap's `open`/`cap` counts. */
  function errorCopy(raw, kind, noun, extra, readOnly) {
    /* A reader who does not own the thing being previewed has no work to be
       reassured about: the "saved" sentences are only true for an author. */
    var kept = readOnly ? '' : ' Your work is saved either way.';
    var who = noun || 'The preview';
    var again = who === 'The preview' ? 'the preview' : 'it';
    var msg = String(raw == null ? '' : raw).trim();
    var k = String(kind == null ? '' : kind).trim();
    var both = k + ' ' + msg;
    /* A companion session (the artifact "Ask Agnes" page) is re-checked on
       every turn against the reader's access and the artifact's chat
       setting; the server refuses a turn — as a nack or an error — with
       this kind when either is gone. Nothing to retry: say what changed. */
    if (/companion_access/i.test(both)) {
      return 'This conversation is closed — you no longer have access, or chat was turned off.';
    }
    /* A message refused for the artifacts attached to it (app/api/chat.py
       `_ARTIFACT_ATTACH_MESSAGES`): authored copy that already says what to
       do and names no artifact — shown verbatim, as chat.js does. */
    if (/^artifact/i.test(k) && msg) {
      return msg;
    }
    if (/not_configured|no_provider|provider_unavailable|integration/i.test(both)) {
      return who + ' needs a chat engine, and none is configured on this instance — ' +
        'an admin sets one up.' + kept;
    }
    // Chat switched off, or not granted to this person's groups. The server
    // answers `chat_disabled` with an operator-facing hint naming a config key
    // and a file — true, and addressed to someone who is not reading this
    // pane. /agents already says the same thing in the reader's own terms at
    // the top of the page (see its `page_notice` pair); this keeps the two
    // saying it the same way, since Preview is the action a draft card offers.
    if (/chat_disabled/i.test(k)) {
      return 'Web chat is off on this instance. Nobody can talk to agents here until an admin turns it on.' + kept;
    }
    if (/chat_access_denied/i.test(both)) {
      return 'Web chat is granted per group and none of yours has it, so the preview ' +
        'cannot run. Ask an admin to add you to a group that has chat.' + (readOnly ? '' : ' Your work is saved.');
    }
    /* Its `hint` names the user by email and is written for a log
       (app/api/chat.py), so it is never what the reader sees. The counts are
       what they can act on: a restarted or abandoned preview holds a slot
       until its idle timeout. */
    if (/concurrency_cap/i.test(both)) {
      var x = extra || {};
      var counts = typeof x.open === 'number' && typeof x.cap === 'number' ? ' (' + x.open + ' of ' + x.cap + ')' : '';
      return 'Too many conversations are open right now' + counts + '. Close one in chat, or try ' +
        again + ' again in a moment.';
    }
    /* Agnes's OWN sender limits (enforce_sender_limits in app/chat/manager.py):
       the frame KIND names which one — `daily_budget` (the sender's daily
       spend cap, `chat.daily_anthropic_spend_usd`), `max_session_tokens`
       (one conversation's token budget), `rate_limit` (messages per hour) —
       or a sender-limit nack carries the reason string (`daily_budget_
       exhausted`, …). Matched on the kind FIRST: `/budget|429/` used to map
       every one of these to "this agent has used its budget for the month",
       which on a live instance sent a reader who had hit the DAILY cap to
       wait for next month. The kind alone decides; the message is authored
       by the same server and never contradicts it. */
    if (/^daily_budget/i.test(k)) {
      return "Today's chat spending limit is used up for your account on this instance. " +
        'It resets at midnight UTC, or an admin can raise it.';
    }
    if (/^max_session_tokens/i.test(k)) {
      return 'This conversation has reached its token budget, so it cannot take another turn. ' +
        'Start a new conversation to keep going, or an admin can raise the per-conversation budget.';
    }
    if (/^rate_limited$/i.test(k)) {
      var wait = Math.ceil(Number(extra && extra.retry_after_seconds));
      return wait >= 1
        ? 'You are sending messages too quickly. Wait ' + wait + (wait === 1 ? ' second' : ' seconds') + ' and try again.'
        : 'You are sending messages too quickly. Wait a moment and try again.';
    }
    if (/^run_budget_exhausted$/i.test(k)) {
      return 'This run reached its run budget, so the agent was stopped. ' +
        "The agent's owner can raise the run budget in the agent's execution settings.";
    }
    if (/^rate_limit/i.test(k)) {
      return 'You have sent too many messages this hour. Try again later.';
    }
    /* The agent's monthly budget (the secret broker's `budget_exhausted`,
       a 429 of Agnes's own making) — keyed on its code so it stays ahead
       of the upstream rate-limit family, which a bare 429 also matches. */
    if (/run_budget_exhausted/i.test(both)) {
      return 'This run reached its run budget, so the agent was stopped. ' +
        "The agent's owner can raise the run budget in the agent's execution settings.";
    }
    if (/budget_exhausted/i.test(both) || /budget/i.test(k)) {
      return 'This agent has used up its monthly token budget, so it cannot answer until the next month. ' +
        "The agent's owner can raise the monthly token cap in the agent's boundaries settings.";
    }
    /* Upstream provider rate limiting: a per-minute quota on the model API,
       or Vertex's RESOURCE_EXHAUSTED. Transient — the quota refills on its
       own — and nothing an admin's budget setting would change. */
    if (/(^|\D)429(\D|$)|rate.?limit|resource_exhausted|quota/i.test(both)) {
      return 'The model provider is rate-limiting requests. Try again in a minute.';
    }
    /* A sender-limit nack with no kind of its own (an older server, or one
       that broadcast the specific `error` frame to another seat): a limit,
       not a failure. */
    if (/^sender_limit/i.test(k)) {
      return 'This message was refused by a sending limit — the daily spend cap, this conversation’s ' +
        'token budget, or the hourly message rate. Try again later, or start a new conversation.';
    }
    if (/runner_not_ready|did not become ready/i.test(both)) {
      return 'The chat engine did not start in time. The first session on an instance ' +
        'is the slow one (it fetches the sandbox), so trying again usually works — ' +
        'if it keeps failing, an admin should check the chat engine.';
    }
    // Same family as chat.js's chatErrorCopy (see its own comment): the
    // sandbox's client, or the broker's own outbound call, could not reach
    // its target at all — connection refused, DNS failure, an abort
    // mid-connect, or a 502/503 while the app container is mid-restart.
    if (/cannot reach|econnrefused|connection refused|operation was aborted|enotfound|getaddrinfo|network is unreachable|socket hang up|\b50[23]\b/i.test(both)) {
      return 'The instance is restarting or temporarily unavailable — try ' + again + ' again in a minute.';
    }
    var detail = unwrapDetail(msg) || k;
    if (!detail) return who + ' could not answer, and the engine gave no reason.';
    // Both halves when they differ, so a kind-only frame and a message-only
    // frame both read completely and neither repeats itself.
    return who + ' could not answer: ' + detail + (msg && k && k !== msg ? ' (' + k + ')' : '');
  }

  function create(opts) {
    var state = blankState();
    var answered = null;
    var resolveSlug = opts.resolveSlug;
    /* What `resolveSlug` is doing, in the page's words — only the page knows:
       /agents saves the working copy first, /skills points a scratch agent at
       the draft, the builder conversation resolves nothing at all. Required,
       because a busy row with no sentence is the "is it broken?" this label
       exists to answer. */
    var resolveLabel = opts.resolveLabel;
    if (typeof resolveLabel !== 'string' || !resolveLabel) {
      throw new Error('BuilderPreview: `resolveLabel` is required — what the pane says while resolveSlug runs.');
    }
    /* `onHandBack(text)` receives a message that never reached the socket —
       the session could not be opened, or the author pressed Stop before it
       did. Required: the text was taken out of the composer on Send, and a
       caller that drops it here loses the author's words. */
    var onHandBack = opts.onHandBack;
    if (typeof onHandBack !== 'function') {
      throw new Error('BuilderPreview: `onHandBack` is required — an unsent message has to go back somewhere.');
    }
    /* `onSession(session, {fresh})` fires as a socket is attached: `fresh`
       when the server opened a new session, false when an existing one was
       re-ticketed. /agents snapshots the configuration a session was opened
       with on `fresh` — the reconnect that finds its session gone and opens
       a new one is then a fresh session like any other. */
    var onSession = opts.onSession || function () {};
    /* Extra fields for the session being opened. /skills uses it to send the
       draft SKILL the session should make invokable; /agents sends nothing.
       Kept as a callback rather than a value so it is read at open time — the
       draft the author wants to try is the one on screen NOW. */
    var sessionExtras = opts.sessionExtras || function () { return {}; };
    var onUpdate = opts.onUpdate || function () {};
    /* The one writer of `phase`, always followed by a repaint. */
    function setPhase(p) { state.phase = p; onUpdate(); }
    function reopenAnswered(frame, kind) {
      state.question = Object.assign({}, answered, {
        refusal: errorCopy(frame.message, kind, opts.noun, frame, isReadOnly()),
      });
      answered = null;
      onUpdate();
    }
    var label = opts.label || 'preview';
    /* `readOnly` (bool or fn): the reader is not the author, so error copy
       must not promise their work is saved. */
    function isReadOnly() { return typeof opts.readOnly === 'function' ? !!opts.readOnly() : !!opts.readOnly; }
    /* `sessionKey`, when given, decides on its own when a session is
       reusable — instead of the slug + extras key below. The builder
       conversation sends its whole unsaved draft as a session extra, and a
       key derived from that would open a NEW session on every turn. */
    var sessionKey = opts.sessionKey || null;
    /* `onAssistant(raw)` turns the engine's final reply into what the
       transcript shows — a Promise of text, or null to show the raw reply.
       The builder conversation posts the reply to the server, which strips
       its trailers and returns the patch; a turn is not over until that has
       happened, so the service stays busy until the promise settles. */
    var onAssistant = opts.onAssistant || null;
    /* `archiveOnLeave: true` archives the live session when the page goes
       away (reload, navigation, tab close) — the preview panes pass it,
       because nothing picks a preview session up again and a live one held
       a concurrency slot until its idle timeout: two reloads on a cap of 2
       and the third page load was refused. The builder conversation must
       NOT pass it — its session is re-adopted when the draft is reopened. */
    var archiveOnLeave = opts.archiveOnLeave === true;
    var leaveListening = false;

    /* The open in flight, if any: `{fail}` settles the `send` that started
       it. Kept outside the pane state so `reset()` — which swaps that state —
       can still settle a send made while the socket was connecting. */
    var pendingOpen = null;
    function cancelledError() {
      var e = new Error('The conversation was closed before it connected.');
      e.kind = 'cancelled';
      return e;
    }
    /* The author pressed Stop before the session was open. Their own doing,
       so the pane shows no error — the message coming back into the
       composer says everything. */
    function stoppedError() {
      var e = new Error('Stopped before the session opened.');
      e.kind = 'stopped';
      return e;
    }
    /* `keep` is the open that is doing the closing (a fresh open replaces
       the previous socket before it connects its own) — everything else in
       flight is cancelled. */
    function closeSocket(keep) {
      if (state.socket) {
        try { state.socket.close(); } catch (e) { /* already gone */ }
      }
      if (pendingOpen && pendingOpen !== keep) {
        var p = pendingOpen; pendingOpen = null;
        p.fail(cancelledError());
      }
      state.socket = null;
      state.session = null;
      state.slug = null;
      state.key = null;
    }

    /* Mid-turn, the turn is stopped before the socket goes: the server does
       not cancel a turn when its last socket detaches (`detach_sink`
       lingers, then pauses), so a bare close would leave the abandoned turn
       running — and billing — with nobody watching. The cancel frame is
       queued before the close, and a browser flushes queued frames ahead of
       the Close frame. Before a socket exists, `cancel` fails the pending
       open instead, which hands the message back. */
    function reset() {
      if (state.busy) cancel();
      closeSocket();
      state = blankState();
      answered = null;
    }

    /* The author's "start over": a reset, and the abandoned session is
       ARCHIVED (DELETE /api/chat/sessions/{id}) — which tears its sandbox
       down, ends any turn still running and frees its slot in the per-user
       concurrency cap, while keeping the transcript. Left live, every
       restart held a slot until the idle timeout, and the fourth preview
       start in half an hour was refused. Fire-and-forget: a failed archive
       must never block the restart (the slot then leaks until the timeout,
       as it always did). `reset()` stays archive-free — the builder
       conversation resets on an agent switch and re-adopts its session. */
    function restart() {
      var sid = state.session && state.session.id;
      reset();
      onUpdate();
      if (sid) archive(sid);
    }

    /* The one archive request, shared by `restart()` and the page leaving.
       `keepalive` is what lets it outlive an unloading page; it costs a
       restart nothing (no body, so no keepalive size limit to hit). */
    function archive(sid) {
      fetch('/api/chat/sessions/' + encodeURIComponent(sid), { method: 'DELETE', credentials: 'same-origin', keepalive: true })
        .then(function (r) { if (!r.ok) console.warn(label + ': could not archive the previous preview session', r.status); })
        .catch(function (e) { console.warn(label + ': could not archive the previous preview session', e); });
    }

    /* Registered once per service, on its first fresh session — a page that
       never previews adds nothing. `pagehide`, not `beforeunload`/`unload`:
       it fires on every way a page goes away and does not disqualify it
       from the back/forward cache. The session is read when the page
       leaves, so it archives whatever is live THEN (Restart may have
       replaced the first one long ago), and nothing when none is. Leaving
       IS a restart — the pane is blanked too, so a page restored from the
       back/forward cache shows an empty preview rather than a transcript
       over an archived session, and its next send opens a fresh one. */
    function archiveWhenThePageLeaves() {
      if (!archiveOnLeave || leaveListening) return;
      leaveListening = true;
      window.addEventListener('pagehide', function () {
        if (state.session) restart();
      });
    }

    /* Open (or reuse) a session, then run `then`. A session is reusable only
       while its KEY still matches — by default the slug plus the session
       extras, so a skill preview never talks to the previous draft under
       the new one's name. A caller that passes `sessionKey` decides instead:
       the agent builder keys by agent id, so its preview keeps its session
       across a draft rename and says so with its stale banner. `onFail`, when
       given, receives the error AFTER the pane state has been set from it —
       for a caller that has somewhere else to go (the builder conversation
       falls back to its one-shot transport) rather than a caller that only
       renders. */
    function open(then, onFail) {
      /* `own` is the state this open belongs to. `reset()` swaps `state`,
         so every step after an await checks it is still ours — a late
         session response must not install a socket into a state that was
         created after this open began. The cancel handle is installed
         BEFORE the first await, so a reset during resolveSlug or the
         session POST settles the send that started this open. */
      var own = state;
      var handle = {
        settled: false,
        /* Set by `cancel()` — Stop pressed while this open was in flight. */
        stopped: false,
        fail: function (e) { if (handle.settled) return; handle.settled = true; if (onFail) onFail(e); },
        done: function () { handle.settled = true; if (pendingOpen === handle) pendingOpen = null; },
      };
      pendingOpen = handle;
      function gone() { return own !== state || handle.stopped; }
      Promise.resolve()
        .then(function () { return resolveSlug(); })
        .then(function (slug) {
          if (gone()) throw cancelledError();
          /* `null`/`undefined` means "there is nothing to preview"; an EMPTY
             STRING means "no named agent — the caller's default", which is
             how a skill preview runs (the skill is added to a normal session
             rather than becoming an agent). Falsy would conflate the two. */
          if (slug === null || slug === undefined) throw new Error('Nothing to preview yet.');
          /* Reusable only while the key matches. The default key is the slug
             AND the draft: a skill is materialized into the session's
             workspace at spawn, so editing it and reusing the session would
             answer with the previous version under the new one's name — the
             failure is silent, which is what makes it worth a key rather
             than a comment. `sessionKey`, when given, replaces it (the agent
             builder's preview is keyed by agent id). */
          var key = sessionKey ? String(sessionKey()) : slug + '|' + JSON.stringify(sessionExtras() || {});
          if (state.session && state.socket && state.key === key) { handle.done(); then(); return null; }
          /* The socket that opened this session dropped (an app restart, a
             network blip). The session — and its engine-side transcript —
             still exists server-side, so mint a fresh ticket for it rather
             than start a new conversation under the same visible transcript.
             A session the server no longer has (404) falls through to a
             fresh one. */
          if (state.session && !state.socket && state.key === key) {
            var sid = state.session.id, prev = state.session;
            state.err = null; setPhase({ kind: 'opening' });
            return fetch('/api/chat/sessions/' + encodeURIComponent(sid) + '/ticket', {
              method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin',
            }).then(function (r) {
              if (!r.ok) throw new Error('reticket ' + r.status);
              return r.json();
            }).then(function (t) {
              if (gone()) throw cancelledError();
              attach(Object.assign({}, prev, { ws_url: t.ws_url }), false);
            }, function () {
              if (gone()) throw cancelledError();
              return fresh();
            });
          }
          return fresh();

          function fresh() {
            closeSocket(handle);
            state.err = null; setPhase({ kind: 'opening' });
            return fetch('/api/chat/sessions', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              credentials: 'same-origin',
              body: JSON.stringify(Object.assign(
                // Omit agent_slug entirely when empty, so the server resolves
                // the caller's default rather than looking up "".
                slug ? { surface: 'web', agent_slug: slug } : { surface: 'web' },
                sessionExtras() || {}
              )),
            }).then(function (r) {
              if (!r.ok) {
                return r.json().catch(function () { return {}; }).then(function (b) {
                  var d = (b && b.detail) || {};
                  /* A structured refusal (`kind` set) goes through the same
                     translation as an engine error: its `hint` can be a log
                     line — the concurrency cap's names the user by email. */
                  var e = new Error(d.kind
                    ? errorCopy(d.hint, d.kind, opts.noun, d, isReadOnly())
                    : (d.hint || (r.status === 403 || r.status === 401
                      ? 'Chat is not enabled on your account — an admin grants it to your group.'
                      : 'Could not start a preview session (HTTP ' + r.status + ').')));
                  /* The status and the server's kind ride on the error: a
                     caller with a fallback has to tell "you may not chat" and
                     "chat is off here" (fall back) from "the engine is down"
                     (say so, keep the transport). A companion refusal names
                     its reason as `error` rather than `kind`. */
                  e.status = r.status; e.kind = d.kind || d.error || '';
                  throw e;
                });
              }
              return r.json();
            }).then(function (session) {
              /* The server created this session after its open was stopped
                 or reset: nothing will ever hold its id (`restart()` only
                 knows the session in `state`), so it is archived here, or
                 it holds a concurrency-cap slot until its idle timeout. */
              if (gone()) {
                if (session && session.id) archive(session.id);
                throw cancelledError();
              }
              attach(session, true);
            });
          }

          function attach(session, isFresh) {
            if (gone()) throw cancelledError();
            state.session = session; state.slug = slug; state.key = key;
            onSession(session, { fresh: isFresh });
            if (isFresh) archiveWhenThePageLeaves();
            var proto = location.protocol === 'https:' ? 'wss://' : 'ws://';
            var ws = new WebSocket(proto + location.host + session.ws_url);
            state.socket = ws;
            /* Every handler below belongs to THIS socket and the state that
               owns it. `reset()` swaps the closure's `state`, and a frame the
               browser had already queued from the old socket must not read
               the new one — a stale `done` would unlock a turn that is not
               its own. */
            function stale() { return own !== state || own.socket !== ws; }
            /* A message keeps the frame's provenance only when there is one:
               a frame without it leaves the message exactly as before. */
            function withSources(msg, sources) { if (sources) msg.sources = sources; return msg; }
            ws.onmessage = function (ev) {
              if (stale()) return;
              var frame;
              try { frame = JSON.parse(ev.data); } catch (e) { return; }
              if (frame.type === 'ready' || frame.type === 'runner_ready') {
                var pk = state.phase && state.phase.kind;
                if ((pk === 'starting' && frame.type === 'runner_ready') || (!pk && frame.type === 'ready' && frame.turn_in_flight === true)) {
                  setPhase({ kind: 'thinking' });
                } else {
                  onUpdate();
                }
              } else if (frame.type === 'token') {
                state.stream += (frame.text || '');
                /* Text on the wire is proof the agent is past starting, and
                   the tool it was running has returned. */
                var k = state.phase && state.phase.kind;
                if (k === 'starting' || k === 'tool' || k === 'tool_input') setPhase({ kind: 'thinking' }); else onUpdate();
              } else if (frame.type === 'tool_result') {
                var callId = frame.tool_use_id || frame.id || null;
                if (!callId || !state.ran.some(function (call) { return call.id === callId; })) {
                  state.ran.push({ id: callId, tool: frame.tool });
                }
                if (state.phase && state.phase.kind === 'tool') setPhase({ kind: 'thinking' }); else onUpdate();
              } else if (frame.type === 'assistant_message') {
                var raw = frame.content || state.stream || '';
                if (onAssistant) {
                  /* `reset()` swaps the closure's `state` for a fresh one; a
                     reply still being processed must finish against the
                     state that owned its socket and touch nothing if that
                     state is gone — or it would push stale text into the
                     next session and unlock a turn that is not its own. */
                  var st = state;
                  setPhase({ kind: 'processing' });
                  /* The server's provenance for this answer rides the frame
                     (`sources`, see app/chat/sources.py + artifact_sources.py);
                     it is kept beside the text so a pane that draws sources
                     (the artifact companion) has them without a refetch. */
                  var sources = frame.sources || null;
                  Promise.resolve(onAssistant(raw)).then(function (shown) {
                    if (st !== state) return;
                    st.msgs.push(withSources({ role: 'assistant', text: shown == null ? raw : shown }, sources));
                  }, function (e) {
                    if (st !== state) return;
                    console.error(label + ': reply processing failed', e);
                    st.msgs.push(withSources({ role: 'assistant', text: raw }, sources));
                  }).then(function () {
                    if (st !== state) return;
                    /* The stream is cleared HERE, where `processing` ends,
                       not when the frame lands: the busy row keeps showing
                       the streamed text while the page post-processes the
                       reply (spec §2 — streamed text is never hidden to make
                       room for a label). The final row was pushed in the
                       step above, and the busy row goes with the phase, so
                       the reply is drawn once. */
                    st.stream = '';
                    setPhase(null);
                  });
                } else {
                  state.stream = '';
                  state.msgs.push(withSources({ role: 'assistant', text: raw }, frame.sources || null));
                  setPhase(null);
                }
              } else if (frame.type === 'done') {
                /* The turn's terminal frame. Normally the assistant_message
                   before it already unlocked the pane; a turn stopped before
                   its first token ends with `done` alone, and without this
                   the composer stayed locked until a reload. */
                if (state.phase && state.phase.kind !== 'processing') {
                  state.stream = ''; setPhase(null);
                }
              } else if (frame.type === 'activity') {
                setPhase({ kind: frame.kind, tool: frame.tool });
              } else if (frame.type === 'tool_call') {
                setPhase({ kind: 'tool', tool: frame.tool });
                /* The builder conversation reads its patch off the
                   `agent_builder_propose` call the moment it streams past —
                   the panel fills mid-turn rather than at the end. */
                if (opts.onToolCall) opts.onToolCall(frame);
              } else if (frame.type === 'question_request') {
                /* AskUserQuestion. Drawn only with something to draw — the
                   chat page drops a frame with no questions the same way. */
                if (frame.request_id && Array.isArray(frame.questions) && frame.questions.length) {
                  state.question = frame; onUpdate();
                }
              } else if (frame.type === 'question_resolved') {
                if (answered && answered.request_id === frame.request_id) answered = null;
                if (state.question && state.question.request_id === frame.request_id) {
                  state.question = null; onUpdate();
                }
              } else if (frame.type === 'question_answer_refused') {
                if (answered && answered.request_id === frame.request_id) reopenAnswered(frame, frame.reason);
              } else if (frame.type === 'error' && answered && /^concurrency_cap$/i.test(String(frame.kind || ''))) {
                reopenAnswered(frame, frame.kind);
              } else if (frame.type === 'approval_request') {
                if (frame.request_id) { state.approval = frame; onUpdate(); }
              } else if (frame.type === 'approval_resolved') {
                if (state.approval && state.approval.request_id === frame.request_id) {
                  state.approval = null; onUpdate();
                }
              } else if (frame.type === 'error') {
                // Logged as well as shown: the console keeps the whole frame
                // for whoever has devtools open, and the pane no longer needs
                // them to.
                console.error(label + ': preview engine error', frame);
                state.err = errorCopy(frame.message, frame.kind, opts.noun, frame, isReadOnly());
                state.errKind = String(frame.kind || '');
                /* The gate's word that the sender's DAILY limit is spent. The
                   page's Boundaries readout is a page-load snapshot, so it
                   may still show headroom: tell it (agents.html redraws). */
                if (/^daily_budget/i.test(state.errKind)) {
                  try { window.dispatchEvent(new CustomEvent('agnes:daily-limit-reached')); } catch (e) { /* no DOM events */ }
                }
                state.stream = ''; state.phase = null;
                /* Named for THIS submit and never persisted, or a sender
                   limit (raised before the persist): the question never
                   landed — take it back. Any other error is about the
                   answer and the question stays. */
                var names = state.pending && frame.client_msg_id && frame.client_msg_id === state.pending.id;
                if ((names && frame.persisted === false) || PRE_PERSIST_KINDS.test(String(frame.kind || ''))) {
                  takeBack(frame.client_msg_id);
                }
                onUpdate();
              } else if (frame.type === 'user_message_nack') {
                /* The server refused the turn before it ran (a companion
                   session's access gate, a sender limit): the message the
                   pane shows was never delivered, so unlock the composer and
                   say why. `reason` is the nack's kind; `kind`/`message` are
                   read too so a richer nack reads the same way an error does.
                   A nack that only says `sender_limit` after an `error`
                   frame already named WHICH limit keeps that sentence — and
                   so does a nack that only repeats the kind an `error` frame
                   already explained (a refused attachment: the authored
                   "remove it and send again" would otherwise give way to
                   "could not answer: artifact_not_found"). A nack that
                   carries its own sentence still wins. */
                console.error(label + ': message refused', frame);
                var reason = String(frame.reason || frame.kind || '');
                var msgless = !String(frame.message == null ? '' : frame.message).trim();
                var explained = reason && reason === String(state.errKind || '');
                var keep = msgless && state.err &&
                  (explained || (/^sender_limit/i.test(reason) && PRE_PERSIST_KINDS.test(String(state.errKind || ''))));
                if (!keep) {
                  state.err = errorCopy(frame.message, reason, opts.noun, frame, isReadOnly());
                  state.errKind = reason;
                }
                state.stream = ''; state.phase = null;
                takeBack(frame.client_msg_id);
                onUpdate();
              } else if (frame.type === 'user_message_ack') {
                /* Persisted: from here on a failure is the answer's, and the
                   question stays in the transcript. */
                if (state.pending && frame.client_msg_id === state.pending.id) state.pending = null;
              }
            };
            /* The row pushed at send time stood for a message the server has
               now said it never persisted: out of the transcript, back into
               the draft, and the page told (text + extra) so its composer and
               staged chip can be restored. Once per submit. A frame that
               NAMES a submit takes back only that one: a late nack for an
               earlier submit must not retract the one in flight now; a frame
               with no id (an older server) answers the pending submit. */
            function takeBack(submitId) {
              var pending = state.pending;
              if (!pending) return;
              if (submitId && submitId !== pending.id) return;
              state.pending = null;
              var row = state.msgs[pending.index];
              if (row && row.role === 'user' && row.text === pending.text) state.msgs.splice(pending.index, 1);
              if (!state.draft) state.draft = pending.text;
              /* A page that restores more than the text (the companion's
                 staged quote) takes it through `onRefused`; every other page
                 gets it back the way an unsent message comes back, through
                 its required `onHandBack` — the text was taken out of its
                 composer on Send. */
              try {
                if (opts.onRefused) opts.onRefused(pending.text, pending.extra);
                else onHandBack(pending.text);
              } catch (e) { console.error(label + ': handing the refused message back failed', e); }
            }
            /* A socket that dies BEFORE it opens has to fail the open, not
               just paint an error: the pending `send` would otherwise never
               settle (no fallback, no retry), and the dead socket would sit
               under the session key looking reusable. A socket that dies
               after opening clears itself so the next send opens afresh. */
            var opened = false, failed = false;
            function failOpen() {
              if (opened || failed) return;
              failed = true;
              closeSocket(handle);
              state.phase = null;
              var e = new Error(state.err || ((opts.noun || 'The preview') + ' could not connect.'));
              e.kind = 'socket';
              handle.done(); handle.settled = false; handle.fail(e);
            }
            ws.onerror = function () {
              if (stale()) return;
              state.err = (opts.noun || 'The preview') + ' lost its connection.';
              failOpen(); setPhase(null);
            };
            ws.onclose = function () {
              if (stale()) return;
              if (state.socket === ws && opened) {
                /* Keep `session` and `key`: the next send re-tickets the
                   same session (see open) instead of starting a new one. */
                state.socket = null;
                if (state.busy) { state.phase = null; state.stream = ''; }
                /* A card parked on a socket that is gone can never be
                   answered — its answer needs that socket. Retire it and say
                   why, or the page sits locked behind a dead question. */
                if (state.question || state.approval) {
                  state.question = null; state.approval = null;
                  state.err = (opts.noun || 'The preview') + ' lost its connection before you could answer — ' +
                    'send your message again.';
                }
              }
              failOpen(); onUpdate();
            };
            ws.onopen = function () { if (stale()) return; opened = true; handle.done(); setPhase({ kind: 'starting' }); then(); };
          }
        })
        .catch(function (err) {
          if (pendingOpen === handle) pendingOpen = null;
          if (gone() || (err && err.kind === 'cancelled')) {
            /* The pane belongs to someone else now: settle the send, touch
               nothing on screen. */
            handle.fail(err && err.kind === 'cancelled' ? err : cancelledError());
            return;
          }
          console.error(label + ': preview session failed', err);
          state.err = err.message;
          handle.fail(err);
          setPhase(null);
        });
    }

    /* The message shows the moment Send is pressed, marked `pending` (muted)
       until its frame is on the socket. It used to wait for the socket, and
       a first start on an instance can take tens of seconds: the author
       pressed Send and watched nothing happen, which is the "I thought it
       was broken" this pane was reported for. The old objection — a
       message that never got there reads as "it answered with an error" —
       is met differently now: when the open fails, or Stop is pressed
       before it, the row is REMOVED and the text handed back through
       `onHandBack`, so a message is either on the socket or back in the
       author's hands, never stranded above an error. */
    /* Returns a Promise: resolved once the frame is on the socket, rejected
       with the open error (its `status`/`kind` set, see above) when no
       session could be started. A caller that only renders can ignore it —
       the pane state already says what happened. */
    /* `extra`, when given, is spread into the frame beside `text` — the
       companion page adds a `selection` this way ({exact, prefix, suffix},
       the quote the reader staged from the framed document, which the
       server re-verifies). A call without it sends exactly the frame it
       always did. */
    function send(text, extra) {
      if (!text || state.busy) return Promise.resolve(false);
      var own = state;
      var row = { role: 'user', text: text, pending: true };
      state.msgs.push(row);
      state.draft = ''; state.err = null; state.errKind = null; state.stream = ''; state.ran = [];
      setPhase({ kind: 'resolving', label: resolveLabel });
      return new Promise(function (resolve, reject) {
        function unsent(e) {
          /* A reset swapped the state under this send: the row went with the
             old state, and the pane belongs to someone else now. */
          if (own === state) {
            var i = state.msgs.indexOf(row);
            if (i >= 0) state.msgs.splice(i, 1);
            onHandBack(text);
          }
          reject(e);
        }
        open(function () {
          if (!state.socket || state.socket.readyState !== WebSocket.OPEN) {
            state.err = 'The preview is not connected.';
            unsent(new Error(state.err));
            setPhase(null);
            return;
          }
          // Frame shape is the web-chat protocol's, not this module's — see
          // app/api/notifications_ws.py and the chat page's own sender.
          // `client_msg_id` is what the server names its refusal of THIS
          // submit with (a sender-limit nack is sent only for a frame that
          // carries one); `pending` is what a refusal takes back.
          var submitId = newSubmitId();
          state.socket.send(JSON.stringify(Object.assign({ type: 'user_msg', text: text }, extra || {}, { client_msg_id: submitId })));
          state.pending = { id: submitId, text: text, extra: extra || null, index: state.msgs.indexOf(row) };
          row.pending = false;
          /* A fresh socket is `starting` until the manager's `ready`; a
             reused one has nothing to start. */
          setPhase(state.phase && state.phase.kind === 'starting' ? state.phase : { kind: 'thinking' });
          resolve(true);
        }, unsent);
      });
    }

    /* Open the socket of the current session WITHOUT sending a turn — for
       a page that adopted a session and wants what is still happening on it:
       an answer being written (the seat's `ready` says so), a card parked on
       it (the server replays pending approvals and questions to a new seat).
       Without this an adopted session was a bare id until the next send, and
       a reload mid-answer lost the rest of the answer and every pending card.
       Resolves once the socket is open; rejects with the open error. */
    function connect() {
      return new Promise(function (resolve, reject) {
        open(function () {
          /* `onopen` moved the pane to `starting`, which is a SEND's phase
             (the sandbox is starting to answer it). A restore-only
             connection has sent nothing: it is idle unless the seat's
             `ready` says a turn is in flight — left `starting`, the
             composer stayed disabled until the next frame. */
          setPhase(null);
          resolve(true);
        }, reject);
      });
    }

    function sendFrame(frame) {
      if (!state.socket || state.socket.readyState !== WebSocket.OPEN) return false;
      state.socket.send(JSON.stringify(frame));
      return true;
    }

    /* The two card round-trips, in the web-chat protocol's own frames
       (app/api/chat.py's WebSocket handler accepts exactly these). The card
       is cleared here rather than on the engine's `*_resolved` — that frame
       follows, but a card that stays clickable until it does invites a
       second answer. */
    function answerQuestion(requestId, payload) {
      var ok = sendFrame(Object.assign({ type: 'question_answer', request_id: requestId }, payload || {}));
      if (ok) { answered = state.question; state.question = null; onUpdate(); }
      return ok;
    }
    function decideApproval(requestId, decision) {
      var ok = sendFrame({ type: 'approval_decision', request_id: requestId, decision: decision });
      if (ok) { state.approval = null; onUpdate(); }
      return ok;
    }
    /* Stop the turn in flight. The engine answers with its own end-of-turn
       frames; the pane clears on those, not here.

       Before the socket is open there is no engine to ask, and that is
       exactly when Stop matters most — a slow first start is the complaint
       this pane was built around. So a pending open is failed here instead:
       its send rejects with kind `stopped` and the message is handed back.
       The session, if one was already created, is kept (only its connecting
       socket goes), so the next send re-tickets it rather than starting a
       second conversation under the visible transcript. */
    function cancel() {
      if (pendingOpen && !(state.socket && state.socket.readyState === WebSocket.OPEN)) {
        var p = pendingOpen; pendingOpen = null;
        p.stopped = true;
        if (state.socket) {
          try { state.socket.close(); } catch (e) { /* already gone */ }
          state.socket = null;
        }
        p.fail(stoppedError());
        state.stream = ''; setPhase(null);
        return true;
      }
      return sendFrame({ type: 'cancel' });
    }

    return {
      get state() { return state; },
      setDraft: function (v) { state.draft = v; },
      /* Adopt a session the CALLER found rather than opening a new one.
         A builder conversation now belongs to the draft it is building
         (`chat_sessions.profile`), so the page can look up the one it left
         behind and hand it over here — without which reopening a draft
         started a second conversation beside the first, and the first was
         reachable only from a chat rail that deliberately no longer lists it.

         No socket is opened: this is exactly the shape `open()`'s reconnect
         branch handles (a session with no live socket under an unchanged
         key), so the next send mints a ticket for it — and a session the
         server no longer has falls through to a fresh one there, which is
         also what makes an adopted-but-expired id harmless. */
      adopt: function (session) {
        if (!session || !session.id) return;
        closeSocket();
        state.session = session;
        state.key = sessionKey ? String(sessionKey()) : null;
        state.err = null;
      },
      open: open,
      connect: connect,
      send: send,
      answerQuestion: answerQuestion,
      decideApproval: decideApproval,
      cancel: cancel,
      reset: reset,
      restart: restart,
      close: closeSocket,
    };
  }

  window.BuilderPreview = create;
  window.BuilderPreview.errorCopy = errorCopy;
  window.BuilderPreview.phaseLabel = phaseLabel;
  window.BuilderPreview.activityTrail = activityTrail;
})(window);
