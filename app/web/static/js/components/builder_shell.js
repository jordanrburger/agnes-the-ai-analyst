/* =====================================================================
 * builder_shell.js — the markup half of the builder workspace.
 *
 * Companion to css/builder.css. Together they are the shell a builder page
 * hosts: a conversation on the left that writes a configuration, the
 * configuration itself on the right, and the chrome around both.
 *
 * WHY A VIEW LIBRARY AND NOT A COMPONENT
 * --------------------------------------
 * Every view function here is pure: arguments in, HTML string out. Nothing
 * reads page state, nothing registers a listener. The host page keeps owning
 * its own state and its own event delegation. The few helpers that DO touch
 * the DOM (`prefillComposer`, `setComposerBusy`, `renderTranscript`,
 * `keepFocus`, `keepCfgScroll`) take the node to act on and nothing else.
 *
 * The alternative — a stateful `new BuilderShell(...)` that owns the
 * transcript, the dirty flag and the open section — was rejected because the
 * things being built are not alike. An agent is one server row with a scope
 * derivation behind it; a skill is a markdown body; a plugin is a zip whose
 * metadata is editable but whose contents are not; a data package writes
 * grants. Forcing one state shape on all four would either bloat the
 * component with per-type branches or push each page into pretending its
 * entity is shaped like an agent's. Sharing the VIEW gets the consistency
 * that was actually wanted — the same shell, the same affordances, the same
 * behaviour on screen — at none of that cost.
 *
 * The corollary: this file cannot enforce anything. If two builders disagree
 * about when work is saved, no rule here will catch it. That contract lives
 * in the pages and in their tests.
 *
 * LOADING
 * -------
 * Synchronously, BEFORE the page's own script — a builder page renders on
 * boot, so a `defer`ed load would leave `BuilderShell` undefined at first
 * paint. Same reason modal.js is loaded the way it is. After
 * vendor/marked.min.js and markdown_safe.js: an assistant row renders
 * through `AgnesMarkdown.render`.
 *
 * ESCAPING
 * --------
 * `BuilderShell.esc` is the one escaper. Host pages delegate to it rather
 * than keeping their own copy: two escapers on two pages is two chances for
 * one of them to be weaker, and everything flowing through here — model
 * replies, entity names, ids from a catalogue — is untrusted. Every
 * interpolation below is escaped except the ones documented as pre-built
 * HTML the caller assembled (`body`, `head`, `left`, `right`), and a
 * message row flagged `markdown`, which goes through the app's one
 * markdown sanitizer (markdown_safe.js) instead.
 * ===================================================================== */

