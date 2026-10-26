/* =====================================================================
 * grounded_selection.js — split a persisted user message that carries the
 * server's grounded selection block (Ask Agnes in Artifacts) back into the
 * quote and the reader's question.
 *
 * `app/chat/artifact_selection.py::render_grounded` persists a companion's
 * question as ONE text: a lead line ("Selection from the document — …"),
 * the quote and its context as one JSON object `{before?, quote, after?}`
 * inside a nonce-fenced untrusted envelope, a blank line, then the reader's
 * own words. Both transcripts that show such
 * a row — the companion page and the full chat after "Open in full chat" —
 * show it as the chip it was sent with plus the question, never as the raw
 * block. This is the ONE parser they share; `split_grounded` on the server
 * is its mirror and `tests/test_grounded_selection_js.py` pins that the two
 * agree.
 *
 * The parse keys on the fence NONCE the opening line carries: a close line
 * inside the quote (author-controlled text) cannot end the block early. A
 * text not shaped like a block answers null and is shown as it is. Classic
 * script (no module syntax): the companion page loads plain scripts and the
 * chat page's module reads `window.GroundedSelection` after this ran.
 * ===================================================================== */

(function (window) {
  "use strict";

  var BLOCK_LEAD = "Selection from the document";
  var FENCE_BEGIN = "<<<UNTRUSTED_ARTIFACT_CONTENT ";
  var FENCE_END = "<<<END_UNTRUSTED_ARTIFACT_CONTENT ";

  /* {quote, question} or null. */
  function split(text) {
    if (typeof text !== "string" || text.indexOf(BLOCK_LEAD) !== 0) return null;
    var open = text.indexOf("\n" + FENCE_BEGIN);
    if (open < 0) return null;
    var nonceStart = open + 1 + FENCE_BEGIN.length;
    var nonceEnd = text.indexOf(">>>", nonceStart);
    if (nonceEnd < 0) return null;
    var nonce = text.slice(nonceStart, nonceEnd);
    var closeLine = "\n" + FENCE_END + nonce + ">>>";
    var close = text.indexOf(closeLine, nonceEnd);
    if (close < 0) return null;
    var inner = text.slice(nonceEnd + 3 + 1, close);
    /* ONE JSON object — {before?, quote, after?} — so a quote or context
       that itself contains a line like `after: …` is never cut. */
    var payload;
    try { payload = JSON.parse(inner); } catch (_) { return null; }
    if (!payload || typeof payload !== "object" || typeof payload.quote !== "string") return null;
    var question = text.slice(close + closeLine.length).replace(/^\n+/, "");
    return { quote: payload.quote, question: question };
  }

  /* The attached-artifacts block (`app/chat/artifact_attachments.py::
     render_attached`, the composer's "+ → Artifact" chips): a lead line
     ("Attached artifacts — …"), one line per artifact by identifier, the
     fixed reading instruction, then `{artifacts: [{ref, version, title}]}`
     inside the same nonce-fenced envelope, a blank line, and the sender's
     own words — which may themselves be a grounded selection block on a
     companion turn, so a renderer applies `split` to `question` next.
     Mirror of `split_attached`; the same parity test pins it. Titles are
     author-controlled: a caller sets them as textContent only.
     {artifacts: [{ref, version, title}], question} or null. */
  var ATTACHED_LEAD = "Attached artifacts";

  function _fenced(text, lead) {
    if (typeof text !== "string" || text.indexOf(lead) !== 0) return null;
    var open = text.indexOf("\n" + FENCE_BEGIN);
    if (open < 0) return null;
    var nonceStart = open + 1 + FENCE_BEGIN.length;
    var nonceEnd = text.indexOf(">>>", nonceStart);
    if (nonceEnd < 0) return null;
    var nonce = text.slice(nonceStart, nonceEnd);
    var closeLine = "\n" + FENCE_END + nonce + ">>>";
    var close = text.indexOf(closeLine, nonceEnd);
    if (close < 0) return null;
    var payload;
    try { payload = JSON.parse(text.slice(nonceEnd + 3 + 1, close)); } catch (_) { return null; }
    if (!payload || typeof payload !== "object") return null;
    return { payload: payload, question: text.slice(close + closeLine.length).replace(/^\n+/, "") };
  }

  function splitAttached(text) {
    var parsed = _fenced(text, ATTACHED_LEAD);
    /* An empty list is not a block (nothing to show; a forged lead must not
       hide the text after it) — the server-side twin agrees. */
    if (!parsed || !Array.isArray(parsed.payload.artifacts) || !parsed.payload.artifacts.length) return null;
    var items = [];
    for (var i = 0; i < parsed.payload.artifacts.length; i++) {
      var raw = parsed.payload.artifacts[i];
      if (!raw || typeof raw !== "object" || typeof raw.ref !== "string") return null;
      items.push({
        ref: raw.ref,
        version: Number.isInteger(raw.version) ? raw.version : null,
        title: typeof raw.title === "string" ? raw.title : "",
      });
    }
    return { artifacts: items, question: parsed.question };
  }

  var RUN_LEAD = "About a scheduled run";

  function splitRunContext(text) {
    var parsed = _fenced(text, RUN_LEAD);
    if (!parsed || typeof parsed.payload.run_id !== "string") return null;
    return { run: parsed.payload, question: parsed.question };
  }

  var DAY_LEAD = "About an item from the person's day";

  function splitDayContext(text) {
    var parsed = _fenced(text, DAY_LEAD);
    var about = parsed && parsed.payload;
    if (!about || (about.kind !== "meeting" && about.kind !== "issue") || typeof about.title !== "string") return null;
    return { about: about, question: parsed.question };
  }

  window.GroundedSelection = {
    split: split,
    splitAttached: splitAttached,
    splitRunContext: splitRunContext,
    splitDayContext: splitDayContext,
    BLOCK_LEAD: BLOCK_LEAD,
    ATTACHED_LEAD: ATTACHED_LEAD,
  };
})(window);
