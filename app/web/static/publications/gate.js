/* The sign-in / unlock gate's one script (reader host).
 *
 * A navigation never carries the part of a URL after `#`, so the server
 * cannot tell a guest invitation link (`/p/<share>/review#invite=<id>.<secret>`)
 * from a bare link. This script can:
 *
 *   - `#invite=` present: exchange the invitation ONCE for a path-scoped
 *     guest cookie (`POST /p/<share>/guest/session`, secret in the
 *     `X-Publication-Guest` header, never in a URL), then reload. The
 *     fragment is left in place so the review page picks the guest up
 *     exactly as it always has.
 *   - otherwise, on the sign-in gate: continue into sign-in (`data-sign-in`)
 *     immediately, which is what a browser used to get as a 302.
 *
 * A second failed pass in the same tab stops and shows the error rather than
 * looping (a short-lived sessionStorage marker per share).
 */
(function () {
  "use strict";
  var el = document.currentScript;
  if (!el) { return; }
  var share = el.getAttribute("data-share") || "";
  var signIn = el.getAttribute("data-sign-in") || "";

  function readInvite() {
    var hash = String(window.location.hash || "");
    var at = hash.indexOf("invite=");
    if (at < 0) { return null; }
    var value = hash.slice(at + 7).split("&")[0];
    if (!value || value.indexOf(".") < 1) { return null; }
    try { return decodeURIComponent(value); } catch (err) { return value; }
  }

  function showError() {
    var node = document.getElementById("gate-guest-error");
    if (node) { node.hidden = false; }
  }

  var invite = readInvite();
  if (!invite) {
    if (signIn) { window.location.replace(signIn); }
    return;
  }

  var marker = "pub_guest_try_" + share;
  var tried = false;
  try {
    /* Only a pass in the last 30 s counts: a stale marker from an earlier,
       successful visit must not block a fresh exchange. */
    tried = Date.now() - Number(window.sessionStorage.getItem(marker) || 0) < 30000;
  } catch (err) { tried = false; }
  if (tried) {
    try { window.sessionStorage.removeItem(marker); } catch (err) { /* non-fatal */ }
    showError();
    return;
  }

  window.fetch("/p/" + encodeURIComponent(share) + "/guest/session", {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-Publication-Guest": invite, "Accept": "application/json" }
  }).then(function (response) {
    if (!response.ok) { showError(); return; }
    try { window.sessionStorage.setItem(marker, String(Date.now())); } catch (err) { /* non-fatal */ }
    window.location.reload();
  }, showError);
})();
