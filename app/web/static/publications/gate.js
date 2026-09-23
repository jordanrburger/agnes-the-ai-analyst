/* The sign-in gate's one script (reader host).
 *
 * In a person's browser, continue into sign-in (`data-sign-in`) at once —
 * what a browser used to get as a 302. Without script (an assistant's page
 * fetcher, a link unfurler) the page itself is what is read: a Sign-in
 * button plus the "For AI assistants" section.
 */
(function () {
  "use strict";
  var el = document.currentScript;
  if (!el) { return; }
  var signIn = el.getAttribute("data-sign-in") || "";
  if (signIn) { window.location.replace(signIn); }
})();
