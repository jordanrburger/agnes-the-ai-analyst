/* issue_editor.js — the reply box on /me/issues and /admin/issues.
 *
 * A RICH VIEW OVER A MARKDOWN DOCUMENT, not a rich document serialised to
 * markdown. The text in the box IS the string that gets sent: bold renders
 * bold and the `**` are hidden while the cursor is elsewhere, but they are
 * still there, still in the document, and still what `POST /comments`
 * receives. There is no second schema, no serialiser, and nothing to keep
 * in step with the dialect the other half of the thread renders (see
 * docs/superpowers/specs/2026-09-21-issue-comment-formatting-design.md) —
 * which is what makes this compatible with the one-dialect rule rather
 * than an exception to it.
 *
 * Decisions worth knowing before you extend it:
 *
 *  • THE TEXTAREA IS STILL THE MODEL. CodeMirror mounts NEXT to it and
 *    mirrors every change back into `textarea.value`, so the submit path
 *    in issue_pages.js reads the same property it always did. Two small
 *    helpers there (`commentValue` / `setCommentValue`) consult this file
 *    only to know whether an editor is live; everything else — the
 *    pinning of the report id, the generation guard, the reply-count bump
 *    — is untouched.
 *
 *  • THE BUNDLE IS LAZY. 490 KB of vendored CodeMirror is not loaded by
 *    two pages whose list view needs none of it; the script is injected
 *    the first time a drawer with a reply box opens, the same pattern
 *    mermaid.min.js and html-to-image.min.js already use
 *    (`window._agCodeMirrorUrl`, stamped in _app_scripts.html).
 *
 *  • THE DEGRADED PATH IS THE DEFAULT, not a fallback bolted on. Until
 *    the bundle resolves — and forever, if it 404s — the page is exactly
 *    what it is today: a plain textarea carrying its own `maxlength` and
 *    its hint line. The toolbar is built by this file, so a failure
 *    cannot leave buttons on screen that do nothing. A reply is never
 *    blocked by a decoration.
 *
 *  • THE LENGTH CAP IS ENFORCED TWICE, because an editor does not honour
 *    `maxlength`. The cap is READ from the textarea's own attribute so
 *    there is one number, not two, and a transaction that would take the
 *    document past it is rejected by a `changeFilter`. The counter next
 *    to the toolbar is the visible half — a silently-refused keystroke is
 *    worse than a full box that says so.
 *
 *  • CODEMIRROR'S EDITING SURFACE IS A `contenteditable`, AND THAT IS NOT
 *    THE ONE THE DESIGN RULED OUT. What was rejected is a RICH-TEXT
 *    contenteditable whose document model is HTML, because paste is HTML
 *    and making paste safe means the sanitizer blocklist this feature
 *    deliberately abandoned. CodeMirror's surface holds plain text, reads
 *    `text/plain` off the clipboard itself, and never produces an HTML
 *    string for anything. Nothing in this file assigns `innerHTML`, and
 *    tests/test_issue_comment_editor.py asserts it.
 *
 *  • NO HEADING BUTTON AND NO TABLE BUTTON. The renderer accepting a
 *    construct is not a reason to offer it: a reporter writing a support
 *    reply does not need either, and eight buttons is already a toolbar
 *    rather than a hint.
 */
