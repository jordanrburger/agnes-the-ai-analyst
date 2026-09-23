/* issue_markdown.js — the small markdown dialect the issue thread on
 * /me/issues and /admin/issues renders (js/issue_pages.js is the only
 * caller).
 *
 * Why this exists rather than chat.js's `renderMarkdownSafe`, and the reason
 * is not house style. `renderMarkdownSafe` is parse-to-string, sanitize,
 * re-serialize: its safety rests on a blocklist of dangerous tags, attributes
 * and URL schemes, and a blocklist is only ever as complete as the last
 * bypass someone found. That one has been extended after a real one — SMIL
 * (`<animate attributeName="href" values="javascript:…">` sets an attribute
 * the sanitizer's attribute walk cannot inspect, and survived it intact; see
 * CHANGELOG, "The chat sanitizer admitted SMIL"). This file parses to an AST
 * of plain objects and builds nodes with createElement, so there is no HTML
 * string and no blocklist that could be incomplete — a categorically
 * stronger property, and the right one for the worst input in the product:
 * a comment synced from a customer's own support tracker, written by whoever
 * can reach it.
 *
 * The cheaper alternative was considered and rejected: `renderMarkdownSafe`
 * already builds a sanitized fragment internally and throws it away to return
 * a string, so a shared `renderMarkdownFragment()` was one refactor away. It
 * still runs `marked.parse()` over tracker text, still leans on the blocklist,
 * and puts 35 KB of vendored parser on two pages that load none today.
 *
 * The dialect is written down ONCE, in docs/superpowers/specs/
 * 2026-09-21-issue-comment-formatting-design.md, and this file implements
 * its tier 1 half: paragraph, bold, italic, strikethrough, inline code,
 * link, code block, bullet and ordered lists (nested), heading, blockquote,
 * horizontal rule, table and task list. Read that table before adding
 * anything here — it was defined twice implicitly once already, once by
 * this parser and once by the emitter on the other side of the push, with
 * nothing asserting they agreed, and a reporter typing "## Steps" saw the
 * literal hashes while the agent saw a heading.
 *
 * Everything outside the table, including a construct we recognise but
 * refuse, renders as its own source text, which is both honest and never a
 * surprise.
 *
 * Decisions worth knowing before you extend it:
 *
 *  • ONLY AN IMAGE THIS INSTANCE MINTED IS RENDERED. `![alt](url)` builds
 *    an <img> when the URL is a same-origin `/api/issues/<id>/attachments/
 *    <id>` path — a file that came with a support comment, which this
 *    instance fetched and now serves itself. Every other image URL is
 *    emitted verbatim, NOT quietly downgraded to a link, which would invent
 *    a destination the reader never asked to visit. The reason for the
 *    allowlist is in `mintedAttachmentPath`, and it is a tracking pixel
 *    rather than a matter of taste: an image loads without a click.
 *
 *  • LINKS OPEN IN A NEW TAB (`target="_blank"`, `rel="noopener
 *    noreferrer"`). The drawer holds an unsent reply in a textarea and a
 *    same-tab navigation throws it away; `noreferrer` also keeps the
 *    instance's own URL off the wire when the destination was chosen by
 *    someone outside this instance.
 *
 *  • A LINK CANNOT CARRY A SCRIPT SCHEME. `safeUrl` allowlists http,
 *    https and mailto; anything else — `javascript:`, `data:`, `vbscript:`,
 *    or a protocol-relative `//host` — yields no anchor at all and the
 *    source text stands where the link would have been, so the reader can
 *    see exactly what was written.
 *
 *  • SOFT LINE BREAKS ARE NEWLINE CHARACTERS, not <br>. The container keeps
 *    `white-space: pre-wrap` (issue_pages.css), which is what makes a
 *    newline render as a break — and what keeps the degraded path
 *    (issue_pages.js falls back to textContent if this file failed to load)
 *    looking exactly like the thread does today.
 *
 *  • A HEADING IS ONE VISUAL STEP, whatever its level. `#` through
 *    `######` all build the same element. An h1 at page scale inside a
 *    comment card is absurd, and the level the agent picked in the tracker
 *    carries nothing the reporter needs; collapsing them also keeps the
 *    drawer's own outline (h2 title, h3 section) intact.
 *
 *  • A TASK-LIST GLYPH IS NOT A CONTROL. `- [x]` renders a mark, never a
 *    checkbox: ticking one here would reach nothing — there is no write
 *    path back to the tracker for it — and a control that does nothing is
 *    worse than a mark that says nothing. It carries an aria-label rather
 *    than leaving a screen reader to read "☐" aloud.
 *
 *  • A TABLE IS SCROLLED, NOT SHRUNK. It is wrapped in a container with
 *    `overflow-x: auto` (issue_pages.css), which is the only honest answer
 *    at drawer width. No column sizing, no sort, and the GFM alignment
 *    colons are parsed only far enough to recognise the delimiter row —
 *    a column that is not right-aligned loses no information, and a
 *    per-cell style attribute on tracker-authored content is a door this
 *    file does not open.
 *
 *  • BLOCKQUOTES HAVE NO LAZY CONTINUATION. Every line of a quote carries
 *    its own `>`, which is what the emitter on the other side writes; a
 *    line without one ends the quote rather than joining it. That also
 *    means a panel — which arrives as a blockquote led by a bold label —
 *    survives the trip whole.
 *
 *  • THERE ARE NO BACKSLASH ESCAPES. Backticks are the escape hatch, and
 *    the only one. With raw HTML, which this file refuses outright, it is
 *    the whole of what separates this renderer from CommonMark: `foo *\**`
 *    renders the backslash rather than an escaped asterisk.
 *
 *  • EMPHASIS IS COMMONMARK'S, delimiter runs and all: flanking,
 *    nearest-opener matching and the rule of three (`flanking`,
 *    `processEmphasis`). It was a forward scan from each opener until
 *    2026-09-22, and that got 45 of 114 spec and glob cases wrong — a
 *    closer matched the FIRST opener rather than the nearest, punctuation
 *    flanking did not exist, and neither did the rule of three, so
 *    `use **\/*.csv as the glob` rendered as `use *<em>\/</em>.csv`. Every
 *    one of those was also the writer's preview disagreeing with the
 *    reader's thread: the reply box (js/issue_editor.js) parses with
 *    CodeMirror's own GFM grammar, which had these right all along.
 *
 *  • AND THAT GRAMMAR IS THE ORACLE, NOT THE PARSER. The obvious question
 *    is why this file ports an algorithm CodeMirror already implements
 *    correctly a few hundred kilobytes away. Three reasons, in order of
 *    weight:
 *
 *    The bundle is 490 KB and LAZY — issue_editor.js injects it when a
 *    reply box mounts, and its mount "never throws at the caller" because
 *    the degraded path is the default. This file is `defer`-loaded
 *    unconditionally on both pages and renders the thread synchronously.
 *    Reading a thread would start depending on a network fetch that is
 *    allowed to fail, and a failed fetch would cost the whole thread its
 *    formatting instead of costing the reply box its toolbar.
 *
 *    The dialect here is NARROWER than CommonMark on purpose, and it is
 *    shared with a converter in another repository: headings collapse to
 *    one level, blockquotes have no lazy continuation, an image renders
 *    only for a minted attachment path. A syntax tree still has to be
 *    walked into those rules, so the swap buys a tokenizer and none of the
 *    decisions.
 *
 *    CodeMirror hands back a Lezer tree of positions, which issue_editor.js
 *    uses to HIDE marker characters. It never builds semantic DOM and has
 *    never been asked to.
 *
 *    So: two small implementations of one frozen spec, each conformant, is
 *    the model — not one library. What keeps them honest is a differential
 *    test against a reference implementation
 *    (tests/test_issue_markdown_rendering.py). The next report of "the box
 *    and the thread disagree" about some OTHER construct deserves the same
 *    treatment rather than a one-off patch.
 */