(function (window) {
  'use strict';

  var ENTITIES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return ENTITIES[c];
    });
  }

  var CHEVRON =
    '<svg viewBox="0 0 24 24" fill="none"><path d="M5 8.5l7 7 7-7" stroke="currentColor" ' +
    'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  /* ── A numbered, collapsible configuration section ──
     `body` is pre-built HTML — the host renders what the section contains,
     because that is the part only it knows.

     `addKey`, when given, puts a "+" in the HEADER. In the header rather
     than the body so it is reachable while the section is collapsed, which
     is the state most sections are in most of the time. It sits inside a
     header that is itself a toggle; the host's delegated handler must match
     the button before the header, which `closest()` does naturally since the
     button is the inner element.

     The description leads the BODY, not the header: in a narrow pane a
     two-line sub under every collapsed title wrapped to four lines and
     crowded out the summary, and the sentence explaining a section is worth
     reading when you have opened it to act, not while scanning past it. */
  function section(o) {
    var collapsed = !!o.collapsed;
    var add = o.addKey
      ? '<button type="button" class="ag-addbtn" data-ag-add="' + esc(o.addKey) + '" ' +
        'title="Add by hand" aria-label="Add to ' + esc(o.title) + '">+</button>'
      : '';
    return (
      '<div class="ag-sec' + (collapsed ? ' collapsed' : '') + '" data-sec="' + esc(o.key) + '">' +
        '<div class="ag-sec-head" data-ag-toggle-sec="' + esc(o.key) + '" role="button" ' +
          'tabindex="0" aria-expanded="' + !collapsed + '">' +
          '<span class="ag-sec-no">' + esc(o.no) + '</span>' +
          '<div class="ag-sec-grow"><h3>' + esc(o.title) +
            (o.note ? ' <span class="ag-sec-note">' + esc(o.note) + '</span>' : '') +
          '</h3></div>' +
          '<span class="ag-sec-sum">' + esc(o.summary || '') + '</span>' + add +
          '<span class="ag-sec-chev">' + CHEVRON + '</span>' +
        '</div>' +
        '<div class="ag-sec-body">' +
          (o.sub ? '<p class="ag-sec-sub">' + esc(o.sub) + '</p>' : '') +
          (o.body || '') +
        '</div>' +
      '</div>'
    );
  }

  /* Search + live count for a pooled list. The count is a separate node so
     the host can repaint it on keystroke without rebuilding the input and
     losing the caret. */
  /* `after` is pre-built markup that rides the SAME row as the search box —
     a Filter button belongs beside the field it refines, not on a line of its
     own under it. It also has to be a flex ITEM of this row: the shared
     `.fbar-filter` is `position: relative` and its menu is pinned `right: 0`
     against it, so as a block-level element in a wrapper of its own it spanned
     the full width and threw the menu to the far edge of the modal. */
  function toolbar(o) {
    return (
      '<div class="ag-toolbar">' +
        '<input type="text" class="ag-search" data-ag-search="' + esc(o.key) + '" ' +
          'value="' + esc(o.value || '') + '" placeholder="' + esc(o.placeholder) + '" autocomplete="off">' +
        (o.after || '') +
        '<span class="ag-toolcount" data-count="' + esc(o.key) + '">' +
          esc(o.shown) + ' of ' + esc(o.total) +
        '</span>' +
      '</div>'
    );
  }

  var SLOW_HINT = 'still working — the first start on an instance is the slow one';

  /* A transcript as every builder shows it: the assistant's rows as
     markdown, the owner's as the text they typed. One rule in one place, so
     the seven shell pages cannot disagree about which rows are rendered. */
  function replies(rows) {
    return (rows || []).map(function (m) {
      return m.role === 'assistant' ? Object.assign({ markdown: true }, m) : m;
    });
  }

  /* One turn. Owner and assistant are told apart by alignment and surface,
     never by colour alone.

     `markdown: true` renders the row through `AgnesMarkdown.render` — the
     app's one markdown sanitizer, shared with /chat — into `.msg-body`, the
     chat's own typography; anything else is escaped text kept by
     `white-space: pre-wrap`. A flag per ROW, not a rule per role, because the
     busy row is sometimes the model's streamed prose and sometimes a phase
     label the page wrote. The owner's own rows are always escaped: they are
     what somebody typed, and rendering them would change what they said.
     `pending` mutes an owner row whose frame is not on the socket yet. */
  /* A page-authored line under an assistant message saying what that turn did
     to the configuration. It rides the ROW, not a single variable, so turn
     three's effect is still readable after turn seven — scrolling back
     through a conversation should reconstruct what happened to your work,
     and the model's own prose about itself cannot do that. */
  function message(m) {
    if (m.role === 'user') {
      return '<div class="ag-msg ag-msg--me' + (m.pending ? ' ag-msg--pending' : '') + '">' +
        '<div class="ag-msg-text">' + esc(m.text) + '</div></div>';
    }
    var md = m.markdown === true;
    return (
      '<div class="ag-msg' + (m.busy ? ' ag-msg--busy' : '') +
        (m.page ? ' ag-msg--page' : '') + '">' +
        '<span class="ag-msg-dot" aria-hidden="true"></span>' +
        '<div class="ag-msg-text' + (md ? ' msg-body' : '') + '">' +
          (md ? window.AgnesMarkdown.render(m.text) : esc(m.text)) +
          /* `note` is the PAGE's account of what the turn did, not the
             model's. Muted and one step smaller so it reads as a margin note
             on the message rather than a second sentence from the
             assistant. */
          (m.note ? '<span class="ag-msg-note">' + esc(m.note) + '</span>' : '') +
          /* What the turn is doing NOW, under text it already streamed — a
             tool running after the model spoke. A line of its own, escaped:
             it is the page's status, not the model's prose. */
          (m.phase ? '<span class="ag-msg-phase">' + esc(m.phase) + '</span>' : '') +
          /* Revealed by the sheet after 8 s (`.ag-msg-slow`), not by a timer:
             the row is rebuilt whenever the phase changes, so the delay
             restarts with it for free. */
          (m.slow ? '<span class="ag-msg-slow">' + SLOW_HINT + '</span>' : '') +
        '</div>' +
      '</div>'
    );
  }

  /* What the thing you are building IS — one short paragraph at the head of
     the transcript, above the opening line.

     One component, one position, every builder. It had been none of those:
     /skills wore it as a full-bleed bordered band across the workspace, the
     MCP builder as a fourth line of the configuration header, the package
     builder as a bare paragraph in the conversation, and /agents not at all.
     Three looks for one sentence is how a product stops reading as one
     product.

     The transcript is the right home. It is where a reader looks first, the
     sentence answers the same question the opening line goes on to act on,
     and it scrolls away with the conversation instead of sitting over every
     field forever — which is what a definition should do once it has been
     read. It renders UNDER the opening line (see `conversation`), not over
     it: the assistant's first message is what the reader came to act on.
     `iconSvg` is pre-built and should come from the canonical set
     (macros/_icon.html, or the skill/plugin/agent glyphs the Library and the
     builders already share); `accent` tints the tile to the entity kind
     (--ds-kind-*), defaulting to the assistant accent. */
  /* `check-circle` from the canonical set (macros/_icon.html). Exported so the
     progress lines on /skills and the MCP builder mark "settled" with the same
     glyph the rest of the UI marks it with. */
  var TICK_SVG = '<span class="ag-prog-tick" aria-hidden="true">' +
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round">' +
    '<circle cx="12" cy="12" r="9"/><path d="m8.5 12 2.5 2.5 4.5-4.5"/></svg></span>';

  function about(o) {
    if (!o || !o.html) return '';
    var tile = o.iconSvg
      ? '<span class="ag-about-ico' + (o.accent ? ' ag-about-ico--' + esc(o.accent) : '') +
        '" aria-hidden="true">' + o.iconSvg + '</span>'
      : '';
    return '<div class="ag-about">' + tile + '<div class="ag-about-body">' + o.html + '</div></div>';
  }

  /* The transcript. `rows` is the whole thing the host wants shown, opening
     line included — this does not prepend one, because what a builder opens
     with is the most page-specific sentence on the screen. `about` is
     pre-built (see above) and sits after the FIRST message — under the
     opening line, not above it — falling back to the head of an empty
     transcript, which is the no-model case where there is no opening line to
     sit under. */
  function conversation(o) {
    var rows = (o.rows || []).slice();
    if (o.busy) rows.push({ role: 'assistant', text: o.busyText || 'Thinking…', busy: true });
    var msgs = rows.map(message);
    var html = o.about
      ? (msgs.length ? msgs[0] + o.about + msgs.slice(1).join('') : o.about)
      : msgs.join('');
    /* `cards` is pre-built markup (question / approval, below) that sits
       after the last message — where the turn is parked, and where the
       reader's eye already is. */
    if (o.cards) html += o.cards;
    if (o.err) html += '<div class="ag-conv-err">' + esc(o.err) + '</div>';
    return '<div class="ag-conv" id="' + esc(o.id) + '" role="region" tabindex="0" aria-label="Conversation"><div class="ag-conv-in">' + html + '</div></div>';
  }

  /* Which part of a streaming reply to show. The engine-backed builders'
     trailers (`builder_patch`, `next_actions`) stream after the prose; a
     half-open fence would draw as a code block that then vanishes, and the
     patch is for the panel, not the transcript. Cut at the first opener of
     either, then at a lone half-open fence at the end — the same rule the
     chat page applies (`_streamingSafeText`). */
  function visibleStream(text) {
    var s = String(text == null ? '' : text);
    var i = s.search(/```(builder_patch|next_actions)/i);
    if (i >= 0) s = s.slice(0, i);
    var lastFence = s.lastIndexOf('```');
    if (lastFence >= 0 && (s.split('```').length - 1) % 2 === 1) s = s.slice(0, lastFence);
    return s;
  }

  /* An AskUserQuestion card. `sel` is the page's answer state —
     { selected: {qi: [labels]}, other: {qi: text} } — because the shell is
     pure: it draws the picks the host holds, and the host delegates on the
     data-* attributes here. One card per turn at most (the engine raises the
     next only once this one is answered), so the ids are per question index. */
  function question(frame, sel) {
    sel = sel || { selected: {}, other: {} };
    var qs = (frame && frame.questions) || [];
    var html = '<div class="ag-q" data-ag-q="' + esc(frame.request_id) + '" role="group" aria-label="The assistant has a question">';
    qs.forEach(function (q, qi) {
      var picked = sel.selected[qi] || [];
      html += '<div class="ag-q-one">' +
        (q.header ? '<div class="ag-q-head">' + esc(q.header) + '</div>' : '') +
        '<div class="ag-q-text">' + esc(q.question || '') + '</div><div class="ag-q-opts">';
      (q.options || []).forEach(function (o) {
        var on = picked.indexOf(o.label) >= 0;
        html += '<button type="button" class="ag-q-opt' + (on ? ' is-on' : '') + '" aria-pressed="' + on + '" ' +
          'data-ag-qopt="' + esc(qi) + '" data-ag-qlabel="' + esc(o.label) + '">' + esc(o.label) +
          (o.description ? '<span class="ag-q-desc">' + esc(o.description) + '</span>' : '') + '</button>';
      });
      html += '<input type="text" class="ag-q-other" maxlength="2000" placeholder="Other…" ' +
        'data-ag-qother="' + esc(qi) + '" value="' + esc(sel.other[qi] || '') + '"></div></div>';
    });
    if (frame.refusal) html += '<div class="ag-conv-err" role="alert">' + esc(frame.refusal) + '</div>';
    html += '<div class="ag-q-acts">' +
      '<button type="button" class="cc-btn cc-btn--primary" data-ag-qsubmit>Answer</button>' +
      '<button type="button" class="cc-btn" data-ag-qdismiss>Skip</button></div></div>';
    return html;
  }

  function pickOption(frame, sel, qi, label) {
    var q = ((frame && frame.questions) || [])[qi] || {};
    var cur = sel.selected[qi] || [];
    if (q.multiSelect) {
      sel.selected[qi] = cur.indexOf(label) >= 0 ? cur.filter(function (l) { return l !== label; }) : cur.concat([label]);
    } else {
      sel.selected[qi] = cur[0] === label ? [] : [label];
      sel.other[qi] = '';
    }
  }

  function questionAnswers(frame, sel) {
    var answers = {};
    ((frame && frame.questions) || []).forEach(function (q, i) {
      var other = (sel.other[i] || '').trim(), picked = sel.selected[i] || [];
      var val = other || picked.join(', ');
      if (val) answers[q.question] = val;
    });
    return answers;
  }

  /* An approval card — a tool the engine will not run unasked. The builder
     profile only needs read-only tools, so this is rare; but a turn parked
     on a card nobody can see would be worse than a card.

     An artifact tool's card carries a server-built `preview` (TEAG-374):
     it then shows the same readable body /chat draws
     (components/approval_preview.js + css/approval_preview.css) and keeps
     the raw command behind "Technical details". The shared component builds
     DOM — every string a text node, the one Markdown body through
     AgnesMarkdown — which is serialised here, so this view stays
     HTML-string-out like the rest of the shell. Without the component, a
     document or a preview it can describe, the plain card stays. */
  function approvalPreview(frame) {
    var api = window.ArtifactApprovalPreview;
    var p = frame.preview;
    if (!api || !window.document || !p || typeof p !== 'object') return null;
    var described = api.describe(p, { brand: 'The assistant' });
    if (!described) return null;
    var md = window.AgnesMarkdown;
    var node = api.render(p, {
      // The builder's speaker is its assistant, and this page has no
      // instance brand to name it by.
      brand: 'The assistant',
      renderMarkdown: md ? function (t) { return md.render(t); } : undefined,
    });
    var lead = node.querySelector ? node.querySelector('.cloud-chat-approval-preview-lead') : null;
    if (lead) lead.remove();
    return { question: api.question(described.sentence), kind: p.kind, html: node.outerHTML };
  }

  function approval(frame) {
    var api = window.ArtifactApprovalPreview;
    var plan = typeof frame.plan === 'string' ? frame.plan.trim() : '';
    var tool = api ? api.plainTool(frame.tool) : String(frame.tool || '').replace(/^mcp__.+?__/, '');
    var readable = plan ? null : approvalPreview(frame);
    var labels = api
      ? api.buttons(plan ? 'plan' : tool, readable && readable.kind)
      : { allow: 'Allow', deny: 'Deny', danger: false };
    var question = plan ? 'Start working from this plan?'
      : readable ? readable.question
        : tool === 'Bash' ? 'Run this command?'
          : tool ? 'Allow the assistant to use \u201c' + tool + '\u201d?' : 'Allow the assistant to continue?';
    var command = frame.command ? '<pre class="ag-appr-cmd">' + esc(frame.command) + '</pre>' : '';
    var body = plan ? '<pre class="ag-appr-cmd">' + esc(plan) + '</pre>'
      : readable ? readable.html +
          (command ? '<details class="ag-appr-details"><summary>Technical details</summary>' + command + '</details>' : '')
        : command + (frame.reason ? '<div class="ag-q-text">' + esc(frame.reason) + '</div>' : '');
    return '<div class="ag-appr" data-ag-appr="' + esc(frame.request_id) + '" role="group" aria-label="' + esc(question) + '">' +
      '<div class="ag-appr-question">' + esc(question) + '</div>' + body +
      '<div class="ag-q-acts">' +
      '<button type="button" class="cc-btn ' + (labels.danger ? 'cc-btn--danger' : 'cc-btn--primary') + '" data-ag-approve="allow">' + esc(labels.allow) + '</button>' +
      '<button type="button" class="cc-btn" data-ag-approve="deny">' + esc(labels.deny) + '</button></div></div>';
  }

  /* Shown once when a page could not open a chat session and switched to
     its one-shot transport. Says what changes for the reader, not why —
     the why (no grant, chat off, engine down) is in the console and is the
     admin's to fix. */
  function fallbackNotice() {
    return '<div class="ag-note">Answering without the chat engine — replies will not stream and the ' +
      'assistant cannot ask you questions. Everything else works the same.</div>';
  }

  /* Run a full re-render without throwing away where the reader was in the
     configuration column.

     Every builder rebuilds its whole view for changes a partial render cannot
     express — picking a tone, switching a mode — and that replaces the
     `.ag-cfg-body` node, so its scrollTop resets to 0. Clicking a tone chip
     two thirds of the way down the panel threw you back to the top, which is
     the sort of thing that makes a form feel like it is fighting you.
     Section collapse already avoids this by mutating in place; this covers
     everything that genuinely has to re-render. */
  function keepCfgScroll(id, write) {
    var before = document.getElementById(id);
    var top = before ? before.scrollTop : 0;
    write();
    if (!top) return;
    var after = document.getElementById(id);
    if (after) after.scrollTop = top;
  }

  /* An empty transcript's placeholder — centred in the scroll area. `icon`
     is pre-built SVG. */
  function conversationEmpty(o) {
    return (
      '<div class="ag-conv" id="' + esc(o.id) + '" role="region" tabindex="0" aria-label="Conversation"><div class="ag-conv-in">' +
        '<div class="ag-conv-empty">' +
          '<span class="ag-conv-empty-ring">' + (o.icon || '') + '</span>' +
          '<span>' + esc(o.text) + '</span>' +
        '</div>' +
      '</div></div>'
    );
  }

  /* Chips + input. `chips` are suggested replies, shown only when there is
     something to suggest. */
  /* The paperclip. Ghost, inside the input box and mirrored against the send
     button, so a composer with nothing attached is exactly as tall as one
     without the feature — the pane below a transcript cannot afford a
     permanent extra row for an affordance most turns do not use. */
  var CLIP_SVG =
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
    '<path d="M20 11.5 12.4 19a4.6 4.6 0 0 1-6.5-6.5l7.7-7.7a3.1 3.1 0 1 1 4.4 4.4l-7.6 7.6a1.6 1.6 0 0 1-2.2-2.2l6.9-6.9" ' +
    'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  /* One attached file, above the composer.
     It stands IN PLACE OF the suggestion chips rather than beside them (see
     `composer`): the author has just handed over something specific, and
     "Add a worked example" under it is a prompt about a different
     conversation. One row either way — this pane sits next to a dense panel
     and cannot grow a third. */
  function attachedChip(f) {
    return '<div class="ag-attached">' +
      '<span class="ag-attached-ico">' + CLIP_SVG + '</span>' +
      '<span class="ag-attached-txt">' +
        '<span class="ag-attached-name" title="' + esc(f.name) + '">' + esc(f.name) + '</span>' +
        (f.meta ? '<span class="ag-attached-meta">' + esc(f.meta) + '</span>' : '') +
        /* The promise that makes this door safe to use, said BEFORE the turn
           rather than discovered from its result. It was stated in exactly
           one place — the drag-over label on the pane — visible only mid-drag
           and only to someone who dragged rather than clicking the clip. */
        (f.note ? '<span class="ag-attached-note">' + esc(f.note) + '</span>' : '') +
      '</span>' +
      '<button type="button" class="ag-attached-rm" data-ag-attach-rm="' + esc(f.kind || '') + '" ' +
        'aria-label="Remove ' + esc(f.name) + '">&times;</button>' +
    '</div>';
  }

  /* The row above the input, in a container of its own that is ALWAYS
     rendered (empty when there is nothing to offer) — so a page can swap
     this row alone, by `data-ag-chips`, without touching the textarea the
     author may be typing in. An attached file replaces the chips. Both are
     "what happens next" under one input, and stacking them is how this pane
     ends up taller than the transcript it belongs to. */
  function composerChips(o) {
    var att = o.attach || null;
    var inner = '';
    if (att && att.file) {
      inner = attachedChip({ name: att.file.name, meta: att.file.meta, note: att.file.note, kind: o.kind });
    } else if (o.chips && o.chips.length) {
      inner = o.chips.map(function (c) {
        /* The accessible name says it fills the box rather than sends it —
           the visible label is the sentence itself, which on its own reads
           like a command. Unconditional now: every builder pre-fills. It used
           to be opt-in (`o.prefillChips`) because the MCP builder, the package
           drawer and the semantic-model builder still fired a turn on click,
           and promising a screen-reader user that the button fills a box was
           a lie on those three. `prefillChips` is still accepted and ignored
           so a caller passing it is not a breaking change. */
        return '<button type="button" class="ag-chip" data-ag-chip="' + esc(c) + '"' +
          ' aria-label="Put \u201c' + esc(c) + '\u201d in the message box"' +
          '>' + esc(c) + '</button>';
      }).join('');
    }
    return '<div class="ag-chips" data-ag-chips="' + esc(o.kind) + '">' + inner + '</div>';
  }

  /* The composer is in ONE of four states, never a combination of flags:

       idle      — type and send.
       busy      — a turn is in flight. The textarea stays ENABLED (the author
                   can write the next message while the agent works; Enter
                   does nothing until the turn ends, which is the page's
                   rule) and Send becomes Stop.
       locked    — there is nothing to talk to yet (an un-named agent, an
                   empty skill body): disabled, with the reason as the
                   placeholder.
       readonly  — "you cannot send, but this is still your text": a
                   DISABLED textarea is not selectable in Chrome, so a message
                   restored into one after a failure would be visible and
                   impossible to copy back out. Send is disabled.

     It used to be `busy` + `readOnly` + `stoppable`, and `busy` carried two
     meanings — "a turn is running" and "not usable yet" — which is why
     `stoppable` had to exist to keep a Stop button off a pane with nothing to
     stop. An unknown state throws: a typo would otherwise render a live
     composer on a pane that must not send. */
  var COMPOSER_STATES = ['idle', 'busy', 'locked', 'readonly'];

  function composer(o) {
    var state = o.state;
    if (COMPOSER_STATES.indexOf(state) < 0) {
      throw new Error('BuilderShell.composer: unknown state ' + JSON.stringify(state) +
        ' (one of ' + COMPOSER_STATES.join(', ') + ')');
    }
    var att = o.attach || null;
    var noSend = state === 'locked' || state === 'readonly';
    /* Off while a turn is in flight AND while one file is already attached:
       the turn carries one (MAX_ATTACHMENTS server-side), and a control that
       opens a picker whose result is then dropped is worse than one that says
       it is full. */
    var clip = att
      ? '<button type="button" class="ag-attach" data-ag-attach="' + esc(o.kind) + '"' +
          (state !== 'idle' || att.file ? ' disabled' : '') +
          ' aria-label="' + esc(att.label || 'Attach a file') + '"' +
          ' title="' + esc(att.file ? 'One file at a time' : (att.label || 'Attach a file')) + '">' +
          CLIP_SVG + '</button>'
      : '';
    return (
      '<div class="ag-comp"><div class="ag-comp-in">' + composerChips(o) +
        /* `data-busy` selects which of the two buttons shows (builder.css).
           Both are always in the markup so a turn starting or ending is one
           attribute (`setComposerBusy`), never a rebuild of the box the
           author is typing in. */
        '<div class="ag-comp-box"' + (state === 'busy' ? ' data-busy' : '') + '>' + clip +
          '<textarea rows="1" data-ag-comp="' + esc(o.kind) + '" ' +
            'aria-label="' + esc(o.label || 'Message') + '" ' +
            'placeholder="' + esc(o.placeholder) + '"' +
            (state === 'locked' ? ' disabled' : '') + (state === 'readonly' ? ' readonly' : '') + '>' +
            esc(o.value || '') + '</textarea>' +
          /* The chat's own send control: a circular icon button carrying the
             up-arrow glyph, with the name on `aria-label` rather than in
             visible text (chat.html → .cloud-chat-send-btn). A labelled
             "Send →" pill next to a round arrow on the neighbouring page is
             two send buttons in one product. */
          /* While a turn runs, Send becomes Stop. One control in one place:
             a disabled Send plus a separate Stop elsewhere would be two
             answers to "can I get out of this", and the author is looking at
             this corner already. */
          '<button type="button" class="ag-send ag-send--stop" data-ag-stop="' + esc(o.kind) + '" ' +
            'aria-label="Stop">' +
            '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
            '<rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor"/></svg></button>' +
          '<button type="button" class="ag-send" data-ag-send="' + esc(o.kind) + '"' +
            (noSend ? ' disabled' : '') + ' aria-label="Send">' +
            '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
            '<path d="M12 19V5M6 11l6-6 6 6" stroke="currentColor" stroke-width="2.2" ' +
            'stroke-linecap="round" stroke-linejoin="round"/></svg></button>' +
        '</div>' +
      '</div></div>'
    );
  }

  /* A turn started or ended: flip which button shows, and nothing else. The
     textarea — and whatever the author has typed into it, and the caret —
     is not touched. */
  function setComposerBusy(root, kind, busy) {
    var el = (root || document).querySelector('[data-ag-comp="' + kind + '"]');
    var box = el && el.closest('.ag-comp-box');
    if (box) box.toggleAttribute('data-busy', !!busy);
  }

  /* Swap one element — a transcript, a note line — for freshly rendered
     markup, in place. The update path of a live pane: a streamed token
     replaces the transcript and leaves the composer beside it alone. A pane
     that is not mounted is not an error; the next full render draws it. */
  function renderTranscript(root, id, html) {
    var el = (root || document).querySelector('[id="' + id + '"]');
    if (el) keepFocus(function () { el.outerHTML = html; });
  }

  /* Run a full re-render without taking the caret. A tab or agent switch,
     or a late load landing, rebuilds a pane wholesale; if the author was in
     a composer or a configuration field, the same control in the new markup
     gets the focus and the selection back. Identity is the control's
     `data-ag-comp` / `data-ag-field`, since the node itself is new. */
  var FOCUS_KEYS = ['data-ag-comp', 'data-ag-field'];
  function keepFocus(fn) {
    var el = document.activeElement;
    var sel = null;
    for (var i = 0; el && el.getAttribute && i < FOCUS_KEYS.length; i++) {
      var v = el.getAttribute(FOCUS_KEYS[i]);
      if (v !== null) { sel = '[' + FOCUS_KEYS[i] + '="' + v + '"]'; break; }
    }
    var isConv = !sel && !!el && !!el.classList && el.classList.contains('ag-conv') && !!el.id;
    if (isConv) sel = '.ag-conv[id="' + el.id + '"]';
    var start = sel ? el.selectionStart : null, end = sel ? el.selectionEnd : null;
    var out = fn();
    if (sel && !document.contains(el)) {
      var next = document.querySelector(sel);
      if (next && !next.disabled) {
        next.focus(isConv ? { preventScroll: true } : undefined);
        if (typeof start === 'number') {
          try { next.setSelectionRange(start, end); } catch (e) { /* not a text input */ }
        }
      }
    }
    return out;
  }

  /* ── The Preview pane ──
     ONE view for every page that previews a live session — /agents and
     /skills rendered near-copies of it, and every fix had to be made twice.
     `pv` is a BuilderPreview's state; the page supplies only what it alone
     knows. Returns the three parts separately because they update
     separately: `transcriptHtml` (id `o.id`) and `noteHtml` (id
     `o.id + '-note'`) are swapped on every update through
     `renderTranscript`, while `composerHtml` is mounted once and only ever
     flipped with `setComposerBusy`.

       o.id          transcript element id
       o.icon        pre-built SVG for the empty state
       o.emptyText   what an empty, unlocked preview says
       o.greeting    the agent's authored greeting ('' for none) — rendered
                     as the transcript's first assistant row, never sent and
                     never in `pv.msgs` (the model is told it greeted, server
                     side; see build_profile)
       o.noteText    the note line's sentence about what this session is
       o.stale       the configuration changed since this session opened
       o.placeholder the composer's placeholder
       o.locked      null, or {text, placeholder} when there is nothing to
                     preview yet — the composer is locked and says why */
  function previewPane(o) {
    var pv = o.pv;
    if (o.locked) {
      return {
        transcriptHtml: conversationEmpty({ id: o.id, icon: o.icon, text: o.locked.text }),
        noteHtml: '',
        composerHtml: composer({ kind: 'preview', value: '', placeholder: o.locked.placeholder, state: 'locked' }),
      };
    }
    var rows = [];
    if (o.greeting.trim()) rows.push({ role: 'assistant', text: o.greeting, markdown: true });
    pv.msgs.forEach(function (m) {
      rows.push(m.role === 'user'
        ? { role: 'user', text: m.text, pending: !!m.pending }
        : { role: 'assistant', text: m.text, markdown: true });
    });
    /* One streaming convention for every pane: the stream shows IN the busy
       row, and until it starts the row says which phase the turn is in. A
       tool that starts after the model has already said something keeps its
       label, as a status line under the text — a turn that writes a sentence
       and then runs a query must not look idle while the query runs. */
    var cards = (pv.question ? question(pv.question, o.qSel) : '') +
                (pv.approval ? approval(pv.approval) : '');
    if (pv.busy && cards) {
      var said = visibleStream(pv.stream);
      if (said) rows.push({ role: 'assistant', text: said, markdown: true });
    } else if (pv.busy) {
      var streamed = visibleStream(pv.stream);
      var label = window.BuilderPreview.phaseLabel(pv.phase);
      var trail = window.BuilderPreview.activityTrail(pv.ran);
      var running = pv.phase.kind === 'tool' || pv.phase.kind === 'tool_input' ? label : '';
      rows.push(streamed
        ? { role: 'assistant', text: streamed, markdown: true, busy: true,
            phase: [running, trail].filter(Boolean).join(' · ') }
        : { role: 'assistant', text: [label, trail].filter(Boolean).join(' · '), busy: true, slow: true });
    }
    var transcript = rows.length || pv.err || cards
      ? conversation({ id: o.id, rows: rows, err: pv.err, cards: cards })
      : conversationEmpty({ id: o.id, icon: o.icon, text: o.emptyText });
    return {
      transcriptHtml: transcript,
      noteHtml: previewNote(o),
      composerHtml: composer({
        kind: 'preview', value: pv.draft, placeholder: o.placeholder, state: pv.busy ? 'busy' : 'idle',
      }),
    };
  }

  /* The line under the preview transcript. Both of its sentences are ALWAYS
     in the markup, stacked in one grid cell, and `data-stale` picks which is
     visible — so the line is as tall as the taller of the two whichever
     shows, and the banner appearing on a keystroke in the configuration can
     never shift the transcript above it. Restart sits in both: the stale
     sentence's only answer is to restart.

     The answers render here as markdown, but the full chat page still has
     the rest of the renderer — tool cards, charts, result previews — so the
     link opens the same session there rather than reimplementing it. */
  function previewNote(o) {
    var pv = o.pv;
    var restart = '<button type="button" class="ag-live-restart" data-ag-restart="preview">Restart preview</button>';
    var restartable = !!(pv.session || pv.msgs.length);
    var full = pv.session
      ? ' <a href="/chat?session=' + encodeURIComponent(pv.session.id) + '">Open in full chat →</a>'
      : '';
    /* The link rides both sentences: the session it opens is the same one,
       stale or not, and a banner is no reason to lose the way to it. */
    return '<p class="ag-live-note" id="' + esc(o.id) + '-note"' + (o.stale ? ' data-stale' : '') + '>' +
      '<span class="ag-live-note-std">' + esc(o.noteText) + full + (restartable ? ' ' + restart : '') + '</span>' +
      '<span class="ag-live-note-stale">Configuration changed since this preview started.' + full + ' ' + restart + '</span>' +
    '</p>';
  }

  /* The Create | Preview switch. */
  function tabs(o) {
    return (
      '<div class="ag-tabs"><div class="ag-tabs-in" role="tablist">' +
        o.tabs.map(function (t) {
          return '<button type="button" class="ag-tab" role="tab" data-ag-tab="' + esc(t.id) + '" ' +
            'aria-selected="' + (t.id === o.active) + '">' + esc(t.label) + '</button>';
        }).join('') +
      '</div></div>'
    );
  }

  /* The header strip: leave, identity, state, act. `actions` is pre-built —
     which verbs belong there depends on where the thing is in its life, and
     that is the host's call. */
  /* `badge` is pre-built HTML shown between the back link and the title —
     for what the thing IS, when that is fixed for the session rather than
     configurable. /skills puts the entity type there: it is identity, not
     configuration, and a whole panel section spent re-asking a question the
     "+ Add" menu already answered was the least useful card in the most
     valuable slot. Optional, so the agent builder is unaffected. */
  function head(o) {
    /* `titleHtml` REPLACES the heading block, rather than filling the <h2> —
       /skills hangs a menu off its title, and the <h2> clips its own overflow
       to ellipsise a long name, which swallowed the popup. A host that wants
       a control there owns the whole block; pages that pass only `title` get
       the plain heading. */
    var titleBlock = o.titleHtml || '<h2 id="' + esc(o.titleId) + '">' + esc(o.title) + '</h2>';
    return (
      '<div class="ag-build-head">' +
        '<button type="button" class="ag-back" data-ag-back>← ' + esc(o.backLabel) + '</button>' +
        (o.badge ? '<div class="ag-build-badge">' + o.badge + '</div>' : '') +
        '<div style="min-width:0;flex:1">' + titleBlock + '</div>' +
        '<div class="ag-build-actions" id="' + esc(o.actionsId) + '">' + (o.actions || '') + '</div>' +
      '</div>' +
      /* One alert region, directly under the header and above the workspace.
         Refusals landed in three different places across the builders — one of
         them the bottom of a scrolling form, while the button that caused it
         had been moved to the header. Pre-built HTML, host-owned; a page that
         passes no `alertsId` renders nothing. */
      (o.alertsId ? '<div class="ag-alerts" id="' + esc(o.alertsId) + '">' + (o.alerts || '') + '</div>' : '')
    );
  }

  /* The two panes. `left` and `right` are pre-built. Equal width by the
     sheet — the configuration is the source of truth, not a sidebar
     summarising the chat, and it is sized to say so. */
  function workspace(o) {
    return (
      '<div class="ag-work">' +
        '<div class="ag-pane">' + (o.left || '') + '</div>' +
        '<div class="ag-pane ag-pane--cfg">' +
          /* `cfgAside` is a second line under the title — for the one thing a
             builder has to say ABOUT the configuration rather than in it:
             how much of it is still open. It rode inside the body as a boxed
             card, which made the first thing in the column a status widget
             instead of the first field. Optional and pre-built; a pane that
             passes none renders exactly as before. */
          '<div class="ag-cfg-head">' +
            '<div class="ag-cfg-head-main"><h3>' + esc(o.cfgTitle) + '</h3>' +
              '<p>' + esc(o.cfgSub) + '</p></div>' +
            (o.cfgAside || '') +
          '</div>' +
          '<div class="ag-cfg-body" id="' + esc(o.cfgBodyId) + '">' + (o.cfg || '') + '</div>' +
        '</div>' +
      '</div>'
    );
  }

  /* The pooled-ingredient picker, over the app-wide modal surface rather
     than a private overlay. A detour from building, so it ends by returning
     you where you were. `rows` and `foot` are pre-built.

     `controls` is an OPTIONAL pre-built strip under the search box, for a
     picker whose pool is too big to work with a substring match alone — the
     package builder slices ~500 registered tables by source, by query mode
     and by "in no package yet". A caller that passes none renders exactly as
     before, so the other pickers are untouched. */
  function picker(o) {
    return (
      '<div class="modal-backdrop is-open" data-ag-pick-backdrop>' +
        /* `ag-pick--fill` fixes the card's height so FILTERING cannot resize
           it. Without it the card sizes to its rows: narrowing 22 results to
           2 collapsed the dialog by several hundred pixels, moving the search
           box, the chips and Done out from under the pointer that was still
           using them. Only for a pool big enough to overflow the card in the
           first place — a five-row picker held at 86vh would be mostly empty
           space, which is the same mistake in the other direction. */
        '<div class="modal-card ag-pick' + ((o.total || 0) > 8 ? ' ag-pick--fill' : '') +
          '" role="dialog" aria-modal="true" aria-label="' + esc(o.title) + '">' +
          '<div class="ag-pick-head">' +
            '<div><h3>' + esc(o.title) + '</h3><p class="sub">' + esc(o.sub) + '</p></div>' +
            '<button type="button" class="ag-pick-x" data-ag-pick-close aria-label="Close">✕</button>' +
          '</div>' +
          /* `bar` replaces the shell's own search+count with a caller-built
             one. The package builder's table picker browses a REGISTRY —
             hundreds of rows across several sources — so it drives the
             product's shared filter toolbar (filter_toolbar.js: search,
             Filter menu, chips, sort) rather than a substring box. Every
             other picker passes nothing and renders exactly as before. */
          (o.bar || toolbar({ key: o.key, placeholder: o.searchPlaceholder,
                              shown: o.shown, total: o.total, value: o.query,
                              after: o.toolbarExtra })) +
          (o.controls || '') +
          '<div class="ag-pick-rows ag-rows" data-rows="' + esc(o.key) + '">' + (o.rows || '') + '</div>' +
          '<div class="ag-note">' + (o.foot || '') + '</div>' +
          '<div class="modal-actions">' +
            '<button type="button" class="btn btn-primary" data-ag-pick-close>Done</button>' +
          '</div>' +
        '</div>' +
      '</div>'
    );
  }

  /* The engine badge, in the shell rather than per page.

     Every turn endpoint reports which engine answered it (`engine` in the
     response — see app/api/builder_core.py), because a scripted stand-in that
     looks identical to the real thing is a lie the product tells every day
     someone runs it locally. Two of the four builders rendered that and two
     dropped it on the floor, which is the same failure one tier up: the badge
     existed and the instance still could not be trusted to say so. One
     implementation, so a builder cannot forget. */
  function engineNotice(engine) {
    if (engine !== 'stub') return '';
    return (
      '<div class="ag-note ag-note--warn">Scripted stand-in — no AI credential is configured (or ' +
      '<code>AGNES_BUILDER_STUB</code> is set), so the replies are canned. The panel and Save ' +
      'work normally.</div>'
    );
  }

  /* ── One turn, for every builder that has a conversation ──────────────
     The shell said it "cannot enforce anything… that contract lives in the
     pages and in their tests", and four pages then proved it: two capped the
     message and trimmed the transcript and two did not, two restored a failed
     message and two lost it, two latched a no-model state and two kept
     inviting. Every one of those is POLICY, not markup, and none of it needs
     the DOM — so it can live here without the shell growing state.

     This function still reads no page state and touches no DOM. It takes the
     turn, applies the caps the endpoint enforces, and either resolves with the
     body or rejects with an error already carrying `kind` and a sentence the
     page can show. What to DO about each kind — restore the composer, latch a
     banner, pop the optimistic row — stays with the page, because that is
     state.

     `MAX_*` mirror app/api/builder_core.py. The mirror tests pin them. */
  var MAX_MSG_CHARS = 20000;
  var MAX_HISTORY = 40;
  var TURN_TIMEOUT_MS = 60000;

  function clipMsg(t) {
    t = t || '';
    var points = Array.from(t);
    return points.length > MAX_MSG_CHARS ? points.slice(0, MAX_MSG_CHARS).join('') : t;
  }

  /* Trim a transcript to what the server will actually replay. A page that
     uploads everything while the prompt reads the last N leaves the model
     silently missing the start of a conversation still on screen — which
     reads as the assistant being careless rather than as a limit. */
  function trimHistory(rows) {
    var list = rows || [];
    return list.length > MAX_HISTORY ? list.slice(-MAX_HISTORY) : list;
  }

  /* The turn currently in flight, or null. One at a time per page — every
     builder disables its composer while one runs. */
  var _active = null;

  /* End the turn in flight. The promise rejects with kind `stopped`, which
     each page already treats like any other failure: message and attachment
     handed back, composer live again. */
  function abortTurn() {
    if (_active && _active.ctl) { _active.stopped = true; _active.ctl.abort(); return true; }
    return false;
  }

  /* Put a suggestion in the composer instead of sending it.
     Every builder rendered its chips as one-click sends of the MODEL'S own
     sentence under the author's name. The chat removed that after two live
     incidents in two days — one reader reported "Agnes made up a query from
     me. This was not my query" — and the builders kept it. It matters more
     here, not less: a builder chip like "Shorten the body" rewrites the
     panel. Measured on a real draft, one click cut 412 characters to 113 and
     removed five business rules, with the field off-screen.

     The shortcut survives: the text lands in the box with the cursor after
     it, and Enter sends. What changes is that the author sees the sentence
     before it becomes theirs. Returns the text so a caller can keep its own
     draft state in step. */
  function prefillComposer(root, kind, text) {
    var el = (root || document).querySelector('[data-ag-comp="' + kind + '"]');
    if (!el) return text;
    el.value = text;
    el.focus();
    try { el.setSelectionRange(el.value.length, el.value.length); } catch (e) { /* not a text input */ }
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 140) + 'px';
    return text;
  }

  function turnError(kind, message) {
    var e = new Error(message);
    e.kind = kind;
    return e;
  }

  function turn(o) {
    var text = o.message || '';
    /* Refused HERE, with the author's text still in their hands. Sending it
       earned a validation error whose `detail` is an ARRAY, so `hint`/`kind`
       were both undefined and the page blamed the assistant for a paste. */
    var textLength = Array.from(text).length;
    if (textLength > MAX_MSG_CHARS) {
      return Promise.reject(turnError(
        'too_long',
        'That message is ' + textLength + ' characters and the limit is ' + MAX_MSG_CHARS +
        '. Shorten it, or put the long part in the configuration on the right.'
      ));
    }

    var ctl = window.AbortController ? new window.AbortController() : null;
    var timedOut = false;
    var ms = o.timeoutMs || TURN_TIMEOUT_MS;
    var timer = window.setTimeout(function () { timedOut = true; if (ctl) ctl.abort(); }, ms);
    /* The handle behind `abortTurn`. Until now the only way out of a turn was
       to wait the deadline out with a dead composer and no control — and the
       controller that could end it early already existed, unreachable. */
    _active = { ctl: ctl, stopped: false };

    var body = o.body || {};
    if (body.history) body.history = trimHistory(body.history);

    return window.fetch(o.url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      signal: ctl ? ctl.signal : undefined,
      body: JSON.stringify(body),
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (payload) {
        if (r.ok) return payload;
        var d = (payload && payload.detail) || {};
        if (r.status === 422 || Array.isArray(d)) {
          throw turnError('too_long',
            'This conversation carries more text than one turn can send. Shorten your last ' +
            'message, or start a fresh one — the configuration keeps your work.');
        }
        if (d.kind === 'builder_llm_unavailable') {
          throw turnError('llm_unavailable', d.hint || 'No AI credential is configured on this instance.');
        }
        /* `d.kind` is an internal slug — "internal", "unknown_type". It went
           out as the visible message whenever the server sent no hint, so an
           HTTP 500 rendered as the single word "internal". It stays as the
           `kind` the page branches on; what the author reads is a sentence. */
        throw turnError(d.kind || 'http',
          d.hint || d.message ||
          ('The assistant could not answer (the server said ' + r.status +
           (d.kind ? ', ' + d.kind : '') + '). Your message is still here — try again, ' +
           'or fill the configuration on the right by hand.'));
      });
    }).catch(function (e) {
      if (timedOut) {
        throw turnError('timeout',
          'That turn took longer than ' + Math.round(ms / 1000) + ' seconds and was given up on. Try again.');
      }
      if (_active && _active.stopped) {
        throw turnError('stopped', 'Stopped. Nothing was changed.');
      }
      if (e && e.kind) throw e;
      /* A network failure arrives as a raw `TypeError: Failed to fetch` and
         used to be rendered verbatim — a JS exception shown to an author as
         if it were an answer. It is the one failure they can actually act
         on, so it says so, and says their work is still here.
         NARROWED to that case: the catch-all also swallowed a parse failure
         on a 200 and any bug in the response handler, and told the author
         nothing had been sent when it had. */
      if (e instanceof TypeError) {
        throw turnError('offline',
          'Could not reach the server. Nothing was sent, and your message is still here — try again.');
      }
      throw turnError('http',
        'Something went wrong reading the answer. Your message is still here — try again, ' +
        'or fill the configuration on the right by hand.');
    }).then(function (payload) {
      window.clearTimeout(timer); _active = null;
      return payload;
    }, function (e) {
      window.clearTimeout(timer); _active = null;
      throw e;
    });
  }

  /* The standing notice a builder shows once it knows this instance has no
     model — in place of a greeting, a red error under it, and a live composer
     that all fail the same way. */
  function noModelNotice(what) {
    return (
      '<div class="ag-note ag-note--warn">No AI credential is configured, so the assistant cannot ' +
      'draft anything. Fill the ' + esc(what || 'configuration on the right') +
      ' by hand — saving works normally.</div>'
    );
  }

  /* A primary action that says what it is waiting for. `blocked` is a sentence
     or empty; when set the button is disabled and carries it as its title and
     accessible name, so a dark button and its explanation cannot drift apart. */
  function action(o) {
    var blocked = o.blocked || '';
    var busy = !!o.busy;
    var attrs = ' id="' + esc(o.id) + '"';
    if (busy || blocked) attrs += ' disabled';
    if (blocked && !busy) {
      attrs += ' title="' + esc(blocked) + '" aria-label="' + esc(o.label + ' — ' + blocked) + '"';
    }
    return '<button type="button" class="cc-btn' + (o.primary ? ' cc-btn--primary' : '') + '"' + attrs + '>' +
      esc(busy && o.busyLabel ? o.busyLabel : o.label) + '</button>';
  }

  /* A picker row is the target, not the button sitting on it.

     Every builder renders `.ag-row` with a single toggle on the right, and
     every one of them made you hit that button to add a row — a needless act
     of precision when the pool is two hundred entries long. One delegated
     listener here forwards a click anywhere on the row to that toggle, so the
     behaviour arrives on all four builders at once and cannot drift between
     them; each page keeps its own `data-*` handler and learns nothing new.

     Clicks that land on a real control (the toggle itself, a link in the
     description) are left alone — forwarding those would double-fire. */
  document.addEventListener('click', function (e) {
    var row = e.target.closest && e.target.closest('.ag-pick-rows .ag-row');
    if (!row) return;
    if (e.target.closest('button, a, input, select, textarea, label')) return;
    var toggle = row.querySelector('button[data-ag-kn], button[data-ag-cap], button[data-sk-group], ' +
      'button[data-sk-comp], button[data-pdw-pick], button[data-pdw-unpick], button[data-ag-tgl], ' +
      '.ag-tglbtn');
    if (toggle && !toggle.disabled) toggle.click();
  });

  window.BuilderShell = {
    esc: esc,
    engineNotice: engineNotice,
    noModelNotice: noModelNotice,
    action: action,
    turn: turn,
    clipMsg: clipMsg,
    trimHistory: trimHistory,
    MAX_MSG_CHARS: MAX_MSG_CHARS,
    MAX_HISTORY: MAX_HISTORY,
    section: section,
    toolbar: toolbar,
    message: message,
    replies: replies,
    about: about,
    TICK_SVG: TICK_SVG,
    keepCfgScroll: keepCfgScroll,
    conversation: conversation,
    conversationEmpty: conversationEmpty,
    visibleStream: visibleStream,
    question: question,
    pickOption: pickOption,
    questionAnswers: questionAnswers,
    approval: approval,
    fallbackNotice: fallbackNotice,
    composer: composer,
    composerChips: composerChips,
    setComposerBusy: setComposerBusy,
    renderTranscript: renderTranscript,
    keepFocus: keepFocus,
    previewPane: previewPane,
    prefillComposer: prefillComposer,
    abortTurn: abortTurn,
    tabs: tabs,
    head: head,
    workspace: workspace,
    picker: picker,
  };
})(window);
