/* approval_preview.js — the readable half of an approval card that gates an
 * artifact write (Ask Agnes in Artifacts, #2983).
 *
 * The card used to show a non-technical reader a dark block of raw JSON:
 * `{"artifact_id": "B2--Mjhb…", "version": 1, "title": …, "body": …}`. The
 * server now puts a `preview` on the `approval_request` frame
 * (app/chat/approval_preview.py) — the kind of write, the artifact's title
 * and reader link resolved AS THE SESSION'S USER (never trusted from the
 * model's arguments), and the comment / version text, bounded — and this
 * module turns it into one plain sentence plus the text as the readers of
 * the document would see it. The raw arguments stay on the card behind a
 * "Technical details" disclosure: the arguments are the truth of what will
 * run; this is a reading aid derived from them plus server-resolved labels.
 *
 * Safety. Every string from the preview reaches the DOM as a TEXT node —
 * `textContent`, never `innerHTML` — with exactly one exception: the comment
 * or version body (never the Markdown source kept beside an HTML version,
 * which is shown as text), which is Markdown and is rendered by the SANITISING
 * renderer the caller hands in (`renderMarkdown`: chat.js's
 * `renderMarkdownSafe`, or `renderMarkdownNode`: the companion's
 * AST-based `AgnesIssueMarkdown.render`). No renderer → the body is shown as
 * plain text. A hostile artifact title or comment title therefore renders
 * inert by construction; `tests/test_chat_approval_card_ui.py` pins it.
 *
 * Every OTHER artifact tool that asks for approval (share, trash, settings,
 * webhooks, design systems, … — TEAG-374) arrives as `kind: "action"`: the
 * server (app/chat/approval_actions.py) has already worded the headline, the
 * sentence parts and one labelled fact per argument, so this module only
 * lays them out — the same text-node rule applies to every part.
 *
 * `describe()` is pure (no DOM) so it runs under node in the tests; `render()`
 * needs a document.
 */
