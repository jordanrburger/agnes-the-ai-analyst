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

  window.GroundedSelection = { split: split, BLOCK_LEAD: BLOCK_LEAD };
})(window);
