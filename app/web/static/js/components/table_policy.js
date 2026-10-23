/* What a person actually sees in each registered table — the one renderer
   for `tables[]` on `/api/me/effective-access` and
   `/api/admin/users/{id}/effective-access`.

   The endpoint has computed this block since the access-policy work landed:
   per table, whether a row filter applies, how many rows the person can see
   through it, and why the answer is what it is. It paid a live `COUNT(*)`
   through every policied relation to do it — on every call — and then no
   surface drew the result. All three consumers (the Access person lens,
   /admin/users/<id>, /me/profile) read `items` and dropped `tables` on the
   floor, so the question the field exists to answer in one page load —
   "she says Agnes shows her nothing" — was answered nowhere, at full price.

   One module rather than three copies: the three pages already carry three
   private `esc()`s and three copies of the kind-accent map, and the words
   below are the kind that drift apart once duplicated (see
   `tests/test_access_vocabulary.py` for what that costs on this very page).

   Loaded as a classic script, so it is available to the /admin/access module
   and to the two inline page scripts alike. */
(function () {
  "use strict";

  /* Escapes both quote forms — the same helper shape /admin/users and
     /admin/access each ship privately, for the same reason: these strings
     are interpolated into quoted attributes (`title="…"`) as well as text. */
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  var MARK_TONE = { ok: "ready", info: "draft", warn: "needs-you", no: "failed" };
  var MARK_SHAPE = { "needs-you": "triangle-alert", failed: "octagon-alert" };
  var MARK_COLOUR = { "needs-you": "warning", failed: "destructive", ready: "success" };

  function statusMark(tone, label, klass) {
    var shape = MARK_SHAPE[tone];
    return '<span class="status-mark ' + klass + '" data-tone="' + tone + '" data-colour="' + (MARK_COLOUR[tone] || "neutral") + '">' +
      (shape ? '<svg class="ds-icon status-mark__shape" aria-hidden="true"><use href="#' + shape + '"/></svg>' : "") +
      '<span class="status-mark__label">' + esc(label) + "</span></span>";
  }

  /* How many rows are drawn before the list stops. The overflow line says
     how many it hid and what they were, rather than stopping silently. A
     silent cut on THIS list would be the same bug the list is here to fix:
     an answer the product computed and did not show. */
  var CAP = 12;

  /* Slots held back for tables that DO show something, so the blind half
     cannot take the whole list.

     Blind-first alone is right while a handful of tables show nothing and
     inverts once almost all of them do: on a 464-table instance where 450
     are ungranted, all twelve rows were "Not shared" in alphabetical order
     and every table the person could actually read fell into the overflow
     — a band titled "what Agnes shows in each table" listing only tables it
     shows nothing in. The reserve costs the blind half nothing while it
     fits inside `CAP - RESERVE`, and the summary already carries the
     aggregate ("450 of 464 tables show them nothing") that the row list
     cannot. */
  var RESERVE = 4;

  /* Three ranks, and the sort is the whole point: a reader opens this to
     find the tables that show nothing, so those are the rows that cannot be
     the ones a cap removes.

       0 — shows nothing (not shared, empty slice, a refused filter, or a
           counted `rows_visible === 0` under any OTHER reason — the count
           is the ground truth here, not the label the server put on it)
       1 — filtered, and something comes through
       2 — no filter at all

     `rows_visible === 0` under `reason: "ok"` happens for real: an
     admin-bypass read (§12) or an unpolicied table that is simply empty
     reports `applies: true, reason: "ok", rows_visible: 0` — no filter
     misbehaved, the table just has nothing in it. The reader still sees
     nothing there, so it sorts and counts the same as a refusal, and
     `verdict()` already says so honestly (`"0 rows"`, not `"Blocked"`). */
  function rank(entry) {
    var p = (entry && entry.policy) || {};
    if (entry && entry.readable === false) return 0;
    if (p.reason === "empty_slice") return 0;
    if (p.reason === "mapping_empty") return 0;
    if (p.reason === "identity_unresolvable") return 0;
    if (p.reason === "policy_error") return 0;
    if (p.reason === "not_granted") return 0;
    if (p.applies && p.rows_visible === 0) return 0;
    if (!p.applies) return 2;
    return 1;
  }

  /* The verdict for one table, in the words a reader needs.

     `blocked` and `no rows` are deliberately different sentences. A refused
     filter (an empty mapping table, an identity that will not resolve, a
     policy that errors) fails CLOSED — the person is refused, which is not
     the same fact as a filter that ran and matched nothing, and an admin
     fixes the two in different places. */
  function verdict(entry, audience) {
    var p = (entry && entry.policy) || {};
    var them = audience === "self" ? "you" : "them";
    var their = audience === "self" ? "your" : "their";
    var they = audience === "self" ? "you are" : "they are";
    if (entry && entry.readable === false) {
      /* `inline: false` — the chip says it, and on a real instance most rows
         are this one. Eight copies of the same sentence down a column is not
         an explanation, it is wallpaper; the card says it once at the foot
         instead (see `render`). */
      return { tone: "no", label: "Not shared", inline: false, detail: "" };
    }
    /* The three refusals, and the skipped count, carry the SERVER's own note —
       which mapping table is empty, why an identity would not resolve, why a
       remote table went uncounted. That is per-row and unguessable, so it
       reads on the row. It used to live in a `title=`, i.e. a native tooltip:
       a second's delay, nothing on a keyboard, nothing on a phone — the same
       "computed it, then hid it" this whole change exists to stop. */
    if (p.reason === "mapping_empty") {
      return {
        tone: "warn",
        label: "Blocked — the filter's mapping table is empty",
        inline: true,
        detail: p.note || "The table the row filter joins against has no rows yet, so the read is refused.",
      };
    }
    if (p.reason === "identity_unresolvable") {
      return {
        tone: "warn",
        label: "Blocked — identity does not resolve",
        inline: true,
        detail: p.note || "The row filter has no single identity to bind against, so the read is refused.",
      };
    }
    if (p.reason === "policy_error") {
      return {
        tone: "warn",
        label: "Blocked — the row filter failed",
        inline: true,
        detail: p.note || "The row filter on this table did not run, so the read is refused.",
      };
    }
    if (p.reason === "empty_slice") {
      /* Inline, because "No rows" and "Not shared" are two different
         findings with two different fixes, and the chips alone read as
         near-synonyms. */
      return {
        tone: "no",
        label: "No rows",
        inline: true,
        detail: "Shared with " + them + " — the row filter on it matches none of " + their + " rows.",
      };
    }
    if (!p.applies) {
      return { tone: "ok", label: "Every row", inline: false, detail: "" };
    }
    if (p.rows_visible == null) {
      return {
        tone: "info",
        label: "Filtered — rows not counted",
        inline: true,
        detail: p.note || "A row filter applies; the count was skipped.",
      };
    }
    var n = Number(p.rows_visible);
    return {
      tone: n === 0 ? "no" : "ok",
      label: n.toLocaleString() + (n === 1 ? " row" : " rows"),
      inline: false,
      detail: "",
    };
  }

  /* The lede. It names the finding first — how many tables show nothing —
     because that is the number somebody opened this for. */
  /* A policied table whose count was skipped (a remote table: the server
     will not run a live scan for a page load) is neither blind nor proven
     to show rows — `applies: true, rows_visible: null, reason: "ok"`.
     Saying "every one shows rows" over that is claiming a count nobody
     took; it is reported as uncounted instead. An unpolicied table
     (`applies: false`) has nothing to count and does show rows. */
  function uncounted(entry) {
    var p = (entry && entry.policy) || {};
    return rank(entry) !== 0 && !!p.applies && p.rows_visible == null;
  }

  function summary(entries, audience) {
    var blind = entries.filter(function (e) { return rank(e) === 0; }).length;
    var unknown = entries.filter(uncounted).length;
    var them = audience === "self" ? "you" : "them";
    var n = entries.length;
    var tables = n === 1 ? "table" : "tables";
    var tail = unknown
      ? " " + unknown + (unknown === 1 ? " table" : " tables") + " could not be counted."
      : "";
    if (!blind) {
      if (!unknown) return "Every one of " + n + " " + tables + " shows " + them + " rows.";
      return "None of " + n + " " + tables + " is known to show " + them + " nothing." + tail;
    }
    return blind + " of " + n + " " + tables + " show " + them + " nothing." + tail;
  }

  /* `payload` is the whole effective-access body. Returns "" when it carries
     no `tables` at all — an older server, or a failed fetch degraded to
     `{items: []}` — so a caller can concatenate the result unconditionally. */
  function render(payload, opts) {
    var o = opts || {};
    var audience = o.audience === "self" ? "self" : "other";
    var entries = (payload && payload.tables) || [];
    if (!entries.length) return "";
    var sorted = entries.slice().sort(function (a, b) {
      return rank(a) - rank(b) || String(a.table_id).localeCompare(String(b.table_id));
    });
    /* Fill blind-first, but never past `CAP - RESERVE` while there are
       readable tables waiting for those slots; whichever half runs out
       first hands its remainder to the other, so a list that is entirely
       blind (or entirely readable) still draws a full `CAP`. */
    var blind = sorted.filter(function (e) { return rank(e) === 0; });
    var seeing = sorted.filter(function (e) { return rank(e) !== 0; });
    var reserved = Math.min(seeing.length, RESERVE);
    var blindShown = blind.slice(0, CAP - reserved);
    var seeingShown = seeing.slice(0, CAP - blindShown.length);
    var shown = blindShown.concat(seeingShown);
    var drawn = new Set(shown);
    var hidden = sorted.filter(function (e) { return !drawn.has(e); });
    var rows = shown.map(function (e) {
      var v = verdict(e, audience);
      var why = (v.inline && v.detail)
        ? '<span class="tpol__why">' + esc(v.detail) + "</span>"
        : "";
      return '<li class="tpol__row"><span class="tpol__what">' +
        '<code class="tpol__id">' + esc(e.table_id) + "</code>" + why + "</span>" +
        statusMark(e && e.readable === false ? "unavailable" : MARK_TONE[v.tone] || "draft", v.label, "tpol__state tpol__state--" + v.tone) + "</li>";
    }).join("");
    /* The one reason that repeats — said once, under the rows it explains,
       rather than once per row. It used to guess ONE sentence for every
       `readable === false` row ("no group ... carries a data package with
       that table") -- which stopped being true the moment `not_granted`
       could mean a collection-derived table reached through sharing, not a
       data package. The SERVER already knows which is which (`p.note`), so
       the gloss groups shown blind rows by their distinct note and says
       each one once, rather than re-guessing a single universal reason. */
    var glossNotes = [];
    shown.forEach(function (e) {
      if (!e || e.readable !== false) return;
      var noteText = (e.policy && e.policy.note) || "no data package granted to their groups carries this table";
      if (glossNotes.indexOf(noteText) === -1) glossNotes.push(noteText);
    });
    var gloss = glossNotes
      .map(function (t) { return '<div class="tpol__gloss"><b>Not shared</b> — ' + esc(t) + ".</div>"; })
      .join("");

    var more = "";
    if (hidden.length) {
      /* Counted from the rows actually withheld, not assumed from the sort:
         if every table on the instance shows nothing, the hidden ones do
         too, and the line has to be able to say so. */
      var hiddenBlind = hidden.filter(function (e) { return rank(e) === 0; }).length;
      var hiddenUnknown = hidden.filter(uncounted).length;
      more = '<div class="tpol__more">+' + hidden.length + " more" +
        (hiddenBlind
          ? ", " + hiddenBlind + " of which show nothing"
          : hiddenUnknown
            ? " — none of them is known to show nothing"
            : " — every one of them shows rows") + "</div>";
    }
    return '<div class="tpol">' +
      '<div class="tpol__head">' + esc(o.title || "What Agnes shows in each table") +
      '<span class="tpol__sum">' + esc(summary(sorted, audience)) + "</span></div>" +
      '<ul class="tpol__rows">' + rows + "</ul>" + gloss + more + "</div>";
  }

  window.AgnesTablePolicy = { render: render, verdict: verdict, summary: summary, rank: rank, CAP: CAP, RESERVE: RESERVE };
})();
