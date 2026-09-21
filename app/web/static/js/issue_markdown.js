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
 * The dialect, deliberately small — links, fenced code, inline code, bold,
 * italic, and lists (nested, ordered or not). Everything else, including a
 * construct we recognise but refuse, renders as its own source text, which
 * is both honest and never a surprise.
 *
 * Decisions worth knowing before you extend it:
 *
 *  • IMAGES ARE NOT RENDERED. An inline image from the tracker arrives as
 *    the literal text "[image]" today because attachments are not fetched;
 *    displaying images is a separate feature that does not exist yet. So
 *    `![alt](url)` is emitted verbatim — NOT quietly downgraded to a link,
 *    which would invent a destination the reader never asked to visit.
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
 *  • THERE ARE NO BACKSLASH ESCAPES. Backticks are the escape hatch, which
 *    is what the hint under the reply box tells people: a line mixing
 *    `*.csv` and `**` loses asterisks to emphasis parsing in CommonMark
 *    itself, so wrapping it in code is the only fix any renderer can offer.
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
  // em. Anything unclaimed accumulates as literal text.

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
   *  What this leaves is O(1000·n), not O(n): a body of "**a " repeated to
   *  the 8 000-character cap both write paths enforce measures ~40 ms,
   *  against ~0.5 ms for the same length of ordinary prose. Accepted rather
   *  than fixed. The proper fix is CommonMark's own — one delimiter-run pass
   *  per parseInline, recording each run's start, length and can-close flag,
   *  with matchEmphasis walking that array — and it is a rewrite of the
   *  function three separate defects have already been found in during this
   *  change, for an input nobody writes by accident. Worth doing the day
   *  emphasis needs another rule anyway. */
  var MAX_INLINE_SCAN = 1000;

  /** Content of a code span, CommonMark's stripping rules cut to size. */
  function stripCodeSpan(value) {
    var v = value.replace(/\n/g, " ");
    if (v.length > 2 && v.charAt(0) === " " && v.charAt(v.length - 1) === " " && /[^ ]/.test(v)) {
      v = v.slice(1, -1);
    }
    return v;
  }

  /** How many of `ch` run consecutively from `i`, at most `cap`.
   *
   *  `cap` is `Infinity` everywhere the TRUE length is what matters, and a
   *  small number only where the excess genuinely cannot change the answer
   *  (emphasis reads at most three). Measuring a run costs one pass over the
   *  run itself and each character belongs to exactly one run, so an honest
   *  measurement is linear — the bound buys nothing here and, capped where
   *  it did not belong, it silently split one run into two equal halves that
   *  then matched each other (see matchCodeSpan). */
  function runLength(text, i, ch, cap) {
    var end = i;
    while (end - i < cap && text.charAt(end) === ch) end++;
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
    var openLength = runLength(text, start, "`", Infinity);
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
      var closeLength = runLength(text, i, "`", Infinity);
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

  /** `*em*` / `**strong**` / `***both***` / the `_` spellings, at `i`, or
   *  null. `marks` on the result is how many delimiters matched: 1 em,
   *  2 strong, 3 em wrapping strong.
   *
   *  Delimiters are matched as RUNS, not as single characters. That is the
   *  difference between this and the naive version: in "*.csv and **" the
   *  naive one closes the emphasis on the SECOND asterisk of the trailing
   *  run, because the character before it is an asterisk rather than a
   *  space. Reading the run as a unit sees it is preceded by a space, so it
   *  cannot close, and the whole line stays literal — the same answer
   *  CommonMark gives. */
  function matchEmphasis(text, i) {
    var ch = text.charAt(i);
    // An underscore inside a word never opens emphasis, or every
    // snake_case_identifier in a bug report turns into italics.
    if (ch === "_" && /[0-9A-Za-z]/.test(text.charAt(i - 1) || "")) return null;
    // The OPENING run decides how many delimiters are in play. Taking only
    // the first two made "***bold***" open one asterisk late and leave one
    // behind: `<strong>*bold</strong>*` on screen.
    // Read at most three: nothing above three changes the answer, and a
    // body of 32 000 asterisks would otherwise scan to the end once per
    // character (measured at 8 s before this bound).
    var marks = runLength(text, i, ch, 3);
    var from = i + marks;
    var opener = text.charAt(from);
    if (!opener || /\s/.test(opener)) return null;
    // A run longer than three opens nothing. Saying so here rather than
    // discovering it in the search loop is what keeps a body of nothing but
    // asterisks linear — each position answers in constant time instead of
    // scanning its whole window.
    if (opener === ch) return null;
    var limit = Math.min(text.length, from + MAX_INLINE_SCAN);
    var search = from;
    while (search < limit) {
      var at = text.indexOf(ch, search);
      if (at < 0 || at >= limit) return null;
      var runEnd = at + runLength(text, at, ch, Infinity);
      var closes =
        runEnd - at >= marks &&
        at > from &&
        !/\s/.test(text.charAt(at - 1)) &&
        !(ch === "_" && /[0-9A-Za-z]/.test(text.charAt(at + marks) || ""));
      if (!closes) {
        search = runEnd;
        continue;
      }
      return { marks: marks, text: text.slice(from, at), length: at + marks - i };
    }
    return null;
  }

  /** `text` -> a list of inline AST nodes. `inLink` suppresses nested
   *  links, which would otherwise build an <a> inside an <a>. */
  function parseInline(text, inLink) {
    var out = [];
    var buf = "";
    var i = 0;

    function flush() {
      if (buf) {
        out.push({ type: "text", value: buf });
        buf = "";
      }
    }

    while (i < text.length) {
      var ch = text.charAt(i);

      if (ch === "`") {
        var span = matchCodeSpan(text, i);
        if (span) {
          flush();
          out.push({ type: "code", value: stripCodeSpan(span.value) });
          i += span.length;
          continue;
        }
        // The run never closes, so all of it is literal. Skipping it WHOLE
        // rather than one character at a time is what keeps a body of
        // nothing but backticks from re-scanning the rest of the text once
        // per backtick.
        var run = runLength(text, i, "`", Infinity);
        buf += text.slice(i, i + run);
        i += run;
        continue;
      } else if (ch === "!" && text.charAt(i + 1) === "[") {
        // An image. Nothing to show and nothing to link to: keep the source.
        var img = matchLink(text, i + 1);
        if (img) {
          buf += text.slice(i, i + 1 + img.length);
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
          var href = safeUrl(link.href);
          if (href) {
            flush();
            out.push({ type: "link", href: href, children: parseInline(link.label, true) });
          } else {
            // Refused: the source text stands where the anchor would have.
            buf += text.slice(i, i + link.length);
          }
          i += link.length;
          continue;
        }
      } else if (ch === "*" || ch === "_") {
        var emph = matchEmphasis(text, i);
        if (emph) {
          flush();
          var inner = parseInline(emph.text, inLink);
          if (emph.marks === 1) out.push({ type: "em", children: inner });
          else if (emph.marks === 2) out.push({ type: "strong", children: inner });
          else out.push({ type: "em", children: [{ type: "strong", children: inner }] });
          i += emph.length;
          continue;
        }
      }

      buf += ch;
      i++;
    }
    flush();
    return out;
  }

  // ── Blocks ────────────────────────────────────────────────────────────

  /** Deepest list nesting the renderer will build.
   *
   *  `parseList` and `parseBlocks` recurse into each other once per level,
   *  so without a cap a comment whose indentation nests a few thousand deep
   *  overflows the JavaScript stack and `render` THROWS — taking the whole
   *  comment thread with it, on input an external tracker chose. Past the
   *  cap the deeper lines render as the text they are. Eight is far beyond
   *  any list a person writes in a support reply. */
  var MAX_LIST_DEPTH = 8;

  var FENCE = /^ {0,3}(`{3,}|~{3,})(.*)$/;
  var ITEM = /^( *)([-*+]|\d{1,9}[.)])( +)(.*)$/;

  function leadingSpaces(line) {
    return /^ */.exec(line)[0].length;
  }

  function isFenceOpen(line) {
    var m = FENCE.exec(line);
    // An info string may not contain a backtick when the fence is backticks,
    // or "`a` and `b`" reads as the opening of a code block.
    return m && !(m[1].charAt(0) === "`" && m[2].indexOf("`") >= 0) ? m : null;
  }

  function parseList(lines, start, depth) {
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

      if (next > i) loose = true;
      i = next;
      var contentIndent = m[1].length + m[2].length + m[3].length;
      var buf = [m[4]];
      i++;
      while (i < lines.length) {
        if (!lines[i].trim()) {
          var after = i;
          while (after < lines.length && !lines[after].trim()) after++;
          if (after >= lines.length || leadingSpaces(lines[after]) < contentIndent) break;
          for (var b = i; b < after; b++) buf.push("");
          loose = true;
          i = after;
          continue;
        }
        if (leadingSpaces(lines[i]) < contentIndent) break;
        buf.push(lines[i].slice(contentIndent));
        i++;
      }
      items.push(parseBlocks(buf, depth + 1));
    }

    return {
      node: { type: "list", ordered: ordered, start: startNumber, tight: !loose, items: items },
      next: i,
    };
  }

  function parseBlocks(lines, depth) {
    var nestable = depth < MAX_LIST_DEPTH;
    var blocks = [];
    var i = 0;

    while (i < lines.length) {
      if (!lines[i].trim()) {
        i++;
        continue;
      }

      var fence = isFenceOpen(lines[i]);
      if (fence) {
        var body = [];
        i++;
        while (i < lines.length) {
          // A closing fence is an opening one with nothing after it.
          var close = FENCE.exec(lines[i]);
          if (
            close &&
            !close[2].trim() &&
            close[1].charAt(0) === fence[1].charAt(0) &&
            close[1].length >= fence[1].length
          ) {
            i++;
            break;
          }
          body.push(lines[i]);
          i++;
        }
        // An unclosed fence runs to the end of the comment, as CommonMark
        // says — the alternative is the rest of the thread rendering as
        // prose that was meant to be code.
        blocks.push({ type: "code", value: body.join("\n") });
        continue;
      }

      if (nestable && ITEM.test(lines[i])) {
        var list = parseList(lines, i, depth);
        blocks.push(list.node);
        i = list.next;
        continue;
      }

      var para = [];
      while (i < lines.length && lines[i].trim() && !isFenceOpen(lines[i]) && !(nestable && ITEM.test(lines[i]))) {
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
      if (node.type === "strong" || node.type === "em") {
        var wrap = document.createElement(node.type);
        renderInlineInto(node.children, wrap);
        parent.appendChild(wrap);
      }
    });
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
    if (block.type === "list") {
      var list = document.createElement(block.ordered ? "ol" : "ul");
      if (block.ordered && block.start !== 1) list.setAttribute("start", String(block.start));
      block.items.forEach(function (item) {
        var li = document.createElement("li");
        item.forEach(function (child) {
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

  global.AgnesIssueMarkdown = { render: render, safeUrl: safeUrl };
})(typeof window !== "undefined" ? window : globalThis);