(function (global) {
  "use strict";

  var KIND_HEADLINES = {
    comment: "Post a comment",
    reply: "Reply to a comment",
    version: "Publish a new version",
  };

  var UNREADABLE = "an artifact you cannot open";
  /* The product name comes from the caller's brand seam (`_brandName()` in
     chat.js, the page's `window.AGNES_BRAND_SHORT` on the companion): a
     white-labelled instance never introduces its agent as Agnes. */
  var DEFAULT_BRAND = "Agnes";

  function isInt(value) {
    return typeof value === "number" && isFinite(value) && Math.floor(value) === value;
  }

  function formatBytes(n) {
    if (!isInt(n) || n < 0) { return null; }
    if (n < 1024) { return n + " B"; }
    if (n < 1024 * 1024) { return (n / 1024).toFixed(n < 10 * 1024 ? 1 : 0) + " KB"; }
    return (n / (1024 * 1024)).toFixed(1) + " MB";
  }

  function formatCount(n, singular, plural) {
    return String(n) + " " + (n === 1 ? singular : plural);
  }

  /** The card's header, after "Approval required · ". */
  function headline(preview) {
    if (!preview || typeof preview !== "object") { return ""; }
    if (preview.kind === "action") { return typeof preview.headline === "string" ? preview.headline : ""; }
    return KIND_HEADLINES[preview.kind] || "";
  }

  /** The one plain sentence, as parts: `{text, strong?, em?, quote?, href?}`. The
   *  artifact title is ALWAYS its own part (never concatenated into another
   *  string), which is what lets `render` put it in a text node and the
   *  tests assert that a hostile title never becomes markup. */
  function sentence(preview, brand) {
    var who = typeof brand === "string" && brand.trim() ? brand.trim() : DEFAULT_BRAND;
    var parts = [{ text: who + " wants to " }];
    var kind = preview.kind;
    var target = preview.readable && preview.artifact_title
      ? { text: String(preview.artifact_title), em: true, href: preview.artifact_url || null }
      : { text: UNREADABLE };
    if (kind === "comment") {
      parts.push({ text: preview.quote ? "comment on a passage" : "post a comment", strong: true });
      parts.push({ text: " on " });
      parts.push(target);
      if (isInt(preview.version)) { parts.push({ text: " (version " + preview.version + ")" }); }
    } else if (kind === "reply") {
      parts.push({ text: "reply", strong: true });
      var threadLabel = typeof preview.thread_label === "string" && preview.thread_label ? preview.thread_label : null;
      if (threadLabel) {
        // The label is its OWN part (text node), like the title: it is
        // author-written comment text.
        parts.push({ text: " to the comment \u201c" });
        parts.push({ text: threadLabel, quote: true });
        parts.push({ text: "\u201d on " });
      } else {
        parts.push({ text: " to a comment on " });
      }
      parts.push(target);
    } else if (kind === "version") {
      var label = isInt(preview.new_version) ? "publish version " + preview.new_version : "publish a new version";
      parts.push({ text: label, strong: true });
      parts.push({ text: " of " });
      parts.push(target);
      if (isInt(preview.version)) {
        // A pinned head keeps serving the pinned version: publishing does
        // NOT replace what readers see, and the card must not say it does.
        parts.push({
          text: preview.head_pinned === true
            ? " (readers keep seeing pinned version " + preview.version + ")"
            : " (replacing version " + preview.version + ")",
        });
      }
    }
    parts.push({ text: "." });
    return parts;
  }

  /** A compact "what changes" line for a new version, or null. Bounded by
   *  construction: counts the server already computed, never the content. */
  /** The sizes the write will STORE — the built page's bytes and the
   *  retained source's, as the server computed them with its own builder —
   *  against what the current version stores. */
  function changeSummary(preview) {
    var change = preview && preview.change;
    if (!change || typeof change !== "object") { return null; }
    var page = formatBytes(change.new_html_bytes);
    if (!page) { return null; }
    var text = "The new version's page is " + page;
    var basePage = formatBytes(change.base_html_bytes);
    if (basePage) { text += "; the current one's is " + basePage; }
    text += ".";
    var source = formatBytes(change.new_source_bytes);
    if (source) {
      var baseSource = isInt(change.base_source_bytes) && change.base_source_bytes > 0 ? formatBytes(change.base_source_bytes) : null;
      text += " Its Markdown source is " + source + (baseSource ? "; the current one's is " + baseSource + "." : " (the current version keeps none).");
    }
    return text;
  }

  var MAX_NAMES = 10;

  function names(list) {
    if (!Array.isArray(list)) { return ""; }
    var shown = list.slice(0, MAX_NAMES).map(String);
    return shown.join(", ") + (list.length > MAX_NAMES ? ", …" : "");
  }

  function formatRows(n) {
    return isInt(n) && n > 0 ? n.toLocaleString("en-US") : null;
  }

  /** One changed query, with WHAT changed: the server compares every
   *  published field (SQL, description, row limit, reader parameters), so a
   *  version that only raises a limit is a change and is said as one. */
  function changedQuery(entry) {
    if (typeof entry === "string") { return entry; }
    if (!entry || typeof entry !== "object" || typeof entry.name !== "string") { return null; }
    var what = [];
    if (entry.sql === true) { what.push("SQL changed"); }
    if (entry.description === true) { what.push("description changed"); }
    if (entry.parameters === true) { what.push("reader parameters changed"); }
    var limit = entry.max_rows && typeof entry.max_rows === "object" ? entry.max_rows : null;
    if (limit && (formatRows(limit.from) || formatRows(limit.to))) {
      what.push("row limit " + (formatRows(limit.from) || "instance limit") + " \u2192 " + (formatRows(limit.to) || "instance limit"));
    }
    return entry.name + (what.length ? " (" + what.join(", ") + ")" : "");
  }

  function changedNames(list) {
    if (!Array.isArray(list)) { return ""; }
    var shown = list.slice(0, MAX_NAMES).map(changedQuery).filter(Boolean);
    return shown.join(" and ") + (list.length > MAX_NAMES ? " and \u2026" : "");
  }

  /** What the version does to live data, in one sentence, from the
   *  server's by-name comparison with the head's bundle. When that
   *  comparison could not be made the card says so and asks for a look —
   *  it never guesses "unchanged". Null when there is nothing to say. */
  function actionsNote(preview) {
    var list = preview && preview.actions;
    if (!Array.isArray(list)) { return null; }
    if (!list.length) { return "Removes all report actions."; }
    return "Declares " + formatCount(list.length, "report action", "report actions") + ": " + list.map(function (a) {
      var inputs = a.inputs && typeof a.inputs === "object" ? Object.keys(a.inputs).map(function (k) { return k + "=" + a.inputs[k]; }).join(", ") : "";
      return String(a.label || a.id) + " (agent " + String(a.agent_id) + (inputs ? "; inputs " + inputs : "") + "): " +
        String(a.task) + (a.task_truncated ? " [truncated]" : "");
    }).join("; ");
  }

  function liveDataNote(preview) {
    var ld = preview && preview.live_data;
    if (!ld || typeof ld !== "object") { return null; }
    var submitted = isInt(ld.submitted) ? ld.submitted : 0;
    if (ld.comparable !== true) {
      if (submitted > 0) {
        return "Changes live data: " + formatCount(submitted, "query", "queries") +
          "; the current version's queries could not be compared — review them before allowing.";
      }
      return "May change live data: this version carries no queries and the current version's could not be checked" +
        " — review before allowing.";
    }
    var current = isInt(ld.current) ? ld.current : 0;
    // A bundle carried forward from the base version (queries omitted): the
    // SAME field-level comparison with the head as for a sent bundle — a
    // base older than the head can carry different SQL — with its origin said.
    var carried = isInt(ld.inherited_from) ? "Live data is carried forward from version " + ld.inherited_from + ": " : null;
    var added = Array.isArray(ld.added) ? ld.added : [];
    var removed = Array.isArray(ld.removed) ? ld.removed : [];
    var changed = Array.isArray(ld.changed) ? ld.changed : [];
    if (submitted === 0 && current > 0) {
      return (carried ? carried + "none; " : "Removes live data: ") + "the current version's " +
        formatCount(current, "query", "queries") + " (" + names(removed) + ") are not carried by this one.";
    }
    if (current === 0 && submitted > 0) {
      return (carried ? carried : "Adds live data: ") + formatCount(submitted, "query", "queries") + " (" + names(added) +
        "); the current version has none.";
    }
    if (!added.length && !removed.length && !changed.length) {
      return (carried ? carried : "Live data is unchanged: ") + "the same " + formatCount(submitted, "query", "queries") +
        " as the current version.";
    }
    var parts = [];
    if (added.length) { parts.push("adds " + (added.length === 1 ? "the query " : "the queries ") + names(added)); }
    if (removed.length) { parts.push("removes " + names(removed)); }
    if (changed.length) { parts.push("changes " + changedNames(changed)); }
    return (carried ? carried : "Changes live data: ") + parts.join("; ") + ". The version carries " +
      formatCount(submitted, "query", "queries") + "; the current one has " + current + ".";
  }

  function queriesOmittedNote(preview) {
    var ld = preview && preview.live_data;
    if (!ld || !isInt(ld.queries_omitted) || ld.queries_omitted <= 0) { return null; }
    return formatCount(ld.queries_omitted, "more query is", "more queries are") + " not shown here.";
  }

  /** The submitted queries, bounded by the server (`sql_truncated` says
   *  when), as data for the card's query blocks. */
  function queryList(preview) {
    var ld = preview && preview.live_data;
    var list = ld && Array.isArray(ld.queries) ? ld.queries : [];
    return list.filter(function (q) { return q && typeof q === "object" && typeof q.name === "string"; })
      .map(function (q) {
        var rows = formatRows(q.max_rows);
        return {
          name: q.name,
          sql: typeof q.sql === "string" ? q.sql : "",
          truncated: q.sql_truncated === true,
          limit: rows ? "Up to " + rows + " rows" : null,
          description: typeof q.description === "string" && q.description ? q.description : null,
        };
      });
  }

  function quoteChars(s) { return "\u201c" + s + "\u201d"; }

  /** Where a passage comment's quote sits: the selector's context. */
  function quoteContext(preview) {
    if (!preview || preview.kind !== "comment") { return null; }
    var before = typeof preview.quote_prefix === "string" && preview.quote_prefix ? preview.quote_prefix : null;
    var after = typeof preview.quote_suffix === "string" && preview.quote_suffix ? preview.quote_suffix : null;
    if (!before && !after) { return null; }
    var parts = [];
    if (before) { parts.push("after " + quoteChars(before)); }
    if (after) { parts.push("before " + quoteChars(after)); }
    return "Found " + parts.join(" and ") + ".";
  }

  /** The Markdown source kept beside an HTML version — what the Markdown
   *  export returns verbatim, so it is shown whole (bounded) as its own
   *  text block, never summarised as "a source is kept". */
  function markdownSource(preview) {
    return typeof preview.markdown_source === "string" && preview.markdown_source ? preview.markdown_source : null;
  }

  function markdownSourceLabel(preview) {
    if (!markdownSource(preview)) { return null; }
    return preview.markdown_source_same_as_page === true ? "Markdown export (same text as the page)" : "Markdown export";
  }

  var KIND_NOUNS = { comment: "comment", reply: "reply", version: "version" };

  /** `require_head`: the write refuses itself if the base is no longer the
   *  latest — said, so the approver knows a stale base is caught. */
  function requireHeadNote(preview) {
    if (!preview || preview.kind !== "version" || preview.require_head !== true) { return null; }
    var base = isInt(preview.base_version) ? "version " + preview.base_version : "the version it was built on";
    return "Publishes only if " + base + " is still the latest; otherwise the write is refused.";
  }

  /** The server's own validators, run on the effective payload at preview
   *  time, said the write would be refused: say so plainly, up top, so an
   *  approver never allows a call that then fails validation. */
  function refusal(preview) {
    var list = Array.isArray(preview.refusals) ? preview.refusals.filter(function (r) { return typeof r === "string" && r; }) : [];
    if (!list.length) { return null; }
    return "This " + (KIND_NOUNS[preview.kind] || "write") + " will be refused: " + list.join("; ") + ".";
  }

  function markdownSourceNote(preview) {
    if (!markdownSource(preview) || preview.markdown_source_truncated !== true) { return null; }
    var total = isInt(preview.markdown_source_total_chars) ? preview.markdown_source_total_chars : null;
    return cutNotice("The Markdown export", preview.markdown_source.length, total);
  }

  /** Arguments the TOOL drops before the write (the server previews the
   *  effective payload): said, so nothing is silent and nothing false is
   *  promised. */
  function ignored(preview) {
    var list = Array.isArray(preview.ignored) ? preview.ignored : [];
    return list.filter(function (e) { return e && typeof e === "object" && typeof e.name === "string"; })
      .map(function (e) {
        var reason = typeof e.reason === "string" && e.reason ? " (" + e.reason + ")" : "";
        return "Ignored: " + e.name + reason + ".";
      });
  }

  /** A version's listing metadata — the summary the artifacts list shows
   *  under the title and the keywords search matches — in one line. */
  function listing(preview) {
    var summary = typeof preview.summary === "string" && preview.summary ? preview.summary : null;
    var keywords = Array.isArray(preview.keywords) ? preview.keywords.filter(function (k) { return typeof k === "string" && k; }) : [];
    if (!summary && !keywords.length) { return null; }
    var parts = [];
    if (summary) { parts.push("summary " + quoteChars(summary)); }
    if (keywords.length) { parts.push("keywords " + keywords.join(", ")); }
    return "Listing: " + parts.join(" \u00b7 ");
  }

  function listingNote(preview) {
    var notes = [];
    if (preview.summary_truncated === true) { notes.push("The summary is longer than shown here"); }
    if (isInt(preview.keywords_omitted) && preview.keywords_omitted > 0) {
      notes.push((notes.length ? "and " : "") + formatCount(preview.keywords_omitted, "more keyword is", "more keywords are") + " not shown");
    }
    return notes.length ? notes.join(", ") + "." : null;
  }

  /** Every argument the card has no rendering of its own for, one line
   *  each, so nothing a tool call carries is ever silent. */
  function extras(preview) {
    var list = Array.isArray(preview.extra) ? preview.extra : [];
    return list.filter(function (e) { return e && typeof e === "object" && typeof e.name === "string"; })
      .map(function (e) {
        var value = typeof e.value === "string" ? e.value : "";
        return "Also sets " + e.name + ": " + value + (e.truncated === true ? "\u2026 (cut)" : "");
      });
  }

  function contentSystemNote(preview) {
    return contentRefNote(preview && preview.content_system, "Content system");
  }

  function writingStyleNote(preview) {
    return contentRefNote(preview && preview.writing_style, "Writing style");
  }

  function contentRefNote(cs, label) {
    if (!cs || typeof cs !== "object") { return null; }
    var next = typeof cs.new === "string" && cs.new ? cs.new : null;
    var removed = (typeof cs.base === "string" && cs.base) || (typeof cs.current === "string" && cs.current) || null;
    var unverified = cs.verified === false ? " It could not be verified here." : "";
    if (cs.change === "cleared") {
      return removed ? label + ": none — this version removes " + removed + "." : label + ": none.";
    }
    if (cs.change === "inherited") {
      return next ? label + ": " + next + " (kept from the base version)." + unverified : null;
    }
    return next ? label + ": " + next + "." + unverified : null;
  }

  function designSystemNote(preview) {
    var ds = preview && preview.design_system;
    if (!ds || typeof ds !== "object") { return null; }
    var next = typeof ds.new === "string" && ds.new ? ds.new : null;
    var current = typeof ds.current === "string" && ds.current ? ds.current : null;
    var base = typeof ds.base === "string" && ds.base ? ds.base : null;
    var unverified = ds.verified === false ? " It could not be verified here." : "";
    if (ds.change === "inherited") {
      if (next) { return "Design system: " + next + " (kept from the base version)." + unverified; }
      if (ds.verified === false) {
        return "Design system: kept from the base version, which could not be read here to name it.";
      }
      return current
        ? "Design system: none (the base version has none); the current version uses " + current + "."
        : null;
    }
    if (ds.change === "cleared") {
      var removed = base || current;
      return removed ? "Design system: none — this version removes " + removed + "." : "Design system: none.";
    }
    if (ds.changed !== true && ds.changed !== false) {
      return next ? "Design system: " + next + "." + unverified : null;
    }
    if (ds.changed === false) { return "Design system: " + (next || "none") + " (unchanged)." + unverified; }
    if (next && current) {
      return "Design system: " + next + " (the current version uses " + current + ")." + unverified;
    }
    if (next) { return "Design system: " + next + " (the current version has none)." + unverified; }
    return null;
  }

  /** What a body over the server's bound says about the rest. Honest on
   *  purpose: `command` is cut at 2 000 chars by both providers and the
   *  manager strips `arguments`, so the remainder is inspectable NOWHERE on
   *  the card — the notice says exactly how many characters are not shown
   *  and that they cannot be inspected here, and must not point at a
   *  disclosure that lacks them. (A comment or reply is bounded at the
   *  server's own limit, so one the route accepts is always whole; a
   *  version body is the one excerpt.) */
  function cutNotice(what, shown, total) {
    if (total === null || total <= shown) {
      return what + " is longer than shown here; the rest is not shown and cannot be inspected on this card.";
    }
    var remaining = (total - shown).toLocaleString("en-US");
    return what + " is longer than shown here; the remaining " + remaining +
      " characters are not shown and cannot be inspected on this card.";
  }

  function truncatedNotice(preview) {
    if (!preview || preview.body_truncated !== true) { return null; }
    var shown = typeof preview.body === "string" ? preview.body.length : 0;
    var total = isInt(preview.body_total_chars) ? preview.body_total_chars : null;
    return cutNotice(preview.kind === "version" ? "The new version" : "The comment", shown, total);
  }

  /** A title or quoted passage over the server's cap (the routes' own input
   *  limits, so the run will refuse it) is still said, never shown as if it
   *  were whole. Same honesty as `truncatedNotice`: nothing on the card
   *  holds the rest. */
  function fieldNotice(preview) {
    if (!preview) { return null; }
    var cut = [];
    if (preview.title_truncated === true) { cut.push("the title"); }
    if (preview.quote_truncated === true) { cut.push("the quoted passage"); }
    if (preview.quote_prefix_truncated === true || preview.quote_suffix_truncated === true) {
      cut.push("the text around the quote");
    }
    if (preview.note_truncated === true) { cut.push("the note"); }
    if (!cut.length) { return null; }
    var subject = cut.join(" and ");
    subject = subject.charAt(0).toUpperCase() + subject.slice(1);
    var verb = cut.length > 1 ? " are" : " is";
    return subject + verb + " longer than shown here; the rest cannot be previewed.";
  }

  /** The model built its version on `base_version`; the artifact's head is
   *  `version`. Said when they differ — the service still publishes the
   *  next number, so the reader should know the base was not current. */
  function baseNote(preview) {
    if (!preview || preview.kind !== "version" || preview.base_stale !== true) { return null; }
    if (!isInt(preview.base_version) || !isInt(preview.version)) { return null; }
    return "Built on version " + preview.base_version + "; the current version is " + preview.version + ".";
  }

  function strings(list) {
    return Array.isArray(list) ? list.filter(function (s) { return typeof s === "string" && s; }) : [];
  }

  /** An `action` preview (TEAG-374) as data. The server worded it; this
   *  keeps only well-formed parts — a text string each, a link only on the
   *  server-resolved artifact part — and puts the brand in front. */
  function describeAction(preview, opts) {
    var who = typeof opts.brand === "string" && opts.brand.trim() ? opts.brand.trim() : DEFAULT_BRAND;
    var parts = [{ text: who + " wants to " }];
    (Array.isArray(preview.sentence) ? preview.sentence : []).forEach(function (p) {
      if (!p || typeof p !== "object" || typeof p.text !== "string") { return; }
      parts.push({
        text: p.text,
        strong: p.strong === true,
        em: p.em === true,
        quote: p.quote === true,
        href: typeof p.href === "string" && /^https?:\/\//i.test(p.href) ? p.href : null,
      });
    });
    var facts = (Array.isArray(preview.facts) ? preview.facts : []).filter(function (f) {
      return f && typeof f === "object" && typeof f.label === "string" && typeof f.value === "string";
    }).map(function (f) { return { label: f.label, value: f.value }; });
    var body = typeof preview.body === "string" && preview.body ? preview.body : null;
    return {
      kind: "action",
      headline: headline(preview),
      sentence: parts,
      facts: facts,
      warnings: strings(preview.warnings),
      refusal: strings(preview.refusals).length
        ? "This request will fail even if you allow it: " + strings(preview.refusals).join("; ") +
          ". Deny it and ask " + who + " again."
        : null,
      notes: strings(preview.notes),
      body: body,
      bodyFormat: preview.body_format === "markdown" ? "markdown" : "plain",
      truncatedNotice: body && preview.body_truncated === true
        ? cutNotice(typeof preview.body_label === "string" && preview.body_label ? preview.body_label : "The document",
          body.length, isInt(preview.body_total_chars) ? preview.body_total_chars : null)
        : null,
      queries: queryList({ live_data: { queries: Array.isArray(preview.queries) ? preview.queries : [] } }),
      queriesOmittedNote: queriesOmittedNote({ live_data: { queries_omitted: preview.queries_omitted } }),
      markdownSource: markdownSource(preview),
      markdownSourceLabel: markdownSource(preview) ? "Markdown export" : null,
      markdownSourceNote: markdownSourceNote(preview),
      link: preview.readable && /^https?:\/\//i.test(String(preview.artifact_url || "")) ? String(preview.artifact_url) : null,
      linkLabel: "Open the artifact",
    };
  }

  /** Everything the card says, as data — what the node tests exercise. */
  function describe(preview, opts) {
    opts = opts || {};
    if (preview && typeof preview === "object" && preview.kind === "action") {
      return typeof preview.headline === "string" && preview.headline ? describeAction(preview, opts) : null;
    }
    // Only the three kinds the server emits; an unknown kind falls back to
    // the plain card rather than a made-up sentence.
    if (!preview || typeof preview !== "object" || !KIND_HEADLINES[preview.kind]) { return null; }
    var out = {
      kind: preview.kind,
      headline: headline(preview),
      sentence: sentence(preview, opts.brand),
      sourceNote: preview.kind === "version" && preview.body_format === "html" && preview.markdown_source_provided === true
        ? "HTML page; the Markdown source is kept alongside it."
        : null,
      title: typeof preview.title === "string" && preview.title ? preview.title : null,
      titleLabel: null,
      quote: typeof preview.quote === "string" && preview.quote ? preview.quote : null,
      note: typeof preview.note === "string" && preview.note ? preview.note : null,
      body: typeof preview.body === "string" && preview.body ? preview.body : null,
      bodyFormat: preview.body_format === "html" ? "html" : "markdown",
      truncated: preview.body_truncated === true,
      truncatedNotice: truncatedNotice(preview),
      fieldNotice: fieldNotice(preview),
      change: changeSummary(preview),
      baseNote: baseNote(preview),
      liveDataNote: liveDataNote(preview),
      actionsNote: actionsNote(preview),
      queries: queryList(preview),
      queriesOmittedNote: queriesOmittedNote(preview),
      designSystemNote: designSystemNote(preview),
      contentSystemNote: contentSystemNote(preview),
      writingStyleNote: writingStyleNote(preview),
      quoteContext: quoteContext(preview),
      markdownSource: markdownSource(preview),
      markdownSourceLabel: markdownSourceLabel(preview),
      markdownSourceNote: markdownSourceNote(preview),
      refusal: refusal(preview),
      requireHeadNote: requireHeadNote(preview),
      listing: listing(preview),
      listingNote: listingNote(preview),
      extras: extras(preview),
      ignored: ignored(preview),
      link: preview.readable && /^https?:\/\//i.test(String(preview.artifact_url || "")) ? String(preview.artifact_url) : null,
      linkLabel: preview.kind === "version" ? "Open current version" : "Open the artifact",
    };
    if (out.title) {
      out.titleLabel = preview.kind === "version" ? (preview.title_changed ? "New title" : "Title") : null;
    }
    return out;
  }

  function el(doc, tag, className, text) {
    var node = doc.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  /** The lead sentence: every part a text node (a link, <strong>, <em> or a
   *  quoted span around its text, never markup from the string). */
  function renderLead(doc, prefix, sentenceParts) {
    var lead = el(doc, "p", prefix + "-lead");
    sentenceParts.forEach(function (part) {
      var node;
      if (part.href) {
        node = el(doc, "a", null, part.text);
        node.setAttribute("href", part.href);
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener");
      } else if (part.strong) {
        node = el(doc, "strong", null, part.text);
      } else if (part.quote) {
        node = el(doc, "span", prefix + "-thread", part.text);
      } else if (part.em) {
        node = el(doc, "em", null, part.text);
      } else {
        node = doc.createTextNode(part.text);
      }
      lead.appendChild(node);
    });
    return lead;
  }

  /** The document body: Markdown through the caller's sanitising renderer,
   *  anything else as plain text. */
  function renderBody(doc, prefix, d, opts) {
    var body = el(doc, "div", prefix + "-body");
    if (d.bodyFormat === "markdown" && typeof opts.renderMarkdown === "function") {
      // The ONE innerHTML in this file, and only ever fed the caller's
      // sanitising renderer's output (see the header note).
      body.innerHTML = opts.renderMarkdown(d.body);
    } else if (d.bodyFormat === "markdown" && typeof opts.renderMarkdownNode === "function") {
      body.appendChild(opts.renderMarkdownNode(d.body));
    } else {
      var pre = el(doc, "pre", prefix + "-plain");
      pre.appendChild(el(doc, "code", null, d.body));
      body.appendChild(pre);
    }
    return body;
  }

  /** The live-data queries a write publishes: name, description, row
   *  limit and SQL — author-written, so text nodes only. */
  function renderQueries(doc, prefix, d) {
    var queries = el(doc, "div", prefix + "-queries");
    d.queries.forEach(function (q) {
      var block = el(doc, "div", prefix + "-query");
      block.appendChild(el(doc, "h5", prefix + "-query-name", q.name));
      if (q.description) { block.appendChild(el(doc, "p", prefix + "-meta", q.description)); }
      if (q.limit) { block.appendChild(el(doc, "p", prefix + "-meta", q.limit)); }
      var sql = el(doc, "pre", prefix + "-plain");
      sql.appendChild(el(doc, "code", null, q.sql));
      block.appendChild(sql);
      if (q.truncated) {
        block.appendChild(el(doc, "p", prefix + "-truncated",
          "The query is longer than shown here; the rest cannot be previewed."));
      }
      queries.appendChild(block);
    });
    if (d.queriesOmittedNote) { queries.appendChild(el(doc, "p", prefix + "-truncated", d.queriesOmittedNote)); }
    return queries;
  }

  /** The Markdown kept beside an HTML page: text in <pre><code>, its own
   *  block and its own truncation notice. */
  function renderSource(doc, prefix, d) {
    var source = el(doc, "div", prefix + "-source");
    source.appendChild(el(doc, "h5", prefix + "-query-name", d.markdownSourceLabel));
    var srcPre = el(doc, "pre", prefix + "-plain");
    srcPre.appendChild(el(doc, "code", null, d.markdownSource));
    source.appendChild(srcPre);
    if (d.markdownSourceNote) { source.appendChild(el(doc, "p", prefix + "-truncated", d.markdownSourceNote)); }
    return source;
  }

  function renderLink(doc, prefix, d) {
    var link = el(doc, "a", prefix + "-link", d.linkLabel);
    link.setAttribute("href", d.link);
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener");
    return link;
  }

  /** An `action` card: sentence, warnings, the facts as a label/value list,
   *  notes, an optional document excerpt, the link. */
  function renderAction(doc, prefix, d, opts, root) {
    root.appendChild(renderLead(doc, prefix, d.sentence));
    if (d.refusal) { root.appendChild(el(doc, "p", prefix + "-refused", d.refusal)); }
    d.warnings.forEach(function (w) { root.appendChild(el(doc, "p", prefix + "-warning", w)); });
    if (d.facts.length) {
      var list = el(doc, "dl", prefix + "-facts");
      d.facts.forEach(function (f) {
        list.appendChild(el(doc, "dt", null, f.label));
        list.appendChild(el(doc, "dd", null, f.value));
      });
      root.appendChild(list);
    }
    d.notes.forEach(function (n) { root.appendChild(el(doc, "p", prefix + "-meta", n)); });
    if (d.body) {
      var card = el(doc, "div", prefix + "-card");
      card.appendChild(renderBody(doc, prefix, d, opts));
      if (d.truncatedNotice) { card.appendChild(el(doc, "p", prefix + "-truncated", d.truncatedNotice)); }
      root.appendChild(card);
    }
    if (d.markdownSource) { root.appendChild(renderSource(doc, prefix, d)); }
    if (d.queries.length) { root.appendChild(renderQueries(doc, prefix, d)); }
    if (d.link) { root.appendChild(renderLink(doc, prefix, d)); }
    return root;
  }

  /** Build the readable block. `opts.renderMarkdown(text) -> HTML string`
   *  (a SANITISING renderer) or `opts.renderMarkdownNode(text) -> Node`;
   *  `opts.classPrefix` defaults to the chat's. */
  function render(preview, opts) {
    opts = opts || {};
    var doc = opts.document || global.document;
    var prefix = opts.classPrefix || "cloud-chat-approval-preview";
    var d = describe(preview, opts);
    var root = el(doc, "div", prefix);
    if (!d) { return root; }
    root.setAttribute("data-approval-preview-kind", d.kind);
    if (d.kind === "action") { return renderAction(doc, prefix, d, opts, root); }

    root.appendChild(renderLead(doc, prefix, d.sentence));

    if (d.refusal) { root.appendChild(el(doc, "p", prefix + "-refused", d.refusal)); }
    if (d.note) {
      var note = el(doc, "p", prefix + "-meta");
      note.appendChild(el(doc, "span", prefix + "-meta-label", "Note: "));
      note.appendChild(doc.createTextNode(d.note));
      root.appendChild(note);
    }
    if (d.title && d.titleLabel) {
      var titleLine = el(doc, "p", prefix + "-meta");
      titleLine.appendChild(el(doc, "span", prefix + "-meta-label", d.titleLabel + ": "));
      titleLine.appendChild(doc.createTextNode(d.title));
      root.appendChild(titleLine);
    }
    if (d.baseNote) { root.appendChild(el(doc, "p", prefix + "-meta", d.baseNote)); }
    if (d.requireHeadNote) { root.appendChild(el(doc, "p", prefix + "-meta", d.requireHeadNote)); }
    if (d.sourceNote) { root.appendChild(el(doc, "p", prefix + "-meta", d.sourceNote)); }
    if (d.change) { root.appendChild(el(doc, "p", prefix + "-meta", d.change)); }

    if (d.title && !d.titleLabel || d.quote || d.body) {
      var card = el(doc, "div", prefix + "-card");
      if (d.title && !d.titleLabel) { card.appendChild(el(doc, "h4", prefix + "-title", d.title)); }
      if (d.quote) { card.appendChild(el(doc, "blockquote", prefix + "-quote", d.quote)); }
      if (d.body) { card.appendChild(renderBody(doc, prefix, d, opts)); }
      if (d.truncatedNotice) {
        card.appendChild(el(doc, "p", prefix + "-truncated", d.truncatedNotice));
      }
      if (d.quoteContext) { card.appendChild(el(doc, "p", prefix + "-meta", d.quoteContext)); }
      root.appendChild(card);
    }
    // The Markdown source beside an HTML version: text in <pre><code>, its
    // own block and its own truncation notice. It is author content.
    if (d.markdownSource) { root.appendChild(renderSource(doc, prefix, d)); }
    if (d.listing) { root.appendChild(el(doc, "p", prefix + "-meta", d.listing)); }
    if (d.listingNote) { root.appendChild(el(doc, "p", prefix + "-truncated", d.listingNote)); }
    if (d.fieldNotice) { root.appendChild(el(doc, "p", prefix + "-truncated", d.fieldNotice)); }

    // Live data and the design system: published with the version and
    // hidden by the truncated raw `command` after a long body, so they get
    // their own lines and blocks. Query names and SQL are author-written:
    // text nodes only (a name in an <h5>, the SQL in <pre><code>).
    if (d.designSystemNote) { root.appendChild(el(doc, "p", prefix + "-meta", d.designSystemNote)); }
    if (d.contentSystemNote) { root.appendChild(el(doc, "p", prefix + "-meta", d.contentSystemNote)); }
    if (d.writingStyleNote) { root.appendChild(el(doc, "p", prefix + "-meta", d.writingStyleNote)); }
    if (d.liveDataNote) { root.appendChild(el(doc, "p", prefix + "-meta", d.liveDataNote)); }
    if (d.actionsNote) { root.appendChild(el(doc, "p", prefix + "-meta", d.actionsNote)); }
    if (d.queries.length) { root.appendChild(renderQueries(doc, prefix, d)); }
    // Arguments the card has no rendering of its own for — one plain line
    // each (text nodes), so a newer server's argument is never silent.
    d.extras.forEach(function (line) { root.appendChild(el(doc, "p", prefix + "-meta", line)); });
    d.ignored.forEach(function (line) { root.appendChild(el(doc, "p", prefix + "-truncated", line)); });

    if (d.link) { root.appendChild(renderLink(doc, prefix, d)); }
    return root;
  }

  var BUTTONS = {
    plan: ["Approve plan", "Keep planning"],
    Bash: ["Run", "Don't run"],
    comment: ["Post comment", "Don't post"],
    reply: ["Post reply", "Don't post"],
    version: ["Publish version", "Don't publish"],
    artifact_create: ["Publish", "Don't publish"],
    artifact_share: ["Share", "Don't share"],
    artifact_unshare: ["Stop sharing", "Keep sharing"],
    artifact_password: ["Set password", "Don't set"],
    artifact_rotate_link: ["Replace link", "Keep link"],
    artifact_trash: ["Move to trash", "Keep it", true],
    artifact_restore: ["Restore", "Leave in trash"],
    artifact_purge: ["Delete forever", "Keep it", true],
    artifact_version_delete: ["Delete version", "Keep it", true],
    artifact_comment_delete: ["Delete comment", "Keep it", true],
    artifact_decision_delete: ["Delete decision", "Keep it", true],
    artifact_watch_channel_remove: ["Delete channel", "Keep it", true],
    artifact_settings: ["Apply changes", "Don't change"],
    artifact_data_settings: ["Apply changes", "Don't change"],
    artifact_webhook_add: ["Connect", "Don't connect"],
    artifact_webhook_remove: ["Disconnect", "Keep connected"],
  };

  function plainTool(tool) {
    var m = /^mcp__.+?__(.+)$/.exec(tool || "");
    return m ? m[1] : tool || "";
  }

  function buttons(key, kind) {
    var has = function (k) { return typeof k === "string" && Object.prototype.hasOwnProperty.call(BUTTONS, k); };
    var entry = has(key) ? BUTTONS[key] : has(kind) ? BUTTONS[kind] : null;
    return entry ? { allow: entry[0], deny: entry[1], danger: entry[2] === true } : { allow: "Allow", deny: "Deny", danger: false };
  }

  function question(parts) {
    var text = (parts || []).slice(1).map(function (p) { return p.text; }).join("").trim().replace(/\.$/, "");
    return text ? text.charAt(0).toUpperCase() + text.slice(1) + "?" : "Allow this?";
  }

  var api = {
    buttons: buttons, question: question, plainTool: plainTool,
    describe: describe, headline: headline, sentence: sentence, changeSummary: changeSummary,
    truncatedNotice: truncatedNotice, fieldNotice: fieldNotice, liveDataNote: liveDataNote,
    designSystemNote: designSystemNote, contentSystemNote: contentSystemNote, writingStyleNote: writingStyleNote, listing: listing, extras: extras, refusal: refusal, render: render,
  };
  global.ArtifactApprovalPreview = api;
  if (typeof module === "object" && module && module.exports) { module.exports = api; }
})(typeof window !== "undefined" ? window : globalThis);
