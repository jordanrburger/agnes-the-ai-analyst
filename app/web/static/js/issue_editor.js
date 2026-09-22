/* issue_editor.js — the reply box on /me/issues and /admin/issues.
 *
 * A RICH VIEW OVER A MARKDOWN DOCUMENT, not a rich document serialised to
 * markdown. The text in the box IS the string that gets sent: bold renders
 * bold and the `**` are hidden while the cursor is elsewhere, but they are
 * still there, still in the document, and still what `POST /comments`
 * receives. There is no second schema and no serialiser, which is what
 * makes this compatible with the one-dialect rule rather than an exception
 * to it.
 *
 * THE DIALECT IS js/issue_markdown.js's, and its header is the authority.
 * This file has to agree with it about two things and nothing else: which
 * markers to hide (HIDDEN_MARKS), and which buttons to offer (ACTIONS). A
 * button for a construct that file does not render would show the writer a
 * quote and the reader a line beginning with `>`, which is the two surfaces
 * disagreeing about their own words.
 *
 * Decisions worth knowing before you extend it:
 *
 *  • THE TEXTAREA IS THE FALLBACK MODEL, AND THE EDITOR IS THE TRUTH WHILE
 *    IT IS MOUNTED. CodeMirror mounts NEXT to the textarea and mirrors every
 *    change back into `textarea.value`, but that mirror is a convenience:
 *    three helpers in issue_pages.js — `commentValue`, `setCommentValue` and
 *    `focusCommentBox` — ask this file whether an editor is live and go to
 *    it when one is. Everything else (the pinning of the report id, the
 *    generation guard, the reply-count bump) is untouched. The invariant,
 *    stated as the rule rather than the symptom: NOTHING outside those three
 *    helpers may read or assign `#iss-comment-body`.value, because the
 *    editor is what is on screen and a read or write it does not see leaves
 *    the two showing different text. Reading the mirror directly is how the
 *    first version of this could post a stale comment.
 *
 *  • THE BUNDLE IS LAZY. 490 KB of vendored CodeMirror is not loaded by
 *    two pages whose list view needs none of it; the script is injected
 *    the first time a drawer with a reply box opens, the same pattern
 *    mermaid.min.js and html-to-image.min.js already use
 *    (`window._agCodeMirrorUrl`, stamped in _app_scripts.html).
 *
 *  • THE DEGRADED PATH IS THE DEFAULT, not a fallback bolted on. Until
 *    the bundle resolves — and forever, if it 404s — the page is a plain
 *    textarea carrying its own `maxlength`. The toolbar is built by this
 *    file, so a failure cannot leave buttons on screen that do nothing. A
 *    reply is never blocked by a decoration.
 *
 *    It used to say "and its hint line". The hint went when this toolbar
 *    arrived, because it named the constructs these buttons name. The
 *    degraded path therefore tells a reporter nothing about markdown —
 *    accepted, because markdown still WORKS there and the box is then no
 *    worse than any plain comment field. The fix, if that ever matters,
 *    is the template keeping its hint and `attach` removing it, not a
 *    second hint built here.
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
  // `edit` is named on the row rather than inferred from which property is
  // set, so the table states what each button does and a ninth one cannot
  // become a link by forgetting a flag.
  //
  // EVERY construct here is one js/issue_markdown.js renders. Adding a
  // button for one it does not is how a support agent sends a quote and a
  // reporter receives a line that starts with a greater-than sign.
  var ACTIONS = [
    { id: "bold", icon: "bold", label: "Bold", edit: editWrap, wrap: "**", key: "b", sample: "bold text" },
    { id: "italic", icon: "italic", label: "Italic", edit: editWrap, wrap: "*", key: "i", sample: "italic text" },
    { id: "code", icon: "code", label: "Inline code", edit: editWrap, wrap: "`", sample: "code" },
    { id: "link", icon: "link", label: "Link", edit: editLink, key: "k", sample: "link text" },
    { id: "bullet", icon: "list", label: "Bullet list", edit: editPrefix, prefix: "- ", sample: "list item" },
    {
      id: "number",
      icon: "list-ordered",
      label: "Numbered list",
      edit: editPrefix,
      prefix: "1. ",
      ordered: true,
      sample: "list item",
    },
    { id: "quote", icon: "text-quote", label: "Quote", edit: editPrefix, prefix: "> ", sample: "quoted text" },
    { id: "fence", icon: "square-code", label: "Code block", edit: editFence, sample: "code" },
  ];

  // The page has exactly one reply box (`#iss-comment-body`, in the drawer
  // both /me/issues and /admin/issues include once), so this state is a
  // singleton by the same right the box is. The EDITING RULES below hold
  // none of it — they are pure over a string, which is what makes them
  // testable with no DOM.
  var announcer = null; // the one live region, written only by a refusal
  var editorExtensions = null; // kept, so a new state can be given the same
  var CM = null; // the vendored bundle's exports, once it has loaded
  var loading = null; // the in-flight load, so two opens share one request
  var view = null; // the live EditorView, or null while degraded
  var mounted = false; // an editor has been put up, whether or not it lives
  var textarea = null;
  var counter = null;
  // 0 means "no editor-side cap". The number is the textarea's own
  // `maxlength` and nothing else — a default here would be a second copy of
  // a limit the server also enforces, free to drift from both.
  var maxLength = 0;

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

  /** [from, to] with whitespace taken off both ends.
   *
   *  A mark has to sit against the words it wraps: `**this **` is not bold,
   *  because a closing run with a space before it cannot close, and the
   *  thread prints the asterisks. Double-clicking a word takes the space
   *  after it on some platforms and a triple-click takes the newline, so
   *  an untrimmed selection was the ordinary way to reach that. */
  function trimSelection(doc, from, to) {
    while (from < to && /\s/.test(doc.charAt(from))) from++;
    while (to > from && /\s/.test(doc.charAt(to - 1))) to--;
    return { from: from, to: to };
  }

  /** What opens a line before its text: indentation, quote markers, and a
   *  list marker with its task box. Every alternative consumes at least one
   *  character it starts with, so the repetition cannot backtrack badly. */
  var LINE_PREFIX = /^(?:[ \t]*(?:>[ \t]?|(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?))*[ \t]*(?:#{1,6}[ \t]+)?/;

  var FENCE_LINE = /^(`{3,}|~{3,})/;
  // Lines a mark cannot go round without breaking them: a horizontal rule
  // and a table row (a row with leading pipe, or the delimiter row).
  var UNWRAPPABLE_LINE = /^(?:([-*_])(?:[ \t]*\1){2,}[ \t]*|\|.*|[|: \t-]*-[|: \t-]*\|[|: \t-]*)$/;

  /** For each line of `doc` from `start`, whether it is inside a code block
   *  or is a fence itself, which a mark must leave alone: a `**` round a
   *  fence line ends the block and one round a code line prints. The fence
   *  state is carried from the top of the document, so a selection opening
   *  inside a block knows it. */
  function codeLines(doc, start) {
    var open = null;
    var flags = [];
    doc.split("\n").forEach(function (line) {
      var fence = FENCE_LINE.exec(line.slice(LINE_PREFIX.exec(line)[0].length));
      var code = !!open || !!fence;
      if (fence && !open) open = fence[1].charAt(0);
      else if (fence && fence[1].charAt(0) === open) open = null;
      flags.push(code);
    });
    var skip = doc.slice(0, start).split("\n").length - 1;
    return flags.slice(skip);
  }

  /** A mark over a selection spanning lines: each line's text wrapped on
   *  its own, after that line's prefix, or taken back off when every such
   *  line already carries it.
   *
   *  One pair round the whole selection only works inside one paragraph.
   *  Across list items the opening `**` landed in front of the first `- `,
   *  so that line was no longer a list item, and across a blank line or a
   *  run of quoted lines neither half could close: the thread printed both. */
  function wrapLines(doc, from, to, action) {
    var m = action.wrap;
    // A selection starting mid-line leaves that line's head alone; one
    // starting at or before the line's first word owns the whole line.
    var lineStart = lineBounds(doc, from, from).start;
    var midLine = !!doc.slice(lineStart, from).trim();
    var start = midLine ? from : lineStart;
    var code = codeLines(doc, lineStart);
    var parts = doc
      .slice(start, to)
      .split("\n")
      .map(function (line, i) {
        var prefix = i === 0 && midLine ? "" : LINE_PREFIX.exec(line)[0];
        var body = line.slice(prefix.length);
        var text = body.trim();
        if (!text || code[i] || UNWRAPPABLE_LINE.test(text)) return { line: line };
        var lead = body.slice(0, body.indexOf(text));
        return { line: line, head: prefix + lead, text: text, tail: body.slice(lead.length + text.length) };
      });
    var marked = parts.filter(function (p) {
      return p.text !== undefined;
    });
    var stripping =
      marked.length > 0 &&
      marked.every(function (p) {
        return wrappedIn(p.text, m) > 0;
      });
    var insert = parts
      .map(function (p) {
        if (p.text === undefined) return p.line;
        var text = stripping ? p.text.slice(m.length, p.text.length - m.length) : m + p.text + m;
        return p.head + text + p.tail;
      })
      .join("\n");
    return { from: start, to: to, insert: insert, selFrom: start, selTo: start + insert.length };
  }

  function runBefore(doc, at, ch) {
    var n = 0;
    while (at - n > 0 && doc.charAt(at - n - 1) === ch) n++;
    return n;
  }

  function runAfter(doc, at, ch) {
    var n = 0;
    while (doc.charAt(at + n) === ch) n++;
    return n;
  }

  /** Does a delimiter run `n` long carry mark `m`? Its own length, or for
   *  asterisks three, which is bold and italic at once. */
  function runCarries(n, m) {
    return n === m.length || (m.charAt(0) === "*" && n === 3);
  }

  /** The length of the delimiter run `text` starts and ends with when that
   *  run carries mark `m` round text free of its character, else 0. */
  function wrappedIn(text, m) {
    var ch = m.charAt(0);
    var n = runAfter(text, 0, ch);
    var ok =
      n === runBefore(text, text.length, ch) &&
      runCarries(n, m) &&
      text.length > 2 * n &&
      text.slice(n, text.length - n).indexOf(ch) < 0;
    return ok ? n : 0;
  }

  /** The edit that takes mark `m` back off [from, to], or null when the
   *  selection is not exactly inside it (or exactly over it).
   *
   *  The list buttons toggle, because a reporter who clicks Bullet twice
   *  means "no bullets". These wrapped a second time instead, so the only
   *  way to un-bold a word was to find and delete four hidden characters.
   *  Equal runs on both sides are required, which is what lets Italic nest
   *  inside bold (`**x**` has runs of two, and two is not italic) rather
   *  than eat one of its asterisks. */
  function unwrap(doc, from, to, m) {
    if (from === to) return null;
    var ch = m.charAt(0);
    var k = m.length;
    var text = doc.slice(from, to);
    var outside = runBefore(doc, from, ch);
    // A delimiter inside the selection means it spans two marks, as in
    // `**a** and **b**`, and stripping the outer pair would pair them wrong.
    if (text.indexOf(ch) < 0 && outside === runAfter(doc, to, ch) && runCarries(outside, m)) {
      return { from: from - k, to: to + k, insert: text, selFrom: from - k, selTo: from - k + text.length };
    }
    var lead = wrappedIn(text, m);
    if (outside === 0 && runAfter(doc, to, ch) === 0 && lead) {
      var inner = text.slice(k, text.length - k);
      var at = from + lead - k;
      return {
        from: from,
        to: to,
        insert: inner,
        selFrom: at,
        selTo: at + text.length - 2 * lead,
      };
    }
    return null;
  }

  function editWrap(doc, from, to, action) {
    var trimmed = trimSelection(doc, from, to);
    from = trimmed.from;
    to = trimmed.to;
    if (doc.slice(from, to).indexOf("\n") >= 0) return wrapLines(doc, from, to, action);
    var off = unwrap(doc, from, to, action.wrap);
    if (off) return off;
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
    var trimmed = trimSelection(doc, from, to);
    from = trimmed.from;
    to = trimmed.to;
    var label = doc.slice(from, to) || action.sample;
    // "url" is selected rather than the label: by the time someone reaches
    // for this button the words are usually typed and the destination never
    // is. A real scheme is not pre-filled — "https://" in the box is a
    // guess about a destination nobody has named yet.
    var at = from + label.length + 3;
    return { from: from, to: to, insert: "[" + label + "](url)", selFrom: at, selTo: at + 3 };
  }

  function editFence(doc, from, to, action) {
    // Newlines only, unlike trimSelection: indentation inside a block is
    // part of the code. A triple-clicked line brings its newline, which
    // otherwise became a blank line inside the block.
    while (from < to && doc.charAt(from) === "\n") from++;
    while (to > from && doc.charAt(to - 1) === "\n") to--;
    var text = doc.slice(from, to) || action.sample;
    // A fence owns its line at BOTH ends. Opening one was handled from the
    // start; the closing one was not, so selecting a word out of the middle
    // of a line left the rest of that line glued to the closing backticks —
    // and a closing fence with text after it is not a closing fence, so
    // every remaining word of the comment rendered as code.
    var lead = from === 0 || doc.charAt(from - 1) === "\n" ? "" : "\n";
    var trail = to >= doc.length || doc.charAt(to) === "\n" ? "" : "\n";
    var at = from + lead.length + 4;
    return {
      from: from,
      to: to,
      insert: lead + "```\n" + text + "\n```" + trail,
      selFrom: at,
      selTo: at + text.length,
    };
  }

  function lineBounds(doc, from, to) {
    // `from === 0` has to be special-cased: `lastIndexOf(ch, -1)` clamps its
    // start to 0 rather than searching nothing, so on a document whose first
    // character is a newline it FINDS that newline and reports the line as
    // starting at 1 — while `end` is 0. `editPrefix` then returned a range
    // running backwards and `view.dispatch` threw `Invalid change range 1 to
    // 0` out of the click handler, so Bullet, Numbered list and Quote all
    // looked dead after the reporter pressed Enter first and went back to
    // the top.
    var start = from === 0 ? 0 : doc.lastIndexOf("\n", from - 1) + 1;
    var end = doc.indexOf("\n", to);
    return { start: start, end: end < 0 ? doc.length : end };
  }

  var ESCAPE_RE = /[.*+?^${}()|[\]\\]/g;

  /** The marker for the `index`-th line of a prefixed block. An ordered list
   *  renumbers, which is the whole difference between the two. */
  function markFor(action, index) {
    return action.ordered ? index + 1 + ". " : action.prefix;
  }

  /** Put `action.prefix` on every line the selection touches — or take it
   *  off every line that already has it, because a reporter who clicks
   *  Bullet twice means "no bullets". */
  function editPrefix(doc, from, to, action) {
    var bounds = lineBounds(doc, from, to);
    var lines = doc.slice(bounds.start, bounds.end).split("\n");
    var pattern = action.ordered
      ? /^\d{1,9}[.)] /
      : new RegExp("^" + action.prefix.replace(ESCAPE_RE, "\\$&"));
    // A blank line can carry no marker, so it must not be the reason the
    // toggle refuses to strip: selecting a list the reporter ended with
    // Enter used to add a SECOND bullet to every row instead of removing
    // the first. Blank lines are then left alone by the map below, too — a
    // bullet on an empty line is a bullet with nothing after it.
    var marked = lines.filter(function (line) {
      return line.trim();
    });
    var stripping =
      marked.length > 0 &&
      marked.every(function (line) {
        return pattern.test(line);
      });

    // An empty box would otherwise gain a marker and nothing to read.
    if (!stripping && lines.length === 1 && !lines[0]) {
      var mark = markFor(action, 0);
      return {
        from: bounds.start,
        to: bounds.end,
        insert: mark + action.sample,
        selFrom: bounds.start + mark.length,
        selTo: bounds.start + mark.length + action.sample.length,
      };
    }

    var numbered = 0;
    var insert = lines
      .map(function (line) {
        if (!line.trim()) return line;
        if (stripping) return line.slice(pattern.exec(line)[0].length);
        return markFor(action, numbered++) + line;
      })
      .join("\n");
    var at = bounds.start + insert.length;
    return { from: bounds.start, to: bounds.end, insert: insert, selFrom: at, selTo: at };
  }

  function editFor(doc, from, to, action) {
    return action.edit(doc, from, to, action);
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

  /** The construct a marker belongs to: the span the caret has to be
   *  outside of before the marker hides.
   *
   *  Its parent, except for a quote marker. A blockquote holding a code
   *  block puts the `>` of every line after the first INSIDE the fence's
   *  node, and read as the fence's marker it stayed on screen while the
   *  first line's `>` hid. */
  function ownerOf(node) {
    var owner = node.parent;
    if (node.name !== "QuoteMark") return owner;
    while (owner && owner.name !== "Blockquote") owner = owner.parent;
    return owner || node.parent;
  }

  /** Is everything on `line` outside [from, to] whitespace? */
  function aloneOnLine(doc, line, from, to) {
    return !doc.sliceString(line.from, from).trim() && !doc.sliceString(to, line.to).trim();
  }

  /** Hide a code block's fences while the caret is outside the block, the
   *  same rule every inline mark follows.
   *
   *  A fence is the only content on its line, so replacing just the
   *  backticks would leave a blank line above and below the code. When the
   *  fence owns its line the LINE goes, newline included: the opening fence
   *  takes the newline after it, the closing one the newline before it.
   *  Replacing a line break is something CodeMirror accepts only from a
   *  state field, which is why these decorations come from one.
   *
   *  A fence that shares its line (`- ` or `> ` in front of it) loses only
   *  its backticks and info string, because the rest of that line is the
   *  list item or quote it opens inside.
   *
   *  What a fence IS comes from the syntax tree, never from a pattern here:
   *  an unterminated fence, a `~~~` one, an info string and a fence inside a
   *  list are whatever the parser says they are, and it follows the same
   *  CommonMark rules js/issue_markdown.js does. */
  function hideFence(state, fence, hide) {
    if (selectionTouches(state, fence.from, fence.to)) return;
    var doc = state.doc;
    var marks = [];
    var info = null;
    for (var child = fence.firstChild; child; child = child.nextSibling) {
      if (child.name === "CodeMark") marks.push(child);
      else if (child.name === "CodeInfo") info = child;
    }
    if (!marks.length) return;
    var open = marks[0];
    var openTo = info ? info.to : open.to;
    var openLine = doc.lineAt(open.from);
    var taken = -1; // the last position the opening fence's range consumed
    if (aloneOnLine(doc, openLine, open.from, openTo)) {
      taken = openLine.to < doc.length ? openLine.to + 1 : openLine.to;
      hide(openLine.from, taken);
    } else {
      hide(open.from, openTo);
    }
    // An unterminated fence has one mark and runs to the end of the
    // document, exactly as it renders.
    if (marks.length < 2) return;
    var close = marks[marks.length - 1];
    var closeLine = doc.lineAt(close.from);
    if (aloneOnLine(doc, closeLine, close.from, close.to)) {
      // The newline before it, unless the opening fence already took that
      // one: an empty block is two adjacent fence lines.
      var from = closeLine.from > 0 && closeLine.from - 1 >= taken ? closeLine.from - 1 : closeLine.from;
      hide(from, closeLine.to);
    } else {
      hide(close.from, close.to);
    }
  }

  /** Constructs js/issue_markdown.js leaves as SOURCE TEXT, whose markers
   *  must therefore stay visible here.
   *
   *  CodeMirror parses more markdown than the thread renders, and `LinkMark`
   *  and `URL` are shared by links, images and autolinks. Hiding them
   *  indiscriminately previews `![alt](url)` as the word `alt`, promising a
   *  picture, and `<https://x>` as a bare link — and the reader gets the raw
   *  source of both, because the renderer emits images verbatim unless the
   *  URL is one this instance minted for a support attachment (it will not
   *  invent a destination nobody asked to visit, and an arbitrary remote
   *  image is a tracking pixel), and has no autolink rule at all.
   *
   *  **A reporter typing a minted path is the one case where this preview is
   *  now poorer than the thread**, and it stays that way deliberately: those
   *  paths are minted by the tracker side for files support sent, so nobody
   *  types one, and under-promising is the safe direction for this rule. A
   *  preview that showed a picture the thread might not is the failure worth
   *  avoiding; this is its harmless mirror.
   *
   *  That is this file's own opening rule read in the other direction: a
   *  preview richer than the thread is the two surfaces disagreeing about
   *  the writer's words, exactly as a button for an unrendered construct
   *  would be. Ordinary `[text](url)` links are decided by rendersAsLink. */
  function rendererLeavesLiteral(parentName) {
    return parentName === "Image" || parentName === "Autolink";
  }

  // Answers already given, keyed by the link's source. A rebuild runs on
  // every keystroke and caret move, and the links in a reply rarely change.
  var linkVerdicts = {};
  var linkVerdictCount = 0;

  /** Will the thread render `source`, one `[text](url)` span, as a link?
   *
   *  ASKED OF js/issue_markdown.js RATHER THAN DECIDED HERE. The parser in
   *  this box calls far more things a Link than the renderer builds as one:
   *  `[WIP]` with no destination at all, `[text][ref]`, `[text](` with no
   *  closing bracket, `[text]()`, a `javascript:` destination the renderer
   *  refuses, `[text](<a b>)`. Each of those previewed as underlined link
   *  text with its brackets hidden, and reached the reader as its own source
   *  text. Writing the renderer's rules down a second time here is the
   *  second markdown model the dialect rule forbids, so the renderer is
   *  asked, on the span alone. A link's meaning does not depend on what
   *  surrounds it, which is what makes asking on the span alone sound.
   *
   *  No renderer on the page means the thread shows plain text, so nothing
   *  previews as a link either. */
  function rendersAsLink(source) {
    if (Object.prototype.hasOwnProperty.call(linkVerdicts, source)) return linkVerdicts[source];
    var md = global.AgnesIssueMarkdown;
    var verdict = false;
    if (md && typeof md.render === "function") {
      try {
        var out = md.render(source);
        var para = out && out.childNodes && out.childNodes.length === 1 ? out.childNodes[0] : null;
        var only = para && para.childNodes && para.childNodes.length === 1 ? para.childNodes[0] : null;
        verdict = !!(para && para.tagName === "P" && only && only.tagName === "A");
      } catch (e) {
        verdict = false;
      }
    }
    if (linkVerdictCount > 500) {
      linkVerdicts = {};
      linkVerdictCount = 0;
    }
    linkVerdicts[source] = verdict;
    linkVerdictCount++;
    return verdict;
  }

  /** A link the thread will render: its text takes the link look, and
   *  while the caret is outside it `[` and everything from `]` on (the
   *  destination, a title, the spaces around them) are hidden. A link the
   *  thread will NOT render gets neither, and reads as the source text it
   *  will be.
   *
   *  An empty label keeps its source too. The renderer shows the address
   *  in that case, and hiding the markers would leave nothing on screen. */
  function decorateLink(state, link, hide, look) {
    var marks = [];
    for (var child = link.firstChild; child; child = child.nextSibling) {
      if (child.name === "LinkMark") marks.push(child);
    }
    if (marks.length < 2 || marks[0].from !== link.from) return;
    if (!rendersAsLink(state.doc.sliceString(link.from, link.to))) return;
    var textFrom = marks[0].to;
    var textTo = marks[1].from;
    if (textTo <= textFrom) return;
    look(textFrom, textTo);
    if (selectionTouches(state, link.from, link.to)) return;
    hide(link.from, textFrom);
    hide(textTo, link.to);
  }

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

  // Built once, not per rebuild — but lazily, because `CM` is null until the
  // bundle lands. One `Decoration.replace({})` is cheap; a rebuild happens on
  // every keystroke AND every caret move, so "cheap per rebuild" is the unit
  // that matters here.
  var hiddenMark = null;
  var linkMark = null;

  /** Every hidden range in `state`, as a decoration set, plus the link
   *  look on the text of each link the thread will render.
   *
   *  Over the whole document rather than the viewport: the box is capped
   *  at the textarea's `maxlength`, and a state field has no viewport to
   *  ask about. Pure over the state, so node drives it with the real parser
   *  and no DOM (tests/test_issue_comment_editor.py). */
  function buildMarkerDecorations(state) {
    if (!hiddenMark) hiddenMark = CM.Decoration.replace({});
    if (!linkMark) linkMark = CM.Decoration.mark({ class: linkLook().style([CM.tags.link]) });
    var hidden = hiddenMark;
    var ranges = [];
    function hide(from, to) {
      if (to > from) ranges.push(hidden.range(from, to));
    }
    function look(from, to) {
      ranges.push(linkMark.range(from, to));
    }
    CM.syntaxTree(state).iterate({
      enter: function (node) {
        if (node.name === "Link") {
          // Its own rule, then on into its children: emphasis inside the
          // link text follows the ordinary one.
          decorateLink(state, node.node, hide, look);
          return;
        }
        if (node.name === "FencedCode") {
          // Its own rule, then on into its children: a quote marker can
          // sit inside a fence's node (see ownerOf).
          hideFence(state, node.node, hide);
          return;
        }
        if (!HIDDEN_MARKS[node.name] || node.to <= node.from) return;
        var owner = ownerOf(node.node);
        if (owner && owner.name === "FencedCode") return; // hideFence's
        if (owner && owner.name === "Link") return; // decorateLink's
        if (owner && rendererLeavesLiteral(owner.name)) return;
        // A `URL` is a marker only as a link's destination, and those are
        // decorateLink's. GFM also parses a bare address as one, straight
        // under its paragraph, and hiding it there made the address itself
        // disappear.
        if (node.name === "URL") return;
        var from = owner ? owner.from : node.from;
        var to = owner ? owner.to : node.to;
        if (selectionTouches(state, from, to)) return;
        hide(node.from, node.to);
      },
    });
    // Sorted on the way in: `iterate` walks the TREE, not the document, so
    // a nested mark can arrive before an earlier sibling's.
    return CM.Decoration.set(ranges, true);
  }

  function markerField() {
    return CM.StateField.define({
      create: buildMarkerDecorations,
      update: function (decorations, tr) {
        // Selection as well as the document: moving the caret out of a
        // span is exactly what hides its markers again. And the tree: the
        // parser can finish a long document in a later transaction that
        // changes neither.
        if (tr.docChanged || tr.selection || CM.syntaxTree(tr.state) !== CM.syntaxTree(tr.startState)) {
          return buildMarkerDecorations(tr.state);
        }
        return decorations;
      },
      provide: function (field) {
        return CM.EditorView.decorations.from(field);
      },
    });
  }

  /** The markdown language the box parses with. One place, because the
   *  tests build a state with exactly this and nothing else. */
  function markdownLanguage() {
    // GFM, not plain CommonMark. `markdown()` defaults to the CommonMark
    // base, under which `~~struck~~` parses as ordinary text — so the box
    // showed tildes for a construct the thread renders as strikethrough,
    // and the StrikethroughMark entry above was dead. The extensions are
    // in the package either way; only the base has to say so.
    //
    // Minus two CommonMark blocks js/issue_markdown.js does not render: a
    // setext heading (a line underlined with `===` or `---`) and an
    // indented code block. Parsed here, the first previewed as a heading
    // with its underline hidden and the second in monospace, and the thread
    // showed a paragraph (plus a rule, for `---`) in both cases.
    return CM.markdown({
      base: CM.markdownLanguage,
      extensions: { remove: ["SetextHeading", "IndentedCode"] },
    });
  }

  /** What the box shows for `doc` with the caret at `anchor`: the text
   *  with every hidden range cut out, and link-look text between « and ».
   *  For tests/test_issue_comment_editor.py,
   *  which hands in the loaded bundle because node has no page to load it
   *  into. */
  function previewText(mod, doc, anchor) {
    CM = CM || mod;
    var state = CM.EditorState.create({
      doc: doc,
      selection: CM.EditorSelection.cursor(anchor),
      extensions: [markdownLanguage()],
    });
    // Character by character: this is test-only, and the plain loop is
    // easier to trust than an interval merge.
    var hiddenAt = [];
    var opens = {};
    var closes = {};
    buildMarkerDecorations(state).between(0, doc.length, function (from, to, deco) {
      if (deco.point) {
        for (var i = from; i < to; i++) hiddenAt[i] = true;
      } else {
        opens[from] = (opens[from] || "") + "\u00ab";
        closes[to] = (closes[to] || "") + "\u00bb";
      }
    });
    var out = "";
    for (var at = 0; at <= doc.length; at++) {
      out += (closes[at] || "") + (opens[at] || "");
      if (at < doc.length && !hiddenAt[at]) out += doc.charAt(at);
    }
    return out;
  }

  /** What the constructs look like once their markers are gone.
   *
   *  A heading is ONE step for every level — the same answer
   *  issue_markdown.js gives on the read side, so the box and the thread
   *  agree about what a heading looks like. */
  var linkLookStyle = null;

  /** The link look, kept OUT of highlightStyle on purpose. There it would
   *  land on everything the parser calls a Link, and the parser calls far
   *  more things a link than the thread renders as one (see rendersAsLink).
   *  decorateLink applies it instead, to the links the renderer accepts; its
   *  stylesheet is mounted in `extensions` beside the highlighter's. */
  function linkLook() {
    if (!linkLookStyle) {
      linkLookStyle = CM.HighlightStyle.define([
        { tag: CM.tags.link, color: "var(--ds-primary)", textDecoration: "underline" },
      ]);
    }
    return linkLookStyle;
  }

  function highlightStyle() {
    var t = CM.tags;
    return CM.HighlightStyle.define([
      { tag: t.strong, fontWeight: "600" },
      { tag: t.emphasis, fontStyle: "italic" },
      { tag: t.strikethrough, textDecoration: "line-through" },
      { tag: t.monospace, fontFamily: "var(--ds-font-mono)", fontSize: "0.92em" },
      { tag: t.heading, fontWeight: "600", fontSize: "var(--text-base)" },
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
    counter.classList.add("is-full");
    // The announcement rides the REFUSAL, not the counter. The counter is
    // rewritten on every keystroke, so a live region on it would read
    // "1 / 8000", "2 / 8000", "3 / 8000" … aloud continuously — thousands of
    // announcements for the one event, at the far end of a comment, that the
    // live region was added for.
    if (announcer) announcer.textContent = "Comment is at the " + maxLength + " character limit.";
    if (flashTimer) clearTimeout(flashTimer);
    flashTimer = setTimeout(function () {
      if (counter) counter.classList.remove("is-full");
      if (announcer) announcer.textContent = "";
    }, FLASH_MS);
  }

  function updateCounter(length) {
    if (!counter) return;
    // Without a cap there is no denominator to count towards, so the counter
    // says how much has been written and stops there.
    counter.textContent = maxLength ? length + " / " + maxLength : String(length);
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
      // The canonical ghost icon button (style-custom.css, which base_ds.html
      // links on every page), not a ninth private button vocabulary. The
      // OTHER shared icon button, `.icon-btn`, lives in its own stylesheet
      // that neither issue page links — that is the one this cannot use.
      btn.setAttribute("class", "btn btn-ghost btn--icon btn-sm iss-editor-btn");
      var hint = action.key ? action.label + " (" + modKeyLabel() + "+" + action.key.toUpperCase() + ")" : action.label;
      // `data-tip`, never `title`: the native bubble's show delay is
      // OS-controlled at 600 ms+, and js/components/tooltip.js (loaded on
      // every page) exists precisely because that is far too slow when the
      // tooltip is the ONLY explanation of an icon-only button. Setting both
      // would put the slow one on top of the fast one.
      btn.setAttribute("data-tip", hint);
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
    var count = document.createElement("span");
    count.setAttribute("class", "iss-editor-count");
    bar.appendChild(count);
    // Off-screen, and silent until the cap actually bites — see flashCounter.
    var says = document.createElement("span");
    says.setAttribute("class", "iss-editor-announce");
    says.setAttribute("role", "status");
    bar.appendChild(says);
    return { bar: bar, counter: count, announcer: says };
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
      markdownLanguage(),
      CM.syntaxHighlighting(highlightStyle()),
      CM.EditorView.styleModule.of(linkLook().module),
      markerField(),
      CM.EditorView.lineWrapping,
      CM.placeholder(placeholderText || ""),
      CM.EditorView.contentAttributes.of({ "aria-label": label || "Comment" }),
      // The cap, ENFORCED rather than declared: `maxlength` is a textarea
      // attribute and an editor does not honour it. Cancelling the whole
      // transaction rather than clamping the insert is what makes a pasted
      // wall of text a refusal the reporter can see and act on, instead of
      // a paste that silently loses its tail.
      //
      // Installed only when the textarea named a cap. A default here would
      // be a second copy of a number the server also enforces — and a
      // `maxLength` that came out NaN would compare false against every
      // length and refuse every keystroke, which is a far worse failure
      // than having no editor-side cap at all.
      maxLength
        ? CM.EditorState.transactionFilter.of(function (tr) {
            if (!tr.docChanged || tr.newDoc.length <= maxLength) return tr;
            flashCounter();
            return [];
          })
        : [],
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
    // Set FIRST, so a throw below cannot leave a half-built toolbar on
    // screen and a later `mount` cheerfully build a second one.
    mounted = true;
    textarea = target;
    var declared = parseInt(target.getAttribute("maxlength"), 10);
    maxLength = declared > 0 ? declared : 0;
    var label = document.querySelector('label[for="' + target.id + '"]');

    var host = document.createElement("div");
    host.setAttribute("class", "iss-editor");
    var toolbar = buildToolbar();
    counter = toolbar.counter;
    announcer = toolbar.announcer;
    host.appendChild(toolbar.bar);
    var mountPoint = document.createElement("div");
    host.appendChild(mountPoint);

    // The view is built BEFORE anything reaches the page, and the textarea is
    // hidden only once it exists. Built the other way round, a constructor
    // that threw left the reporter with no reply box at all — a hidden
    // textarea under a toolbar with nothing beneath it — which is the exact
    // opposite of what the degraded path promises.
    var built;
    try {
      editorExtensions = extensions(target.getAttribute("placeholder"), label && label.textContent);
      built = new CM.EditorView({
        state: CM.EditorState.create({ doc: target.value || "", extensions: editorExtensions }),
        parent: mountPoint,
      });
    } catch (e) {
      if (global.console) {
        console.warn("the comment editor could not be built — the reply box stays a plain textarea.", e);
      }
      counter = null;
      announcer = null;
      return;
    }

    view = built;
    target.parentNode.insertBefore(host, target);
    target.hidden = true;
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
    if (!target || mounted) return;
    loadBundle()
      .then(function (mod) {
        if (!mod || mounted) return;
        // The bundle can land seconds after the drawer opened, and by then
        // the reporter may already be typing in the plain textarea. Swapping
        // under them keeps the text (the editor is seeded from `.value`) but
        // loses the focus and the caret, which reads as the box vanishing
        // mid-sentence. Wait for them to leave it.
        if (document.activeElement === target) {
          target.addEventListener(
            "blur",
            function () {
              if (!mounted) attach(target);
            },
            { once: true }
          );
          return;
        }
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
    /** Is an editor live? issue_pages.js asks before reading or writing. */
    active: function () {
      return !!view;
    },
    /**
     * The document, from the editor itself.
     *
     * **The mirror is a convenience; this is the source of truth.** The
     * update listener copies every keystroke into `textarea.value`, and
     * `submitComment` used to read that property directly. That made one
     * untested listener the only thing standing between what the reporter
     * typed and what Jira received: if it ever threw or mis-gated on
     * `docChanged`, the box would show the reply on screen and post whatever
     * the hidden textarea last held, silently, with no error anywhere.
     *
     * Progressive enhancement does not cover that. It protects against the
     * bundle failing to MOUNT, not against a mounted editor whose listener
     * is broken. So the read goes to `view.state` and a stale mirror costs a
     * wrong character counter instead of a lost comment.
     */
    getValue: function () {
      return view ? view.state.doc.toString() : null;
    },
    /** Replace the document — the clear after a comment posts. */
    setValue: function (text) {
      if (!view) return;
      // `renderDetail` clears the box on every drawer open, and after a
      // comment posts it is already empty — a no-op there still pays for a
      // filter, an update listener, a decoration rebuild and a DOM update.
      var next = text || "";
      if (!next && view.state.doc.length === 0) return;
      // A whole new STATE, not a transaction, because the undo history has
      // to go with the document. The view outlives the drawer and the
      // drawer is reopened for a different report, so a plain `changes`
      // transaction left A's draft one Cmd+Z away inside B's reply box —
      // and one more click from being posted to B. It also restored a
      // just-sent comment, inviting a duplicate.
      view.setState(CM.EditorState.create({ doc: next, extensions: editorExtensions }));
      updateCounter(next.length);
    },
    focus: function () {
      if (view) view.focus();
    },
    /** The editing rules, for tests/test_issue_comment_editor.py. They are
     *  pure over a string, so node can drive them with no DOM at all. */
    _edits: { ACTIONS: ACTIONS, editFor: editFor },
    /** The preview rule, for the same tests: what the box shows for a
     *  document and a caret, driven through the real parser. */
    _preview: previewText,
    /** The node names the box's parser produces for `doc`, same tests. */
    _nodes: function (mod, doc) {
      CM = CM || mod;
      var names = [];
      CM.syntaxTree(CM.EditorState.create({ doc: doc, extensions: [markdownLanguage()] })).iterate({
        enter: function (node) {
          names.push(node.name);
        },
      });
      return names;
    },
  };
})(typeof window !== "undefined" ? window : globalThis);
