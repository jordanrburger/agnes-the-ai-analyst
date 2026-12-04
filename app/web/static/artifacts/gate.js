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
  var anchor = window.location.hash.slice(1);
  if (signIn && /^(rv-thread-[A-Za-z0-9_-]{1,128}|present(=[1-9][0-9]{0,4})?|[A-Za-z][A-Za-z0-9_-]{0,127})$/.test(anchor)) {
    var https = window.location.protocol === "https:";
    document.cookie = (https ? "__Host-" : "") + "pub_anchor=" +
      (el.getAttribute("data-share") || "") + ":" + anchor +
      "; path=/; max-age=300; samesite=lax" + (https ? "; secure" : "");
  }
  var share = el.getAttribute("data-share") || "";
  var passageCookie = el.getAttribute("data-passage-cookie") || "";
  var fragment = String(window.location.hash || "").replace(/^#/, "");
  var marker = fragment.lastIndexOf("agnes-passage=");
  if (share && /^(?:__Host-)?pub_hs_passage$/.test(passageCookie) &&
      marker >= 0 && (marker === 0 || fragment.charAt(marker - 1) === "&")) {
    var value = encodeURIComponent(share + "|" + fragment);
    if (value.length <= 3900) {
      try {
        document.cookie = passageCookie + "=" + value + "; Path=/; Max-Age=300; SameSite=Lax" +
          (window.location.protocol === "https:" ? "; Secure" : "");
      } catch (_) {}
    }
  }
  if (signIn) {
    var root = document.documentElement;
    root.setAttribute("data-gate-continuing", "");
    window.setTimeout(function () { root.removeAttribute("data-gate-continuing"); }, 4000);
    window.location.replace(signIn);
  }
})();
