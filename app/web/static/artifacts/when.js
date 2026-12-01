(function () {
  "use strict";

  var DAY_MS = 86400000;
  var NBSP = " ";

  function parse(value) {
    if (value === null || value === undefined || value === "") { return null; }
    if (value instanceof Date) { return isNaN(value.getTime()) ? null : value; }
    if (typeof value !== "string") { return null; }
    var s = value.trim().replace(" ", "T").replace(/(\.\d{3})\d+/, "$1");
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) { s += "T00:00:00Z"; }
    else if (/T\d{2}:\d{2}/.test(s) && !/(Z|[+\-]\d{2}:?\d{2})$/i.test(s)) { s += "Z"; }
    var d = new Date(s);
    return isNaN(d.getTime()) ? null : d;
  }

  function clock(d) {
    return d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
      .replace(/\s+(?=[ap]\.?\s?m\.?$)/i, NBSP);
  }

  function shortDate(d, now) {
    return d.toLocaleDateString(undefined, d.getFullYear() === now.getFullYear()
      ? { month: "short", day: "numeric" }
      : { month: "short", day: "numeric", year: "numeric" });
  }

  function dayStart(d) {
    return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  }

  function text(value, now) {
    var d = parse(value);
    if (!d) { return ""; }
    now = now || new Date();
    if (d.getTime() - now.getTime() > 60000) { return shortDate(d, now) + ", " + clock(d); }
    var minutes = Math.floor(Math.max(0, now.getTime() - d.getTime()) / 60000);
    if (minutes < 1) { return "just now"; }
    if (minutes < 60) { return minutes + NBSP + "min ago"; }
    var days = Math.round((dayStart(now) - dayStart(d)) / DAY_MS);
    if (days <= 0) { return clock(d); }
    if (days === 1) { return "Yesterday " + clock(d); }
    if (days < 7) { return days + NBSP + "days ago"; }
    return shortDate(d, now);
  }

  var EXACT = { weekday: "short", day: "numeric", month: "short", year: "numeric",
    hour: "numeric", minute: "2-digit", timeZoneName: "short" };
  var UTC_CLOCK = { hour: "numeric", minute: "2-digit", timeZone: "UTC", timeZoneName: "short" };

  function exact(value) {
    var d = parse(value);
    if (!d) { return ""; }
    var local = d.toLocaleString(undefined, EXACT);
    if (d.getTimezoneOffset() === 0) { return local; }
    var utc = d.getDate() === d.getUTCDate()
      ? d.toLocaleTimeString(undefined, UTC_CLOCK)
      : d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "UTC", timeZoneName: "short" });
    return local + " (" + utc + ")";
  }

  function element(value) {
    var node = document.createElement("time");
    if (!value) { node.textContent = "—"; return node; }
    node.setAttribute("datetime", String(value));
    node.setAttribute("data-when", "");
    node.textContent = text(value) || String(value);
    node.title = exact(value);
    return node;
  }

  function hydrate(root) {
    var nodes = (root || document).querySelectorAll("time[data-when]");
    for (var i = 0; i < nodes.length; i++) {
      var iso = nodes[i].getAttribute("datetime");
      var label = text(iso);
      if (!label) { continue; }
      nodes[i].textContent = label;
      nodes[i].title = exact(iso);
    }
  }

  window.AgnesWhen = { parse: parse, text: text, exact: exact, element: element, hydrate: hydrate };

  var own = document.currentScript;
  if (own && own.getAttribute("data-hydrate") === "off") { return; }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { hydrate(); });
  } else {
    hydrate();
  }
  window.setInterval(function () { hydrate(); }, 60000);
})();
