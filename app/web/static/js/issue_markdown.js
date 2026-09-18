/* issue_markdown.js — the small markdown dialect the issue thread on
 * /me/issues and /admin/issues renders (js/issue_pages.js is the only
 * caller).
 *
 * Why this exists rather than `marked` + a sanitizer, the way chat.js does
 * it: chat.js parses to an HTML STRING and assigns it to `innerHTML`, which
 * is only safe because a sanitizer walks the fragment afterwards. The issue
 * pages hold the opposite posture — every byte on screen is built with
 * createElement/textContent — and these bodies are the worst input in the
 * product: a comment synced from an external support tracker is written by
 * whoever can reach that tracker. So parse to an AST of plain objects and
 * build the nodes directly. There is no HTML string anywhere in this file,
 * so there is nothing for a sanitizer to miss.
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
   *  built at all. */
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
    if (probe.indexOf("//") === 0) return null;
    return url;
  }

  // ── Inline ────────────────────────────────────────────────────────────
  //
  // One left-to-right pass. Code spans win over everything, which is what
  // makes a glob in backticks survive; then images (refused), links, strong,
  // em. Anything unclaimed accumulates as literal text.

  /** Content of a code span, CommonMark's stripping rules cut to size. */
  function stripCodeSpan(value) {
    var v = value.replace(/\n/g, " ");
    if (v.length > 2 && v.charAt(0) === " " && v.charAt(v.length - 1) === " " && /[^ ]/.test(v)) {
      v = v.slice(1, -1);
    }
    return v;
  }

  /** `[label](destination)` starting at `start`, or null. */
  function matchLink(text, start) {
    var depth = 0;
    var i = start;
    var labelEnd = -1;
    for (; i < text.length; i++) {
      var c = text.charAt(i);
      if (c === "[") depth++;
      else if (c === "]") {
        depth--;
        if (depth === 0) {
          labelEnd = i;
          break;
        }
      }
    }
    if (labelEnd < 0 || text.charAt(labelEnd + 1) !== "(") return null;
    var parens = 0;
    var destEnd = -1;
    for (i = labelEnd + 1; i < text.length; i++) {
      var p = text.charAt(i);
      if (p === "(") parens++;
      else if (p === ")") {
        parens--;
        if (parens === 0) {
          destEnd = i;
          break;
        }
      }
    }
    if (destEnd < 0) return null;
    var inner = text.slice(labelEnd + 2, destEnd);
    var parts = /^\s*(\S*)(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?\s*$/.exec(inner);
    if (!parts) return null;
    var dest = parts[1];
    if (dest.charAt(0) === "<" && dest.charAt(dest.length - 1) === ">") dest = dest.slice(1, -1);
    return { label: text.slice(start + 1, labelEnd), href: dest, length: destEnd + 1 - start };
  }

  /** `*em*` / `**strong**` / `_em_` / `__strong__` at `i`, or null.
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
    var strong = text.charAt(i + 1) === ch;
    var delim = strong ? ch + ch : ch;
    // An underscore inside a word never opens emphasis, or every
    // snake_case_identifier in a bug report turns into italics.
    if (ch === "_" && /[0-9A-Za-z]/.test(text.charAt(i - 1) || "")) return null;
    var from = i + delim.length;
    var opener = text.charAt(from);
    if (!opener || /\s/.test(opener)) return null;
    var search = from;
    while (search < text.length) {
      var at = text.indexOf(ch, search);
      if (at < 0) return null;
      var runEnd = at;
      while (text.charAt(runEnd) === ch) runEnd++;
      var closes =
        runEnd - at >= delim.length &&
        at > from &&
        !/\s/.test(text.charAt(at - 1)) &&
        !(ch === "_" && /[0-9A-Za-z]/.test(text.charAt(at + delim.length) || ""));
      if (!closes) {
        search = runEnd;
        continue;
      }
      return { strong: strong, text: text.slice(from, at), length: at + delim.length - i };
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
      var m;

      if (ch === "`") {
        m = /^(`+)([\s\S]*?)\1(?!`)/.exec(text.slice(i));
        if (m) {
          flush();
          out.push({ type: "code", value: stripCodeSpan(m[2]) });
          i += m[0].length;
          continue;
        }
      } else if (ch === "!" && text.charAt(i + 1) === "[") {
        // An image. Nothing to show and nothing to link to: keep the source.
        var img = matchLink(text, i + 1);
        if (img) {
          buf += text.slice(i, i + 1 + img.length);
          i += 1 + img.length;
          continue;
        }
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
          out.push({ type: emph.strong ? "strong" : "em", children: parseInline(emph.text, inLink) });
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

  var FENCE = /^ {0,3}(`{3,}|~{3,})(.*)$/;
  var FENCE_CLOSE = /^ {0,3}(`{3,}|~{3,}) *$/;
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

  function parseList(lines, start) {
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
      items.push(parseBlocks(buf));
    }

    return {
      node: { type: "list", ordered: ordered, start: startNumber, tight: !loose, items: items },
      next: i,
    };
  }

  function parseBlocks(lines) {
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
          var close = FENCE_CLOSE.exec(lines[i]);
          if (close && close[1].charAt(0) === fence[1].charAt(0) && close[1].length >= fence[1].length) {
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

      if (ITEM.test(lines[i])) {
        var list = parseList(lines, i);
        blocks.push(list.node);
        i = list.next;
        continue;
      }

      var para = [];
      while (i < lines.length && lines[i].trim() && !isFenceOpen(lines[i]) && !ITEM.test(lines[i])) {
        // Leading indentation is dropped: the container is `pre-wrap`, so
        // keeping it would show as a ragged left edge.
        para.push(lines[i].replace(/^ +/, ""));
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
        var wrap = document.createElement(node.type === "strong" ? "strong" : "em");
        renderInlineInto(node.children, wrap);
        parent.appendChild(wrap);
      }
    });
  }

  function renderBlocksInto(blocks, parent) {
    blocks.forEach(function (block) {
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
          // A tight list drops the <p> around each item's prose, so a plain
          // bullet list does not get paragraph spacing between every row. A
          // nested list under the item is still a block and still rendered.
          item.forEach(function (child) {
            if (block.tight && child.type === "paragraph") renderInlineInto(child.children, li);
            else renderBlocksInto([child], li);
          });
          list.appendChild(li);
        });
        parent.appendChild(list);
      }
    });
  }

  /** `text` -> a DocumentFragment of the rendered comment body. */
  function render(text) {
    var source = String(text == null ? "" : text)
      .replace(/\r\n?/g, "\n")
      .replace(/\t/g, "    ");
    var frag = document.createDocumentFragment();
    renderBlocksInto(parseBlocks(source.split("\n")), frag);
    return frag;
  }

  global.AgnesIssueMarkdown = { render: render };
})(typeof window !== "undefined" ? window : globalThis);