(function (global) {
  "use strict";

  // ── URLs ──────────────────────────────────────────────────────────────

  var SAFE_SCHEMES = { http: true, https: true, mailto: true };

  /** The destination to put in `href`, or null when the link must not be
   *  built at all.
   *
   *  Exported on `AgnesIssueMarkdown` as well as used here. The drawer's
   *  "Page" link (`renderContext` in issue_pages.js) renders a stored
   *  `page_url` the reporter supplied, and needs exactly this answer about
   *  it. One allowlist per page and not two: a second copy is the drift
   *  where one of them keeps admitting a scheme the other has dropped.
   */
  /** The one shape of image URL this renderer will actually LOAD, or null.
   *
   *  A same-origin path this instance itself minted for a file that came
   *  with a support comment: `/api/issues/<id>/attachments/<id>`, relative,
   *  with no scheme and no host. Everything else — including an `https://`
   *  image on any host at all, including this one spelled absolutely —
   *  keeps rendering as its own source text.
   *
   *  **This is not fussiness, and the asymmetry with links is deliberate.**
   *  A comment body is written by whoever can reach the customer's support
   *  tracker. A link is something the reader chooses to follow; an image is
   *  fetched the instant the thread renders, so an arbitrary remote one is a
   *  tracking pixel that reports the reporter's IP address and the moment
   *  they opened the thread, with no click and no way to decline. The
   *  allowlist is the URL SHAPE rather than a host, because a host check
   *  would still admit any other image on this instance's own origin.
   *
   *  A leading `//` is excluded by construction: the pattern demands
   *  `/api/` immediately, so `//evil.example/api/issues/x/attachments/y`
   *  — a protocol-relative URL to another host — does not match.
   */
  // The character class mirrors `ATTACHMENT_ID_RE` in
  // src/models/issue_reports.py, which the receiver, the fetch and the serve
  // route all share. It cannot import it across the language boundary, so it
  // names it instead: widen one without the other and this renders source
  // text for a file the server happily serves.
  var MINTED_ATTACHMENT_RE = /^\/api\/issues\/[A-Za-z0-9_-]{1,128}\/attachments\/[A-Za-z0-9_-]{1,128}$/;

  function mintedAttachmentPath(raw) {
    var url = String(raw == null ? "" : raw).trim();
    return MINTED_ATTACHMENT_RE.test(url) ? url : null;
  }

  function safeUrl(raw) {
    var url = String(raw == null ? "" : raw).trim();
    if (!url) return null;
    // Probe a copy with every C0 control and space removed: browsers ignore
    // those when resolving a scheme, so "java\tscript:alert(1)" navigates
    // while a naive prefix test on the raw string says it is harmless. The
    // ORIGINAL string is what gets used if the probe passes — stripping for
    // real would rewrite legitimate destinations.
    var probe = url.replace(/[\u0000-\u0020\u007f]/g, "");
    var scheme = /^([a-zA-Z][a-zA-Z0-9+.\-]*):/.exec(probe);
    if (scheme) return SAFE_SCHEMES[scheme[1].toLowerCase()] ? url : null;
    // No scheme. A protocol-relative "//host/path" still leaves the instance
    // for a host the author picked, with no scheme on the page to judge it
    // by — refuse it and let the source text speak. Anything else is a
    // relative path or a fragment, which stays inside this instance.
    //
    // Two slashes, and a BACKSLASH counts as one: for a special scheme the
    // URL parser's relative-slash state treats `\` exactly like `/`, so
    // "/\evil.example" and "\\evil.example" both resolve to
    // https://evil.example/ — verified on node. Testing only for "//" let
    // the very destination this refuses through by typing it sideways.
    if (/^[/\\][/\\]/.test(probe)) return null;
    return url;
  }

  // ── Inline ────────────────────────────────────────────────────────────
  //
  // One left-to-right pass. Code spans win over everything, which is what
  // makes a glob in backticks survive; then images (refused), links, strong,
  // em, strikethrough. Anything unclaimed accumulates as literal text.

  /** How far an unterminated `[`, `(` or emphasis run may be chased before
   *  the construct is declared "not one".
   *
   *  It is here for cost, not for taste. Without it every opening delimiter
   *  scans the whole remaining body, so a comment of nothing but "[" is
   *  quadratic: 8 000 of them measured 0.6 s on node and 32 000 took 9.8 s,
   *  which on this page is a frozen tab — and a comment synced from an
   *  external tracker is not bounded by the reply box's maxlength. With the
   *  bound each opener does a fixed amount of work and the pass is linear.
   *
   *  1000 is not arbitrary: CommonMark caps a link label at 999 characters
   *  for the same reason. The cost is that a link whose label or destination
   *  runs past it, or emphasis spanning more than a thousand characters,
   *  renders as its own source text — which is what this renderer does with
   *  everything it declines.
   *
   *  It bounds how far a scan SEARCHES, never how long a delimiter run IS —
   *  `runLength` measures runs in full, and capping one there erased text
   *  (see matchCodeSpan).
   *
   *  EMPHASIS NO LONGER USES IT. This paragraph used to end "worth doing the
   *  day emphasis needs another rule anyway", describing CommonMark's own
   *  fix: one delimiter-run pass per parseInline, with the matching done
   *  over that array. That day came, because the forward scan was getting
   *  emphasis WRONG as well as slowly, and the pass is now `processEmphasis`.
   *  The case this paragraph was written about, "**a " repeated to the 8 000
   *  character cap, went from 27 ms to 1.8 ms.
   *
   *  What still scans forward, and so still needs the bound, is `[`, `(` and
   *  code spans: 8 000 unclosed brackets measure ~14 ms. Those are worth the
   *  same treatment the day one of them needs another rule. */
  var MAX_INLINE_SCAN = 1000;

  /** Deepest an emphasis run may nest inside another.
   *
   *  `renderInlineInto` walks the tree recursively, so nesting depth is stack
   *  depth, and the tree is built from text an external tracker chose. "*a "
   *  three thousand times followed by " b*" three thousand times is a legal
   *  18 KB comment nesting three thousand deep, and rendering it threw
   *  `RangeError: Maximum call stack size exceeded`. `renderMarkdownInto`
   *  (issue_pages.js) catches that and falls back to plain text, so ONE such
   *  run costs the whole comment its formatting.
   *
   *  The forward scan this file used before capped nesting as a side effect
   *  of capping how far an opener would look. Delimiter runs do not scan, so
   *  the bound has to be said out loud. Past it the delimiters stay literal,
   *  which is what this renderer does with everything it declines and the
   *  same answer MAX_BLOCK_DEPTH gives a list nested too deep. Twelve is far
   *  beyond the two levels `***bold italic***` needs. */
  var MAX_INLINE_DEPTH = 12;

  /** Content of a code span, CommonMark's stripping rules cut to size. */
  function stripCodeSpan(value) {
    var v = value.replace(/\n/g, " ");
    if (v.length > 2 && v.charAt(0) === " " && v.charAt(v.length - 1) === " " && /[^ ]/.test(v)) {
      v = v.slice(1, -1);
    }
    return v;
  }

  /** How many of `ch` run consecutively from `i`. Always the TRUE length.
   *
   *  It used to take a `cap`, and every caller but one passed `Infinity`.
   *  The one that did not was the old emphasis matcher, which read at most
   *  three — and the parameter is gone with it rather than left as an option
   *  nobody takes, because capping a run where it did not belong is a real
   *  bug this file has already had: it silently split one run into two equal
   *  halves that then matched each other (see matchCodeSpan). Measuring
   *  honestly is linear anyway, since each character belongs to exactly one
   *  run, so the bound never bought anything. */
  function runLength(text, i, ch) {
    var end = i;
    while (text.charAt(end) === ch) end++;
    return end - i;
  }

  /** The code span opening at `start`, or null if its run never closes.
   *
   *  Scanned by hand rather than with the obvious ``/^(`+)([\s\S]*?)\1(?!`)/``
   *  because that regex is CUBIC on input an external tracker can hand us: a
   *  long backtick run followed by single backticks makes the engine retry
   *  every opening length against every closing position. Measured on node,
   *  one 8 KB body of that shape took 27 SECONDS in a single `exec`, and
   *  parseInline runs it once per backtick. This scan reads each character a
   *  bounded number of times instead. */
  function matchCodeSpan(text, start) {
    // Both runs are measured in full. Capping them at MAX_INLINE_SCAN let a
    // run of 2 000 backticks read as two runs of 1 000 — an opener and a
    // closer of equal length — so the whole run vanished into an empty code
    // span, taking 2 000 characters of the reader's text with it (#2644).
    var openLength = runLength(text, start, "`");
    var open = start + openLength;
    // Bounded like every other scan here. Nothing needs it under the 8 000
    // character cap both write paths enforce on a body (app/api/issues.py,
    // app/api/support.py), but leaving one scanner unbounded makes that cap
    // load-bearing, and a cap in another file is a poor place to keep a
    // performance guarantee.
    var limit = Math.min(text.length, open + MAX_INLINE_SCAN);
    var i = open;
    while (i < limit) {
      if (text.charAt(i) !== "`") {
        i++;
        continue;
      }
      var closeLength = runLength(text, i, "`");
      // Only a run of exactly the same length closes the span; a longer one
      // is ordinary text, as CommonMark has it.
      if (closeLength === openLength) return { value: text.slice(open, i), length: i + closeLength - start };
      i += closeLength;
    }
    return null;
  }

  /** Index of the `close` that balances the `open` at `from`, or -1 within
   *  MAX_INLINE_SCAN characters. */
  function matchBalanced(text, from, open, close) {
    var depth = 0;
    var limit = Math.min(text.length, from + MAX_INLINE_SCAN);
    for (var i = from; i < limit; i++) {
      var c = text.charAt(i);
      if (c === open) depth++;
      else if (c === close && --depth === 0) return i;
    }
    return -1;
  }

  /** `[label](destination)` starting at `start`, or null. */
  function matchLink(text, start) {
    var labelEnd = matchBalanced(text, start, "[", "]");
    if (labelEnd < 0 || text.charAt(labelEnd + 1) !== "(") return null;
    var destEnd = matchBalanced(text, labelEnd + 1, "(", ")");
    if (destEnd < 0) return null;
    var inner = text.slice(labelEnd + 2, destEnd);
    var parts = /^\s*(\S*)(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?\s*$/.exec(inner);
    if (!parts) return null;
    var dest = parts[1];
    if (dest.charAt(0) === "<" && dest.charAt(dest.length - 1) === ">") dest = dest.slice(1, -1);
    return { label: text.slice(start + 1, labelEnd), href: dest, length: destEnd + 1 - start };
  }

  /** CommonMark's delimiter-run flanking rules, which decide whether a run
   *  of `*` or `_` may open emphasis, close it, both, or neither.
   *
   *  `before` and `after` are the characters either side of the WHOLE run,
   *  empty at the ends of the text — which count as whitespace, exactly as
   *  the spec says a line boundary does.
   *
   *  This replaced a forward scan that asked "is there a closer after this
   *  opener", and the difference is not a detail. That scan matched the
   *  FIRST closer it could rather than the nearest opener to each closer,
   *  knew nothing of punctuation flanking, and had no rule of three — so
   *  `use **\/*.csv as the glob` came out `use *<em>\/</em>.csv`, text the
   *  writer never typed and the reply box's own preview never showed. 45 of
   *  114 spec and glob cases disagreed with CommonMark before this. */
  /** The whole character ending at `i`, and the whole character starting at
   *  `i`. Empty at the ends of the text, which count as whitespace exactly
   *  as a line boundary does.
   *
   *  `charAt` is not enough and that was a real bug. A JavaScript string is
   *  UTF-16, so anything outside the Basic Multilingual Plane is two code
   *  units, and `charAt` beside one hands the flanking test a lone
   *  surrogate. No Unicode property matches half a character, so every emoji
   *  read as "not punctuation" and `a😀_x_😀b` kept its underscores where
   *  CommonMark italicises — 7 of 20 astral cases. The categories were right
   *  by then; the READ was wrong. */
  function charEndingAt(text, i) {
    if (i <= 0) return "";
    var code = text.charCodeAt(i - 1);
    var isLowSurrogate = code >= 0xdc00 && code <= 0xdfff;
    return isLowSurrogate && i >= 2 ? text.slice(i - 2, i) : text.charAt(i - 1);
  }

  function charStartingAt(text, i) {
    if (i >= text.length) return "";
    var code = text.charCodeAt(i);
    var isHighSurrogate = code >= 0xd800 && code <= 0xdbff;
    return isHighSurrogate ? text.slice(i, i + 2) : text.charAt(i);
  }

  /** `before` and `after` are each ONE character, whole — never half of a
   *  surrogate pair. See charEndingAt. */
  function flanking(ch, before, after) {
    var afterWs = after === "" || /\s/.test(after);
    var beforeWs = before === "" || /\s/.test(before);
    var afterPunct = !afterWs && PUNCT.test(after);
    var beforePunct = !beforeWs && PUNCT.test(before);
    var left = !afterWs && (!afterPunct || beforeWs || beforePunct);
    var right = !beforeWs && (!beforePunct || afterWs || afterPunct);
    if (ch === "_") {
      // An underscore inside a word never opens or closes, or every
      // snake_case_identifier in a bug report turns into italics.
      return { canOpen: left && (!right || beforePunct), canClose: right && (!left || afterPunct) };
    }
    return { canOpen: left, canClose: right };
  }

  /** What CommonMark counts as punctuation for flanking, which is its own
   *  definition verbatim: every character in the Unicode `P` (punctuation)
   *  or `S` (symbol) general categories.
   *
   *  Said with property escapes rather than as ranges, because listing them
   *  is what got this wrong twice. The first version was a hand-listed set
   *  missing nine ASCII characters, so `set x=_value_ in the config`
   *  rendered literally where CommonMark italicises `value` — 89 mismatches
   *  in an 8 000-case fuzz. The second covered ASCII and the typographic
   *  ranges a tracker carries, and still missed the whole `S` category:
   *  `the invoice shows €_500_€` is 14 of 64 currency and sign cases that
   *  disagreed. There is no third list worth writing.
   *
   *  `\p{…}` needs the `u` flag and is ES2018 — Safari 11.1, well under the
   *  17.1 floor icon_sprite.js already works around. A browser without it
   *  fails to parse this file, which leaves `AgnesIssueMarkdown` undefined
   *  and issue_pages.js rendering the comment as plain text: the degraded
   *  path this file already promises, not a blank thread. */
  var PUNCT = /[\p{P}\p{S}]/u;

  /** CommonMark's "process emphasis": walk the delimiter runs left to right
   *  and, for each one that can close, match it against the NEAREST opener
   *  that can pair with it.
   *
   *  `delims` is in document order, each entry holding the text node that
   *  carries its literal characters. A matched pair takes one or two
   *  characters off each end, wraps everything between them in an `em` or
   *  `strong`, and kills the delimiters it swallowed. Whatever is never
   *  matched keeps its characters and renders as the text it is, which is
   *  what this renderer does with everything it declines.
   *
   *  `openersBottom` is the spec's own bound on the backward search: once a
   *  closer of a given shape has failed to find an opener, no later closer
   *  of that shape needs to look further back than this one did. Without it
   *  a body of nothing but asterisks re-scans the whole list per closer. */
  /** Take every node strictly between `from` and `to` off the list and put
   *  the ones with anything in them into `sink`.
   *
   *  Shared by `wrapNodes` and `flatten` because it is the same loop: both
   *  empty a run of the list, both drop the bookkeeping keys on the way out,
   *  and both skip a delimiter an earlier pair emptied. `***foo* bar**`
   *  resolves inner-first, so by the time the outer pair wraps the range it
   *  holds a text node with nothing left in it. */
  function detachRun(from, to, sink) {
    var node = from.next;
    while (node && node !== to) {
      var next = node.next;
      delete node.prev;
      delete node.next;
      delete node.depth;
      if (node.type !== "text" || node.value !== "") sink.push(node);
      node = next;
    }
  }

  /** How deep the deepest node strictly between `from` and `to` already
   *  nests. Only a node still at the top level of the list carries `depth`;
   *  one moved inside a wrapper loses it, because its parent's own depth
   *  accounts for it from then on. */
  function rangeDepth(from, to) {
    var max = 0;
    var node = from.next;
    while (node && node !== to) {
      if (node.depth > max) max = node.depth;
      node = node.next;
    }
    return max;
  }

  /** Move everything strictly between `from` and `to` into one `tag` node,
   *  left where the range was. `depth` is its nesting depth, measured by the
   *  caller, which had to measure it anyway to decide whether to wrap. */
  function wrapNodes(from, to, tag, depth) {
    var wrapper = { type: tag, children: [], depth: depth };
    detachRun(from, to, wrapper.children);
    wrapper.prev = from;
    wrapper.next = to;
    from.next = wrapper;
    to.prev = wrapper;
  }

  function processEmphasis(delims) {
    var openersBottom = {};
    var closerIdx = 0;
    while (closerIdx < delims.length) {
      var closer = delims[closerIdx];
      if (!closer.canClose || closer.length === 0) {
        closerIdx++;
        continue;
      }
      var key = closer.ch + (closer.canOpen ? "o" : "-") + (closer.origLength % 3);
      var bottom = openersBottom[key] == null ? -1 : openersBottom[key];
      var openerIdx = closerIdx - 1;
      var opener = null;
      while (openerIdx > bottom) {
        var cand = delims[openerIdx];
        if (cand.length > 0 && cand.ch === closer.ch && cand.canOpen) {
          // The rule of three: when either delimiter of a pair could also
          // play the other role, a combined run length divisible by three
          // forbids the match unless BOTH are. It is the rule that keeps
          // `use **\/*.csv as the glob` literal.
          var oddMatch =
            (closer.canOpen || cand.canClose) &&
            (closer.origLength + cand.origLength) % 3 === 0 &&
            !(closer.origLength % 3 === 0 && cand.origLength % 3 === 0);
          if (!oddMatch) {
            opener = cand;
            break;
          }
        }
        openerIdx--;
      }
      if (!opener) {
        openersBottom[key] = closerIdx - 1;
        // A run that cannot open either will never be anyone's opener, so
        // it is done: skipping it here is what stops the next closer
        // walking back over it again.
        if (!closer.canOpen) closer.length = 0;
        closerIdx++;
        continue;
      }
      var depth = rangeDepth(opener.node, closer.node) + 1;
      if (depth > MAX_INLINE_DEPTH) {
        // Declined, not deferred: recording it as "no opener found" is what
        // stops the next closer walking back over the same range again.
        openersBottom[key] = closerIdx - 1;
        closerIdx++;
        continue;
      }
      var useStrong = opener.length >= 2 && closer.length >= 2;
      var used = useStrong ? 2 : 1;
      wrapNodes(opener.node, closer.node, useStrong ? "strong" : "em", depth);
      // Everything between the pair is now inside it, so it can no longer
      // pair with anything outside.
      for (var k = openerIdx + 1; k < closerIdx; k++) delims[k].length = 0;
      opener.length -= used;
      closer.length -= used;
      opener.node.value = opener.node.value.slice(used);
      closer.node.value = closer.node.value.slice(used);
      if (closer.length === 0) closerIdx++;
    }
  }

  /** `~~struck~~` at `i`, or null.
   *
   *  Its own function rather than a case in the emphasis pass, because the
   *  rules genuinely differ: GFM's tilde run is EXACTLY two — one is not a
   *  mark and three is not a longer one — so there is no run length to
   *  carry, no ***x*** analogue, and no word-boundary rule of the sort `_`
   *  needs. Folding it in would have meant a `marks` value that means
   *  something different per delimiter.
   *
   *  Same bound as everything else here: a run that never closes is chased
   *  at most MAX_INLINE_SCAN characters and then the source text stands. */
  function matchStrike(text, i) {
    // Measured in FULL, never capped — the same fault that made a long
    // backtick run read as a matching pair would make "~~~~" read as two
    // marks and swallow what is between them (see matchCodeSpan).
    if (runLength(text, i, "~") !== 2) return null;
    var from = i + 2;
    var opener = text.charAt(from);
    if (!opener || /\s/.test(opener)) return null;
    var limit = Math.min(text.length, from + MAX_INLINE_SCAN);
    var search = from;
    while (search < limit) {
      var at = text.indexOf("~", search);
      if (at < 0 || at >= limit) return null;
      var run = runLength(text, at, "~");
      if (run === 2 && !/\s/.test(text.charAt(at - 1))) {
        return { text: text.slice(from, at), length: at + 2 - i };
      }
      search = at + run;
    }
    return null;
  }

  /** `text` -> a list of inline AST nodes. `inLink` suppresses nested
   *  links, which would otherwise build an <a> inside an <a>.
   *
   *  The nodes are built as a DOUBLY-LINKED LIST and flattened at the end,
   *  because emphasis is resolved in a second pass over them: a matched
   *  pair has to wrap an arbitrary range that was already emitted, and
   *  splicing that range out of an array would move every index the
   *  delimiter list is holding. The list is private to this function, and
   *  `prev`/`next` never leave it. */
  function parseInline(text, inLink) {
    var head = { type: "sentinel" };
    var tail = head;
    var delims = [];
    var buf = "";
    var i = 0;

    function push(node) {
      node.prev = tail;
      node.next = null;
      tail.next = node;
      tail = node;
      return node;
    }

    function flush() {
      if (buf) {
        push({ type: "text", value: buf });
        buf = "";
      }
    }

    while (i < text.length) {
      var ch = text.charAt(i);

      if (ch === "`") {
        var span = matchCodeSpan(text, i);
        if (span) {
          flush();
          push({ type: "code", value: stripCodeSpan(span.value) });
          i += span.length;
          continue;
        }
        // The run never closes, so all of it is literal. Skipping it WHOLE
        // rather than one character at a time is what keeps a body of
        // nothing but backticks from re-scanning the rest of the text once
        // per backtick.
        var run = runLength(text, i, "`");
        buf += text.slice(i, i + run);
        i += run;
        continue;
      } else if (ch === "!" && text.charAt(i + 1) === "[") {
        var img = matchLink(text, i + 1);
        if (img) {
          // A file this instance fetched and serves renders as the picture;
          // every other image URL keeps its source text, which is what this
          // renderer does with everything it declines. See
          // `mintedAttachmentPath`.
          var minted = mintedAttachmentPath(img.href);
          if (minted) {
            flush();
            push({ type: "image", src: minted, alt: img.label });
          } else {
            buf += text.slice(i, i + 1 + img.length);
          }
          i += 1 + img.length;
          continue;
        }
        // Not an image, and `matchLink` has just said the `[` starts no link
        // either — so take both characters rather than dropping back and
        // asking the same question again one character later.
        buf += text.slice(i, i + 2);
        i += 2;
        continue;
      } else if (ch === "[" && !inLink) {
        var link = matchLink(text, i);
        if (link) {
          // A minted attachment path as well as the scheme allowlist: a
          // non-image attachment arrives as an ordinary link to the same
          // route, and `safeUrl` refuses a relative URL by design.
          var href = safeUrl(link.href) || mintedAttachmentPath(link.href);
          if (href) {
            flush();
            push({ type: "link", href: href, children: parseInline(link.label, true) });
          } else {
            // Refused: the source text stands where the anchor would have.
            buf += text.slice(i, i + link.length);
          }
          i += link.length;
          continue;
        }
      } else if (ch === "*" || ch === "_") {
        // The run is emitted as the literal text it is and recorded; whether
        // it turns into emphasis is decided after the whole line is scanned,
        // by processEmphasis. Nothing scans forward from here.
        var runLen = runLength(text, i, ch);
        var flank = flanking(ch, charEndingAt(text, i), charStartingAt(text, i + runLen));
        flush();
        delims.push({
          node: push({ type: "text", value: text.slice(i, i + runLen) }),
          ch: ch,
          length: runLen,
          origLength: runLen,
          canOpen: flank.canOpen,
          canClose: flank.canClose,
        });
        i += runLen;
        continue;
      } else if (ch === "~") {
        var struck = matchStrike(text, i);
        if (struck) {
          flush();
          push({ type: "del", children: parseInline(struck.text, inLink) });
          i += struck.length;
          continue;
        }
        // Whatever the run was, it is literal — and taking it WHOLE is what
        // keeps a body of nothing but tildes linear, exactly as the backtick
        // branch above does.
        var tildes = runLength(text, i, "~");
        buf += text.slice(i, i + tildes);
        i += tildes;
        continue;
      }

      buf += ch;
      i++;
    }
    flush();
    processEmphasis(delims);
    return flatten(head);
  }

  /** The linked list above as the plain array the rest of the file expects,
   *  dropping the links and any delimiter node emphasis emptied out. */
  function flatten(head) {
    var out = [];
    detachRun(head, null, out);
    return out;
  }

  // ── Blocks ────────────────────────────────────────────────────────────

  /** Deepest nesting the renderer will build, lists and blockquotes alike.
   *
   *  `parseList`, `parseQuote` and `parseBlocks` recurse into each other
   *  once per level, so without a cap a comment whose indentation nests a
   *  few thousand deep overflows the JavaScript stack and `render` THROWS —
   *  taking the whole comment thread with it, on input an external tracker
   *  chose. Past the cap the deeper lines render as the text they are.
   *  Eight is far beyond any list or quote a person writes in a support
   *  reply. Blockquotes count against the SAME budget rather than getting
   *  their own: what has to stay bounded is the depth of the recursion, and
   *  `> > > - x` alternates between the two. */
  var MAX_BLOCK_DEPTH = 8;

  var FENCE = /^ {0,3}(`{3,}|~{3,})(.*)$/;
  var ITEM = /^( *)([-*+]|\d{1,9}[.)])( +)(.*)$/;
  /** A task-list item's marker, GFM's: the space after it is required, so
   *  "[x]done" is an ordinary bullet whose text happens to start that way. */
  var TASK = /^\[([ xX])\](?: +|$)/;
  /** ATX heading only. A space after the hashes is required — otherwise
   *  every "#2643" in a bug report becomes a heading. The level is not
   *  captured because it is not used: every level renders alike. */
  var HEADING = /^ {0,3}#{1,6}(?: |$)/;
  /** The same opener without the space, so `headingText` strips exactly what
   *  `HEADING` matched rather than a second spelling of it. */
  var HEADING_OPEN = /^ {0,3}#{1,6}/;
  var QUOTE = /^ {0,3}>/;

  /** How many spaces open `line`.
   *
   *  A hand loop rather than a leading-spaces regex match: this is called
   *  for every line by two or three of the block scanners, and the regex
   *  form allocates a match array and a substring each time to answer a
   *  question about character codes. */
  function leadingSpaces(line) {
    var n = 0;
    while (line.charCodeAt(n) === 32) n++;
    return n;
  }

  function isFenceOpen(line) {
    var m = FENCE.exec(line);
    // An info string may not contain a backtick when the fence is backticks,
    // or "`a` and `b`" reads as the opening of a code block.
    return m && !(m[1].charAt(0) === "`" && m[2].indexOf("`") >= 0) ? m : null;
  }

  /** The heading's own text: the hashes off the front, and a closing run
   *  off the back ("## Steps ##" is decoration on both sides, not content). */
  function headingText(line) {
    var body = line.slice(HEADING_OPEN.exec(line)[0].length).trim();
    return body.replace(/ +#+$/, "").replace(/^#+$/, "");
  }

  /** Is the whole line a thematic break?
   *
   *  One pass over the characters, rather than `/^ {0,3}([-*_])( *\1){2,} *$/`
   *  — that shape nests one quantifier inside another, which is how a regex
   *  over text an external tracker chose goes exponential.
   *
   *  It also allocates nothing. The first version stripped the spaces with
   *  `line.replace(/ /g, "")` and tested the copy, which is a whole-line
   *  allocation plus up to three regex tests on EVERY line the block
   *  scanner looks at, to answer a question almost every line settles on
   *  its first character (measured: 36% of the render time of an ordinary
   *  comment). */
  function isThematicBreak(line) {
    var i = leadingSpaces(line);
    if (i > 3) return false;
    var ch = line.charAt(i);
    if (ch !== "-" && ch !== "*" && ch !== "_") return false;
    var count = 0;
    for (; i < line.length; i++) {
      var c = line.charAt(i);
      if (c === ch) count++;
      else if (c !== " ") return false;
    }
    return count >= 3;
  }

  /** One pipe-table row's cells: the optional outer pipes dropped, each cell
   *  trimmed.
   *
   *  There IS a second GFM pipe-table parser in this codebase —
   *  `app/web/static/js/file_preview.js` has its own `isDelimiterRow` /
   *  `splitCells` / `tableNode` for previewing a markdown FILE. The two are
   *  deliberately not shared (that one is a self-contained IIFE on a
   *  different page, and it accepts a looser delimiter row and honours
   *  backslash escapes, which this dialect does not have), but a fix to
   *  either is worth carrying to the other.
   *
   *  A `|` inside a cell splits it, and backticks do NOT rescue one — GFM
   *  escapes it with a backslash and this dialect has no backslash escapes
   *  (see the header). Splitting first is also what keeps the scan linear. */
  function tableCells(line) {
    var t = line.trim();
    if (t.charAt(0) === "|") t = t.slice(1);
    if (t.charAt(t.length - 1) === "|") t = t.slice(0, -1);
    return t.split("|").map(function (cell) {
      return cell.trim();
    });
  }

  /** The delimiter row's cells, or null if this line is not one.
   *
   *  It returns the cells rather than a boolean because its only caller
   *  needs the column COUNT straight afterwards, and splitting an 8 000-
   *  column row twice to answer two questions about it is work nobody
   *  asked for.
   *
   *  Split-then-test for the same reason isThematicBreak does it: the one
   *  regex for a repeated group nests quantifiers. */
  function delimiterCells(line) {
    if (line.indexOf("-") < 0) return null;
    var cells = tableCells(line);
    return cells.every(function (cell) {
      return /^:?-+:?$/.test(cell);
    })
      ? cells
      : null;
  }

  /** The header cells of a GFM pipe table starting at `lines[i]`, or null.
   *
   *  The header line must carry a `|`, which is what keeps "---" over "---"
   *  from reading as a one-column table rather than the rule it is. */
  function tableAt(lines, i) {
    var head = lines[i];
    if (leadingSpaces(head) > 3 || head.indexOf("|") < 0) return null;
    // The delimiter row's own indentation counts too, and for the same
    // reason the header's does: past three spaces GFM stops reading it as
    // table syntax. Checking only the header let a four-space-indented line
    // of dashes under a line with a pipe in it become a delimiter row, so
    // an empty table appeared and the reader's indented prose vanished into
    // its syntax.
    var next = lines[i + 1];
    var delim = next == null || leadingSpaces(next) > 3 ? null : delimiterCells(next);
    if (!delim) return null;
    var header = tableCells(head);
    // GFM: the two rows have to agree on how many columns there are, or it
    // is not a table at all.
    if (header.length !== delim.length) return null;
    return header;
  }

  /** Which block construct claims `lines[i]`, or null for ordinary prose.
   *
   *  THE precedence order, written once. Four questions are asked of a line
   *  — which construct does `parseBlocks` build, may a paragraph swallow it,
   *  does it end a table's body, does it continue a list — and they used to
   *  be answered by three separate encodings of this list: the branch order
   *  here, an or-chain beside it, and a hand-written "a rule beats a bullet"
   *  test inside `parseList`. Two of the three needed repairing by hand in a
   *  single change, because `- - -` matches the rule pattern AND the item
   *  pattern, so it was an <hr> at the top of a comment and a nested bullet
   *  reading "-" three lines into one. A precedence question needs an
   *  ORDERED answer, and a boolean cannot carry one.
   *
   *  `"table"` is the one kind whose test looks at the NEXT line as well,
   *  which is why `parseTable` accepts it on a body row rather than ending
   *  there: a table whose body happens to be followed by a second delimiter
   *  row would otherwise read its own first row as the header of a new
   *  table, and the reader would get two tables where one was meant, the
   *  first of them empty. */
  /** Every character that can OPEN one of the constructs below, as the
   *  first non-space on a line. A table is the exception and is not here:
   *  its header needs a `|` somewhere, not at the front. */
  var BLOCK_OPENERS = "`~#-*_>+0123456789";

  /** `blockAt` without the table question — the five constructs a line
   *  settles by itself.
   *
   *  Split out for `parseTable`, which must not ask it: `tableAt` looks at
   *  the line AFTER the one it is given, so asking a body row would read
   *  the row after a second delimiter row as a new table's header and hand
   *  the reader two tables, the first empty. Asking it there is also the
   *  expensive half of the loop, for an answer that is then discarded. */
  function blockAtNoTable(lines, i, nestable) {
    var line = lines[i];
    var ch = line.charAt(leadingSpaces(line));
    // One character answers for ordinary prose, which is most of a comment.
    // Without this gate a paragraph pays five regex batteries per line —
    // measured at 43% of the render time of one.
    if (!ch || BLOCK_OPENERS.indexOf(ch) < 0) return null;
    if (isFenceOpen(line)) return "fence";
    if (HEADING.test(line)) return "heading";
    if (isThematicBreak(line)) return "rule";
    if (nestable && QUOTE.test(line)) return "quote";
    if (nestable && ITEM.test(line)) return "item";
    return null;
  }

  function blockAt(lines, i, nestable) {
    var kind = blockAtNoTable(lines, i, nestable);
    // A table outranks a list item and nothing else, so it is asked only
    // where it could still win — and last, because it is the one test that
    // reads a second line.
    if (kind === null || kind === "item") {
      if (tableAt(lines, i)) return "table";
    }
    return kind;
  }

  /** The blockquote starting at `start`. Every line carries its own `>`:
   *  there is no lazy continuation here (see the header). */
  function parseQuote(lines, start, depth, track) {
    var inner = [];
    var innerAt = [];
    var i = start;
    while (i < lines.length && QUOTE.test(lines[i])) {
      // One optional space after the marker is the marker's, per CommonMark;
      // anything beyond it is the quoted content's own indentation.
      inner.push(lines[i].replace(/^ {0,3}> ?/, ""));
      innerAt.push(i);
      i++;
    }
    return { node: { type: "quote", children: parseBlocks(inner, depth + 1, nested(track, innerAt)) }, next: i };
  }

  /** Does `lines[i]` continue the body of the table above it? */
  function isTableRow(lines, i, nestable) {
    var line = lines[i];
    return line != null && !!line.trim() && line.indexOf("|") >= 0 && !blockAtNoTable(lines, i, nestable);
  }

  /** Does `line` close the code block `fence` (an isFenceOpen match) opened?
   *  A closing fence is an opening one with nothing after it. */
  function closesFence(line, fence) {
    var close = FENCE.exec(line);
    return !!(
      close &&
      !close[2].trim() &&
      close[1].charAt(0) === fence[1].charAt(0) &&
      close[1].length >= fence[1].length
    );
  }

  function parseTable(lines, start, header, nestable) {
    var rows = [];
    var i = start + 2;
    while (isTableRow(lines, i, nestable)) {
      var cells = tableCells(lines[i]);
      var row = [];
      // GFM: a short row is padded and a long one truncated, so the table is
      // rectangular whatever arrives and no cell lands under no column.
      for (var c = 0; c < header.length; c++) {
        row.push(parseInline(cells[c] == null ? "" : cells[c], false));
      }
      rows.push(row);
      i++;
    }
    return {
      node: {
        type: "table",
        header: header.map(function (cell) {
          return parseInline(cell, false);
        }),
        rows: rows,
      },
      next: i,
    };
  }

  function parseList(lines, start, depth, track) {
    var first = ITEM.exec(lines[start]);
    var ordered = /\d/.test(first[2].charAt(0));
    var startNumber = ordered ? parseInt(first[2], 10) : 1;
    var items = [];
    var i = start;
    // CommonMark's tight/loose distinction: a blank line anywhere inside the
    // list makes every item render as paragraphs, and without one the items
    // render as bare inline content. Getting this wrong is not a bug so much
    // as a list whose rows are a paragraph's worth of space apart.
    var loose = false;

    while (i < lines.length) {
      // Skip blank lines, but only into another item of THIS list — a blank
      // line followed by anything else ends the list and must leave `i` on
      // the blank for the caller.
      var next = i;
      while (next < lines.length && !lines[next].trim()) next++;
      if (next >= lines.length) break;
      var m = ITEM.exec(lines[next]);
      if (!m || /\d/.test(m[2].charAt(0)) !== ordered) break;
      // Matching ITEM is not enough: the line has to be what the ONE
      // precedence order says it is. "- - -" matches both patterns, and
      // asking here rather than re-deciding is what stops it being an <hr>
      // at the top of a comment and a nested bullet three lines into one.
      if (blockAt(lines, next, true) !== "item") break;

      if (next > i) loose = true;
      i = next;
      var contentIndent = m[1].length + m[2].length + m[3].length;
      // A task marker belongs to the ITEM, not to the list: GFM lets a
      // checklist carry an ordinary bullet among its boxes, and reading the
      // flag off the first item would then put a glyph on a row that never
      // had one. `null` means "not a task", which is not the same as
      // unchecked.
      var mark = TASK.exec(m[4]);
      var buf = [mark ? m[4].slice(mark[0].length) : m[4]];
      var bufAt = [i];
      i++;
      // A continuation line aligned under the item's TEXT is indented past
      // `contentIndent` by the width of the marker the first line just lost,
      // and this renderer keeps indentation verbatim under `pre-wrap` — so
      // without this the second line of a checklist item hangs four spaces
      // to the right of the first. Bounded by the marker's own width and
      // applied after the ordinary strip, so a line indented LESS is still
      // a continuation and a deliberately indented block inside the item
      // keeps everything past the marker's worth. The break test below
      // deliberately uses the UNWIDENED column, so a line indented less is
      // still a continuation — at the cost of the one place this file's
      // "indentation is the information" doctrine bends: a continuation
      // indented fewer than the marker's width past `contentIndent` loses
      // all of it while a deeper one loses exactly that much, so relative
      // indentation inside a checklist item is not preserved for that shape.
      var taskWidth = mark ? mark[0].length : 0;
      while (i < lines.length) {
        if (!lines[i].trim()) {
          var after = i;
          while (after < lines.length && !lines[after].trim()) after++;
          if (after >= lines.length || leadingSpaces(lines[after]) < contentIndent) break;
          for (var b = i; b < after; b++) {
            buf.push("");
            bufAt.push(b);
          }
          loose = true;
          i = after;
          continue;
        }
        if (leadingSpaces(lines[i]) < contentIndent) break;
        var rest = lines[i].slice(contentIndent);
        buf.push(taskWidth ? rest.slice(Math.min(leadingSpaces(rest), taskWidth)) : rest);
        bufAt.push(i);
        i++;
      }
      var checked = mark ? mark[1] !== " " : null;
      var blocks = parseBlocks(buf, depth + 1, nested(track, bufAt));
      if (checked !== null) {
        // The glyph belongs at the head of the item's own PROSE, not beside
        // it: a loose list wraps that prose in a <p>, and a block-level <p>
        // after a sibling span puts the glyph on the line above its own
        // label. Deciding it here means the renderer never has to ask —
        // and an item whose first block is not prose at all (a nested list,
        // a code fence) gets an empty paragraph to carry it, which a tight
        // list renders as the bare glyph it was before.
        if (!blocks.length || blocks[0].type !== "paragraph") {
          blocks.unshift({ type: "paragraph", children: [] });
        }
        blocks[0].children.unshift({ type: "task", checked: checked });
      }
      items.push({ task: checked, blocks: blocks });
    }

    return {
      node: { type: "list", ordered: ordered, start: startNumber, tight: !loose, items: items },
      next: i,
    };
  }

  /** A tracker for lines taken out of a container: `at[i]` is the index,
   *  in the lines the container was parsed from, of `inner[i]`. */
  function nested(track, at) {
    if (!track) return null;
    return {
      at: at.map(function (j) {
        return track.at[j];
      }),
      code: track.code,
    };
  }

  /** Record lines [from, to) of this level as ones a mark may not wrap. */
  function claim(track, from, to) {
    if (!track) return;
    for (var j = from; j < to; j++) track.code[track.at[j]] = true;
  }

  /** `track`, when given, is `{at, code}`: `at[i]` is the SOURCE line that
   *  `lines[i]` came from, through every quote and list item it sits in,
   *  and a fence, the code inside it, a rule and a table's rows set their
   *  source lines in `code`. Only markableLines passes one. */
  function parseBlocks(lines, depth, track) {
    var nestable = depth < MAX_BLOCK_DEPTH;
    var blocks = [];
    var i = 0;

    while (i < lines.length) {
      if (!lines[i].trim()) {
        i++;
        continue;
      }

      var kind = blockAt(lines, i, nestable);

      if (kind === "fence") {
        var fence = isFenceOpen(lines[i]);
        var body = [];
        var opened = i;
        i++;
        while (i < lines.length) {
          if (closesFence(lines[i], fence)) {
            i++;
            break;
          }
          body.push(lines[i]);
          i++;
        }
        claim(track, opened, i);
        // An unclosed fence runs to the end of the comment, as CommonMark
        // says — the alternative is the rest of the thread rendering as
        // prose that was meant to be code.
        blocks.push({ type: "code", value: body.join("\n") });
        continue;
      }

      if (kind === "heading") {
        // Every level builds the same node. The level is dropped here rather
        // than carried and ignored downstream, so there is one place to look
        // when someone asks why "# x" and "###### x" look alike.
        blocks.push({ type: "heading", children: parseInline(headingText(lines[i]), false) });
        i++;
        continue;
      }

      if (kind === "rule") {
        claim(track, i, i + 1);
        blocks.push({ type: "rule" });
        i++;
        continue;
      }

      if (kind === "quote") {
        var quote = parseQuote(lines, i, depth, track);
        blocks.push(quote.node);
        i = quote.next;
        continue;
      }

      if (kind === "table") {
        var table = parseTable(lines, i, tableAt(lines, i), nestable);
        claim(track, i, table.next);
        blocks.push(table.node);
        i = table.next;
        continue;
      }

      if (kind === "item") {
        var list = parseList(lines, i, depth, track);
        blocks.push(list.node);
        i = list.next;
        continue;
      }

      // Reaching here IS `blockAt(lines, i, nestable) === null` — every
      // branch above tested it and fell through — so the first line goes in
      // without asking again. On list-heavy content, where paragraphs are
      // short and numerous, that duplicated battery was 18% of the render.
      var para = [lines[i]];
      i++;
      while (i < lines.length && lines[i].trim() && !blockAt(lines, i, nestable)) {
        // Indentation is KEPT, verbatim. The container is `pre-wrap`, and a
        // bug report's most common content is a pasted traceback, YAML or
        // log whose shape is the information. Stripping it (the first
        // version did) flattened all of that to a single left edge — worse
        // than the plain-text rendering this replaced, which is not a
        // trade markdown is allowed to make.
        para.push(lines[i]);
        i++;
      }
      blocks.push({ type: "paragraph", children: parseInline(para.join("\n"), false) });
    }

    return blocks;
  }

  // ── DOM ───────────────────────────────────────────────────────────────

  function renderInlineInto(nodes, parent) {
    nodes.forEach(function (node) {
      if (node.type === "text") {
        parent.appendChild(document.createTextNode(node.value));
        return;
      }
      if (node.type === "code") {
        var code = document.createElement("code");
        code.textContent = node.value;
        parent.appendChild(code);
        return;
      }
      if (node.type === "task") {
        parent.appendChild(taskMark(node.checked));
        return;
      }
      if (node.type === "image") {
        parent.appendChild(attachmentImage(node));
        return;
      }
      if (node.type === "link") {
        var a = document.createElement("a");
        a.setAttribute("href", node.href);
        a.setAttribute("target", "_blank");
        a.setAttribute("rel", "noopener noreferrer");
        renderInlineInto(node.children, a);
        // "[](https://…)" is a legal link with nothing to click. Show the
        // destination rather than leaving an invisible anchor in the text.
        if (!a.childNodes.length) a.textContent = node.href;
        parent.appendChild(a);
        return;
      }
      // `del` joins these two rather than getting a branch: for all three
      // the element name IS the node type.
      if (node.type === "strong" || node.type === "em" || node.type === "del") {
        var wrap = document.createElement(node.type);
        renderInlineInto(node.children, wrap);
        parent.appendChild(wrap);
      }
    });
  }

  /** An attachment that came with a support comment, as a picture.
   *
   *  Only ever called for a path `mintedAttachmentPath` accepted, so the
   *  destination is this instance's own attachment route and nothing else.
   *
   *  **The error handler is the feature, not defensive habit.** The route
   *  answers 404 for three states a reader cannot tell apart and should not
   *  have to: the bytes have not been fetched yet, the fetch failed, or the
   *  file was past the size the tracker will hand over at all. A broken
   *  image icon says none of that, so a failed load is replaced by the
   *  filename in plain text — which is exactly what the thread showed before
   *  images rendered at all, and is honest about there having been a file.
   *
   *  `alt` carries the filename for the same reason, so a screen reader and
   *  a failed load say the same thing.
   */
  // A tracker reply's files are fetched AFTER its push is answered, so a
  // thread refreshed live can render the picture before its bytes exist. The
  // first 404s are retried on this backoff, about two minutes in all, before
  // the fallback. Bounded, because a file past the tracker's size cap never
  // arrives. The query only defeats a cached 404.
  var ATTACHMENT_RETRY_MS = [5000, 10000, 20000, 40000, 60000];

  function attachmentImage(node) {
    var alt = node.alt || "attachment";
    // A wrapper the handler can rewrite, rather than the <img> replacing
    // ITSELF through `parentNode`: at the moment this runs the image has no
    // parent yet, and reaching for one later couples the fallback to where
    // the caller happened to put it.
    // No class until it needs one: the wrapper is a handle for the error
    // handler, not a styling hook, and a selector nothing matches reads as
    // load-bearing next to two that are.
    var wrap = document.createElement("span");
    var img = document.createElement("img");
    img.setAttribute("class", "iss-attachment");
    img.setAttribute("src", node.src);
    img.setAttribute("alt", alt);
    // Nothing on this page is above the fold before the thread renders, and
    // one thread can carry several of these.
    img.setAttribute("loading", "lazy");
    img.setAttribute("decoding", "async");
    var retries = 0;
    img.addEventListener("error", function () {
      if (retries < ATTACHMENT_RETRY_MS.length) {
        var delay = ATTACHMENT_RETRY_MS[retries++];
        setTimeout(function () {
          // A card that has left the page (the drawer moved on, the thread
          // was repainted) stops asking. Compared to `false`, not falsy, so
          // a DOM without `isConnected` still retries.
          if (img.isConnected === false) return;
          img.setAttribute("src", node.src + (node.src.indexOf("?") === -1 ? "?" : "&") + "retry=" + retries);
        }, delay);
        return;
      }
      wrap.setAttribute("class", "iss-attachment-missing");
      wrap.textContent = alt + " (not available)";
    });
    wrap.appendChild(img);
    return wrap;
  }

  /** The task-list glyph: a MARK, never an <input type="checkbox">.
   *
   *  Ticking a box here would reach nothing — there is no write path back
   *  to the tracker for it — and a disabled control that still looks
   *  clickable is a worse lie than a glyph that never did. `role="img"`
   *  plus a label is what stops a screen reader announcing "ballot box"
   *  instead of the state the glyph is carrying. */
  function taskMark(checked) {
    var mark = document.createElement("span");
    mark.setAttribute("class", "iss-task-mark");
    mark.setAttribute("role", "img");
    mark.setAttribute("aria-label", checked ? "done" : "not done");
    mark.textContent = checked ? "\u2611" : "\u2610";
    return mark;
  }

  function renderBlockInto(block, parent) {
    if (block.type === "paragraph") {
      var p = document.createElement("p");
      renderInlineInto(block.children, p);
      parent.appendChild(p);
      return;
    }
    if (block.type === "code") {
      var pre = document.createElement("pre");
      var code = document.createElement("code");
      code.textContent = block.value;
      pre.appendChild(code);
      parent.appendChild(pre);
      return;
    }
    if (block.type === "heading") {
      // h4, and only h4, whatever the source level. The drawer's own outline
      // is h2 (the report title) then h3 (Comments), so a comment's heading
      // sits exactly one step under the section that holds it — which is
      // both the right document outline and the one visual step the dialect
      // asks for.
      var h = document.createElement("h4");
      renderInlineInto(block.children, h);
      parent.appendChild(h);
      return;
    }
    if (block.type === "rule") {
      parent.appendChild(document.createElement("hr"));
      return;
    }
    if (block.type === "quote") {
      var quote = document.createElement("blockquote");
      renderBlocksInto(block.children, quote);
      parent.appendChild(quote);
      return;
    }
    if (block.type === "table") {
      // The <table> lives inside a scroller. A drawer is narrow, a table
      // from a tracker is not, and the alternative to scrolling sideways is
      // a column squeezed to one character per line.
      //
      // Both classes are the CANONICAL ones, not a private pair:
      // `.data-table-wrap` carries the always-visible scrollbar and the
      // "there is more this way" edge fade (style-custom.css) that a table
      // cut mid-column needs most in the narrowest surface in the product,
      // and it is also what switches `.ds-table`'s sticky header off, which
      // inside a drawer would otherwise pin to the page header. `.ds-table
      // --dense` is what chat.js already puts on a markdown-emitted table
      // (chat.js's renderTables), so the same table reads the same way in
      // both places. The local class carries nothing but the margin.
      var wrap = document.createElement("div");
      wrap.setAttribute("class", "iss-md-table-wrap data-table-wrap");
      var table = document.createElement("table");
      table.setAttribute("class", "ds-table ds-table--dense");
      var thead = document.createElement("thead");
      var headRow = document.createElement("tr");
      block.header.forEach(function (cell) {
        var th = document.createElement("th");
        renderInlineInto(cell, th);
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      table.appendChild(thead);
      var tbody = document.createElement("tbody");
      block.rows.forEach(function (row) {
        var tr = document.createElement("tr");
        row.forEach(function (cell) {
          var td = document.createElement("td");
          renderInlineInto(cell, td);
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);
      parent.appendChild(wrap);
      return;
    }
    if (block.type === "list") {
      var list = document.createElement(block.ordered ? "ol" : "ul");
      if (block.ordered && block.start !== 1) list.setAttribute("start", String(block.start));
      block.items.forEach(function (item) {
        var li = document.createElement("li");
        // The glyph itself is already an inline node inside the item's first
        // paragraph (see parseList) — all that is left here is the class
        // that takes the bullet off the row carrying one.
        if (item.task !== null) li.setAttribute("class", "iss-task");
        item.blocks.forEach(function (child) {
          // A tight list drops the <p> around each item's prose, so a plain
          // bullet list does not get paragraph spacing between every row. A
          // nested list under the item is still a block and still rendered.
          if (block.tight && child.type === "paragraph") renderInlineInto(child.children, li);
          else renderBlockInto(child, li);
        });
        list.appendChild(li);
      });
      parent.appendChild(list);
    }
  }

  function renderBlocksInto(blocks, parent) {
    blocks.forEach(function (block) {
      renderBlockInto(block, parent);
    });
  }

  /** `text` -> a DocumentFragment of the rendered comment body. */
  function render(text) {
    var source = String(text == null ? "" : text)
      .replace(/\r\n?/g, "\n")
      .replace(/\t/g, "    ");
    var frag = document.createDocumentFragment();
    renderBlocksInto(parseBlocks(source.split("\n"), 0), frag);
    return frag;
  }

  /** For each line of `text`, whether an inline mark may go round it:
   *  false for a fence and the code inside it, a rule, and a table's rows,
   *  which a `**` would end, print or unmake.
   *
   *  For the reply box's toolbar (js/issue_editor.js), which has to agree
   *  with this file about what a line is rather than keep a second copy of
   *  these rules. It is the real block parse, containers and all, so a `>`
   *  inside a fence is code and `- - -` is a rule. It builds no DOM. */
  function markableLines(text) {
    var lines = String(text == null ? "" : text)
      .replace(/\r\n?/g, "\n")
      .replace(/\t/g, "    ")
      .split("\n");
    var track = { at: lines.map(function (_, i) { return i; }), code: [] };
    parseBlocks(lines, 0, track);
    return lines.map(function (_, i) {
      return !track.code[i];
    });
  }

  global.AgnesIssueMarkdown = { render: render, safeUrl: safeUrl, markableLines: markableLines };
})(typeof window !== "undefined" ? window : globalThis);
