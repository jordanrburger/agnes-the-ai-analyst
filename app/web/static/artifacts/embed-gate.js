/* The embed gate's one script (reader host, `/p/<share>/v/<n>/embed`).
 *
 * The main Agnes origin's compare modal frames two version previews. When
 * this browser has no reader-host session (or the artifact is locked), the
 * frame gets this small page instead of the document, and this script tells
 * the parent why — to exactly `data-origin` (the main origin the response's
 * `frame-ancestors` names), never `*` — so the modal can show the fix
 * instead of two silent sign-in cards. It carries no identity and no content,
 * only the reason.
 */
(function () {
  "use strict";
  var el = document.currentScript;
  if (!el) { return; }
  var origin = el.getAttribute("data-origin") || "";
  var reason = el.getAttribute("data-reason") || "sign_in";
  if (!origin || window.parent === window) { return; }
  try {
    window.parent.postMessage({ type: "agnes-artifact-embed-gate", reason: reason }, origin);
  } catch (_) {
    /* A parent on any other origin simply does not hear about it. */
  }
})();