(function (global) {
  "use strict";

  var URL_FALLBACK = "/static/vendor/codemirror.min.js";

  // The toolbar, in order. `icon` is a symbol id in the vendored Lucide
  // sprite (src/chat_icons.py is the canonical name list); `key` is the
  // lowercase letter of its Cmd/Ctrl shortcut, where it has one.
  var ACTIONS = [
    { id: "bold", icon: "bold", label: "Bold", wrap: "**", key: "b", sample: "bold text" },
    { id: "italic", icon: "italic", label: "Italic", wrap: "*", key: "i", sample: "italic text" },
    { id: "code", icon: "code", label: "Inline code", wrap: "`", sample: "code" },
    { id: "link", icon: "link", label: "Link", key: "k", sample: "link text" },
    { id: "bullet", icon: "list", label: "Bullet list", prefix: "- ", sample: "list item" },
    { id: "number", icon: "list-ordered", label: "Numbered list", prefix: "1. ", sample: "list item" },
    { id: "quote", icon: "text-quote", label: "Quote", prefix: "> ", sample: "quoted text" },
    { id: "fence", icon: "square-code", label: "Code block", fence: true, sample: "code" },
  ];

  var CM = null; // the vendored bundle's exports, once it has loaded
  var loading = null; // the in-flight load, so two opens share one request
  var view = null; // the live EditorView, or null while degraded
  var host = null; // the element the view is mounted into
  var textarea = null;
  var counter = null;
  var maxLength = 0;
  // Only ever used when the textarea has lost its own attribute — the
  // template carries maxlength="8000" and that is the one number.
  var DEFAULT_MAX_LENGTH = 8000;

  // ── Loading ───────────────────────────────────────────────────────────

  function loadBundle() {
    if (CM) return Promise.resolve(CM);
    if (loading) return loading;
    loading = new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = global._agCodeMirrorUrl || URL_FALLBACK;
      s.onload = function () {
        resolve(global.AgnesCodeMirror || null);
      };
      s.onerror = reject;
      document.head.appendChild(s);
    }).then(function (mod) {
      CM = mod;
      return mod;
    });
    return loading;
  }

  // ── The edits, as pure functions ──────────────────────────────────────
  //
  // Each one takes the document as a STRING plus the selection, and returns
  // what to replace and what to select afterwards. No view, no DOM, nothing
  // from CodeMirror.
  //
  // That is deliberate and it is most of this file's value: the editing
  // RULES — what Bold does to a selection, what Bullet does to three lines,
  // where the caret lands in `[label](url)` — are then testable in node on a
  // machine with no browser (tests/test_issue_comment_editor.py). Mounting
  // CodeMirror over a textarea is the part that genuinely needs a DOM, and
  // it is now the small part.
  //
  // Shape: (doc, from, to, action) -> {from, to, insert, selFrom, selTo}

  function editWrap(doc, from, to, action) {
    var text = doc.slice(from, to) || action.sample;
    var m = action.wrap;
    return {
      from: from,
      to: to,
      insert: m + text + m,
      // The CONTENT is selected, not the markers: the next keystroke
      // replaces the sample, and a reporter who selected a word keeps it
      // selected.
      selFrom: from + m.length,
      selTo: from + m.length + text.length,
    };
  }

  function editLink(doc, from, to, action) {
    var label = doc.slice(from, to) || action.sample;
    // "url" is selected rather than the label: by the time someone reaches
    // for this button the words are usually typed and the destination never
    // is. A real scheme is not pre-filled — "https://" in the box is a
    // guess about a destination nobody has named yet.
    var at = from + label.length + 3;
    return { from: from, to: to, insert: "[" + label + "](url)", selFrom: at, selTo: at + 3 };
  }

  function editFence(doc, from, to, action) {
    var text = doc.slice(from, to) || action.sample;
    // A fence owns its line, so open one when the caret is mid-line.
    var lead = from === 0 || doc.charAt(from - 1) === "\n" ? "" : "\n";
    var at = from + lead.length + 4;
    return {
      from: from,
      to: to,
      insert: lead + "```\n" + text + "\n```",
      selFrom: at,
      selTo: at + text.length,
    };
  }

  function lineBounds(doc, from, to) {
    var start = doc.lastIndexOf("\n", from - 1) + 1;
    var end = doc.indexOf("\n", to);
    return { start: start, end: end < 0 ? doc.length : end };
  }

  var ESCAPE_RE = /[.*+?^${}()|[\]\\]/g;

  /** Put `action.prefix` on every line the selection touches — or take it
   *  off every line that already has it, because a reporter who clicks
   *  Bullet twice means "no bullets". */
  function editPrefix(doc, from, to, action) {
    var bounds = lineBounds(doc, from, to);
    var lines = doc.slice(bounds.start, bounds.end).split("\n");
    var ordered = /^\d/.test(action.prefix);
    var pattern = ordered ? /^\d{1,9}[.)] / : new RegExp("^" + action.prefix.replace(ESCAPE_RE, "\\$&"));
    var stripping = lines.every(function (line) {
      return pattern.test(line);
    });

    // An empty box would otherwise gain a marker and nothing to read.
    if (!stripping && lines.length === 1 && !lines[0]) {
      var mark = ordered ? "1. " : action.prefix;
      return {
        from: bounds.start,
        to: bounds.end,
        insert: mark + action.sample,
        selFrom: bounds.start + mark.length,
        selTo: bounds.start + mark.length + action.sample.length,
      };
    }

    var insert = lines
      .map(function (line, index) {
        if (stripping) return line.slice(pattern.exec(line)[0].length);
        return (ordered ? index + 1 + ". " : action.prefix) + line;
      })
      .join("\n");
    var at = bounds.start + insert.length;
    return { from: bounds.start, to: bounds.end, insert: insert, selFrom: at, selTo: at };
  }

  function editFor(doc, from, to, action) {
    if (action.wrap) return editWrap(doc, from, to, action);
    if (action.prefix) return editPrefix(doc, from, to, action);
    if (action.fence) return editFence(doc, from, to, action);
    return editLink(doc, from, to, action);
  }

  // ── The markdown view ─────────────────────────────────────────────────

  // Marks whose SOURCE characters are hidden while the cursor is outside
  // the construct they belong to. That is the whole WYSIWYG illusion, and
  // it is an illusion on purpose: the characters are still in the document,
  // so a reporter who has never seen markdown never meets them, and one who
  // has can put the cursor in and edit them directly.
  //
  // ListMark is deliberately absent. A bullet is what a list LOOKS like;
  // hiding it would leave an indented line with nothing to say it is one.
  var HIDDEN_MARKS = {
    EmphasisMark: true,
    StrikethroughMark: true,
    CodeMark: true,
    HeaderMark: true,
    QuoteMark: true,
    LinkMark: true,
    URL: true,
    CodeInfo: true,
  };

  /** Does any cursor or selection touch [from, to]?
   *
   *  The CONSTRUCT is what the caret has to be outside of, not the marker:
   *  revealing only the delimiter under the caret would show one asterisk
   *  of a `**` pair and hide the other. */
  function selectionTouches(state, from, to) {
    var ranges = state.selection.ranges;
    for (var i = 0; i < ranges.length; i++) {
      if (ranges[i].from <= to && ranges[i].to >= from) return true;
    }
    return false;
  }

  function buildMarkerDecorations(v) {
    var hidden = CM.Decoration.replace({});
    var ranges = [];
    v.visibleRanges.forEach(function (visible) {
      CM.syntaxTree(v.state).iterate({
        from: visible.from,
        to: visible.to,
        enter: function (node) {
          if (!HIDDEN_MARKS[node.name] || node.to <= node.from) return;
          var owner = node.node.parent;
          var from = owner ? owner.from : node.from;
          var to = owner ? owner.to : node.to;
          if (selectionTouches(v.state, from, to)) return;
          ranges.push(hidden.range(node.from, node.to));
        },
      });
    });
    // Sorted on the way in: `iterate` walks the TREE, not the document, so
    // a nested mark can arrive before an earlier sibling's.
    return CM.Decoration.set(ranges, true);
  }

  function markerPlugin() {
    return CM.ViewPlugin.define(
      function (v) {
        return {
          decorations: buildMarkerDecorations(v),
          update: function (update) {
            // Selection as well as the document: moving the caret out of a
            // span is exactly what hides its markers again.
            if (update.docChanged || update.selectionSet || update.viewportChanged) {
              this.decorations = buildMarkerDecorations(update.view);
            }
          },
        };
      },
      {
        decorations: function (plugin) {
          return plugin.decorations;
        },
      }
    );
  }

  /** What the constructs look like once their markers are gone.
   *
   *  A heading is ONE step for every level — the same answer
   *  issue_markdown.js gives on the read side, so the box and the thread
   *  agree about what a heading looks like. */
  function highlightStyle() {
    var t = CM.tags;
    return CM.HighlightStyle.define([
      { tag: t.strong, fontWeight: "600" },
      { tag: t.emphasis, fontStyle: "italic" },
      { tag: t.strikethrough, textDecoration: "line-through" },
      { tag: t.monospace, fontFamily: "var(--ds-font-mono)", fontSize: "0.92em" },
      { tag: t.heading, fontWeight: "600", fontSize: "var(--text-base)" },
      { tag: t.link, color: "var(--ds-primary)", textDecoration: "underline" },
      { tag: t.url, color: "var(--ds-text-muted)" },
      { tag: t.quote, color: "var(--ds-text-secondary)" },
      { tag: t.list, color: "var(--ds-text-secondary)" },
      { tag: t.contentSeparator, color: "var(--ds-text-muted)" },
    ]);
  }

  // ── The length cap ────────────────────────────────────────────────────

  var FLASH_MS = 900;
  var flashTimer = null;

  /** Say no out loud. A keystroke the cap swallowed in silence reads as a
   *  broken box, so the counter is what the refusal is spent on. */
  function flashCounter() {
    if (!counter) return;
    counter.setAttribute("class", "iss-editor-count is-full");
    if (flashTimer) clearTimeout(flashTimer);
    flashTimer = setTimeout(function () {
      if (counter) counter.setAttribute("class", "iss-editor-count");
    }, FLASH_MS);
  }

  function updateCounter(length) {
    if (counter) counter.textContent = length + " / " + maxLength;
  }

  // ── Toolbar ───────────────────────────────────────────────────────────

  function icon(name) {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "ds-icon");
    svg.setAttribute("aria-hidden", "true");
    var use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    // Same-document reference: icon_sprite.js has already inlined the sprite.
    use.setAttribute("href", "#" + name);
    svg.appendChild(use);
    return svg;
  }

  function modKeyLabel() {
    var platform = (global.navigator && global.navigator.platform) || "";
    return /Mac|iP(hone|ad|od)/.test(platform) ? "Cmd" : "Ctrl";
  }

  function run(action) {
    if (!view) return;
    var sel = view.state.selection.main;
    var edit = editFor(view.state.doc.toString(), sel.from, sel.to, action);
    view.dispatch({
      changes: { from: edit.from, to: edit.to, insert: edit.insert },
      selection: CM.EditorSelection.range(edit.selFrom, edit.selTo),
      scrollIntoView: true,
    });
    view.focus();
  }

  function buildToolbar() {
    var bar = document.createElement("div");
    bar.setAttribute("class", "iss-editor-toolbar");
    bar.setAttribute("role", "toolbar");
    bar.setAttribute("aria-label", "Formatting");
    ACTIONS.forEach(function (action) {
      var btn = document.createElement("button");
      btn.setAttribute("type", "button");
      // Its own class rather than the shared `.icon-btn`: that component
      // lives in its own stylesheet, and neither issue page links it.
      btn.setAttribute("class", "iss-editor-btn");
      var hint = action.key ? action.label + " (" + modKeyLabel() + "+" + action.key.toUpperCase() + ")" : action.label;
      btn.setAttribute("title", hint);
      btn.setAttribute("aria-label", hint);
      btn.appendChild(icon(action.icon));
      // The press must not take the selection with it — what the button
      // acts on is what is selected in the editor right now.
      btn.addEventListener("mousedown", function (e) {
        e.preventDefault();
      });
      btn.addEventListener("click", function () {
        run(action);
      });
      bar.appendChild(btn);
    });
    counter = document.createElement("span");
    counter.setAttribute("class", "iss-editor-count");
    // A live region, so the cap is announced when it bites and not only seen.
    counter.setAttribute("aria-live", "polite");
    bar.appendChild(counter);
    return bar;
  }

  // ── Mount ─────────────────────────────────────────────────────────────

  function extensions(placeholderText, label) {
    var keys = [];
    ACTIONS.forEach(function (action) {
      if (!action.key) return;
      keys.push({
        key: "Mod-" + action.key,
        run: function () {
          run(action);
          return true;
        },
      });
    });
    return [
      CM.history(),
      CM.keymap.of(keys.concat(CM.historyKeymap, CM.defaultKeymap)),
      CM.markdown(),
      CM.syntaxHighlighting(highlightStyle()),
      markerPlugin(),
      CM.EditorView.lineWrapping,
      CM.placeholder(placeholderText || ""),
      CM.EditorView.contentAttributes.of({ "aria-label": label || "Comment" }),
      // The cap, ENFORCED rather than declared: `maxlength` is a textarea
      // attribute and an editor does not honour it. Cancelling the whole
      // transaction rather than clamping the insert is what makes a pasted
      // wall of text a refusal the reporter can see and act on, instead of
      // a paste that silently loses its tail.
      CM.EditorState.transactionFilter.of(function (tr) {
        if (!tr.docChanged || tr.newDoc.length <= maxLength) return tr;
        flashCounter();
        return [];
      }),
      CM.EditorView.updateListener.of(function (update) {
        if (!update.docChanged) return;
        // The textarea stays the model: issue_pages.js reads `.value` on
        // submit exactly as it did before this file existed.
        var text = update.state.doc.toString();
        textarea.value = text;
        updateCounter(text.length);
      }),
    ];
  }

  function attach(target) {
    textarea = target;
    maxLength = parseInt(target.getAttribute("maxlength"), 10) || DEFAULT_MAX_LENGTH;
    var label = document.querySelector('label[for="' + target.id + '"]');

    host = document.createElement("div");
    host.setAttribute("class", "iss-editor");
    host.appendChild(buildToolbar());
    var mountPoint = document.createElement("div");
    host.appendChild(mountPoint);
    target.parentNode.insertBefore(host, target);
    // Hidden only NOW — the plain textarea is what is on screen until there
    // is something to put in its place.
    target.hidden = true;

    view = new CM.EditorView({
      state: CM.EditorState.create({
        doc: target.value || "",
        extensions: extensions(target.getAttribute("placeholder"), label && label.textContent),
      }),
      parent: mountPoint,
    });
    updateCounter((target.value || "").length);

    // The <label> still points at a hidden textarea, so clicking it would
    // focus nothing. Send it to the editor instead.
    if (label) {
      label.addEventListener("click", function (e) {
        e.preventDefault();
        if (view) view.focus();
      });
    }
  }

  // ── What issue_pages.js talks to ──────────────────────────────────────

  /** Bring the editor up over `target`, once per page.
   *
   *  Safe to call on every drawer open: the first call starts the load and
   *  every later one is a no-op. It never throws at the caller — a failed
   *  load, a bundle that defined nothing, or a mount that blew up all leave
   *  the plain textarea exactly as it is, which is this page as it shipped
   *  before this file existed. A reply is never blocked by a decoration. */
  function mount(target) {
    if (!target || view || host) return;
    loadBundle()
      .then(function (mod) {
        if (!mod || view || host) return;
        attach(target);
      })
      .catch(function () {
        if (global.console) {
          console.warn("codemirror.min.js did not load — the reply box stays a plain textarea.");
        }
      });
  }

  global.AgnesIssueEditor = {
    mount: mount,
    /** Is an editor live? issue_pages.js asks before WRITING `.value`;
     *  reading it needs no bridge, because every keystroke is mirrored
     *  back into the textarea as it is typed. */
    active: function () {
      return !!view;
    },
    /** Replace the document — the clear after a comment posts. */
    setValue: function (text) {
      if (!view) return;
      view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text || "" } });
    },
    focus: function () {
      if (view) view.focus();
    },
    /** The editing rules, for tests/test_issue_comment_editor.py. They are
     *  pure over a string, so node can drive them with no DOM at all. */
    _edits: { ACTIONS: ACTIONS, editFor: editFor },
  };
})(typeof window !== "undefined" ? window : globalThis);
