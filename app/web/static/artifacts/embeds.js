(function () {
  "use strict";

  var MAX_MARKERS = 50;
  var MAX_GOOGLE_FRAMES = 10;
  var MAX_TITLE = 200;
  var MAX_URL = 2048;

  var UNSAFE = /[^\x21-\x7e]|\\/;
  var ENCODED_SEPARATORS = /%2f|%5c/i;
  var URL_SPLIT = /^https:\/\/([^\/?#]*)(\/[^?#]*)?(?:\?([^#]*))?(?:#(.*))?$/i;

  var ID_YOUTUBE = /^[A-Za-z0-9_-]{11}$/;
  var ID_VIMEO = /^[0-9]{1,12}$/;
  var HASH_VIMEO = /^[0-9a-f]{6,20}$/;
  var ID_LOOM = /^[0-9a-f]{32}$/;
  var SLUG_LOOM = /^(?:[A-Za-z0-9._~%-]{0,200}-)?([0-9a-f]{32})$/;
  var KEY_FIGMA = /^[A-Za-z0-9]{10,64}$/;
  var SLUG_FIGMA = /^[A-Za-z0-9._~%+-]{1,200}$/;
  var NODE_RAW = /^([0-9]{1,20})(?:-|:|%3[Aa])([0-9]{1,20})$/;
  var ID_GOOGLE = /^[A-Za-z0-9_-]{20,100}$/;
  var GID = /^[0-9]{1,12}$/;
  var RESOURCE_KEY = /^[A-Za-z0-9_-]{1,64}$/;
  var FIGMA_KINDS = { file: "design", design: "design", proto: "proto", board: "board" };

  var PROVIDERS = {
    youtube: { name: "YouTube", noun: "video", inline: false },
    vimeo: { name: "Vimeo", noun: "video", inline: false },
    loom: { name: "Loom", noun: "video", inline: false },
    figma: { name: "Figma", noun: "design", inline: false },
    google_sheets: { name: "Google Sheets", noun: "", inline: true },
    google_docs: { name: "Google Docs", noun: "", inline: true }
  };

  var REJECT = { reject: true };

  function need(pattern, value) {
    if (typeof value !== "string" || !pattern.test(value)) { throw REJECT; }
    return value;
  }

  function decodeKey(name) {
    return name.replace(/%([0-9a-fA-F]{2})/g, function (whole, hex) {
      var code = parseInt(hex, 16);
      return code < 128 ? String.fromCharCode(code) : whole;
    });
  }

  function param(query, key) {
    var found = [];
    var parts = query.split("&");
    for (var i = 0; i < parts.length; i++) {
      var part = parts[i];
      if (!part) { continue; }
      var at = part.indexOf("=");
      var name = at < 0 ? part : part.slice(0, at);
      if (decodeKey(name) === key) { found.push(at < 0 ? "" : part.slice(at + 1)); }
    }
    if (found.length > 1) { throw REJECT; }
    return found.length ? found[0] : null;
  }

  function nodeId(query) {
    var raw = param(query, "node-id");
    if (raw === null) { return null; }
    var match = NODE_RAW.exec(raw);
    if (!match) { throw REJECT; }
    return match[1] + "-" + match[2];
  }

  function youtube(host, segments, query) {
    var video;
    if (host === "youtu.be") {
      if (segments.length !== 1) { throw REJECT; }
      video = segments[0];
    } else if (segments.length === 1 && segments[0] === "watch") {
      video = param(query, "v") || "";
    } else if (segments.length === 2 && (segments[0] === "shorts" || segments[0] === "embed" || segments[0] === "live")) {
      video = segments[1];
    } else {
      throw REJECT;
    }
    return { provider: "youtube", fields: { id: need(ID_YOUTUBE, video) } };
  }

  function vimeo(host, segments, query) {
    var video;
    var pathHash = null;
    if (host === "player.vimeo.com") {
      if (segments.length !== 2 || segments[0] !== "video") { throw REJECT; }
      video = segments[1];
    } else if (segments.length === 1) {
      video = segments[0];
    } else if (segments.length === 2) {
      video = segments[0];
      pathHash = segments[1];
    } else {
      throw REJECT;
    }
    var fields = { id: need(ID_VIMEO, video) };
    var queryHash = param(query, "h");
    if (pathHash !== null) {
      need(HASH_VIMEO, pathHash);
      if (queryHash !== null && queryHash !== pathHash) { throw REJECT; }
      fields.h = pathHash;
    } else if (queryHash !== null) {
      fields.h = need(HASH_VIMEO, queryHash);
    }
    return { provider: "vimeo", fields: fields };
  }

  function loom(host, segments) {
    if (segments.length !== 2) { throw REJECT; }
    if (segments[0] === "embed") {
      return { provider: "loom", fields: { id: need(ID_LOOM, segments[1]) } };
    }
    if (segments[0] === "share") {
      var match = SLUG_LOOM.exec(segments[1]);
      if (!match) { throw REJECT; }
      return { provider: "loom", fields: { id: match[1] } };
    }
    throw REJECT;
  }

  function figma(host, segments, query) {
    if ((segments.length !== 2 && segments.length !== 3) || !Object.prototype.hasOwnProperty.call(FIGMA_KINDS, segments[0])) {
      throw REJECT;
    }
    if (segments.length === 3) { need(SLUG_FIGMA, segments[2]); }
    var fields = { id: need(KEY_FIGMA, segments[1]), k: FIGMA_KINDS[segments[0]] };
    var at = nodeId(query);
    if (at !== null) { fields.n = at; }
    return { provider: "figma", fields: fields };
  }

  function google(host, segments, query) {
    if ((segments.length !== 3 && segments.length !== 4) || segments[1] !== "d") { throw REJECT; }
    var provider;
    var suffixes;
    if (segments[0] === "spreadsheets") {
      provider = "google_sheets";
      suffixes = ["edit", "view", "htmlview", "preview"];
    } else if (segments[0] === "document") {
      provider = "google_docs";
      suffixes = ["edit", "view", "preview"];
    } else {
      throw REJECT;
    }
    if (segments.length === 4 && suffixes.indexOf(segments[3]) < 0) { throw REJECT; }
    var fields = { id: need(ID_GOOGLE, segments[2]) };
    if (provider === "google_sheets") {
      var gid = param(query, "gid");
      if (gid !== null) { fields.gid = need(GID, gid); }
    }
    var key = param(query, "resourcekey");
    if (key !== null) { fields.resourcekey = need(RESOURCE_KEY, key); }
    return { provider: provider, fields: fields };
  }

  var PARSERS = {
    "youtube.com": youtube,
    "www.youtube.com": youtube,
    "m.youtube.com": youtube,
    "youtu.be": youtube,
    "vimeo.com": vimeo,
    "www.vimeo.com": vimeo,
    "player.vimeo.com": vimeo,
    "www.loom.com": loom,
    "loom.com": loom,
    "www.figma.com": figma,
    "figma.com": figma,
    "docs.google.com": google
  };

  function parse(url) {
    if (typeof url !== "string" || !url || url.length > MAX_URL) { return null; }
    if (UNSAFE.test(url)) { return null; }
    var match = URL_SPLIT.exec(url);
    if (!match) { return null; }
    var authority = match[1].toLowerCase();
    var path = match[2];
    var query = match[3] || "";
    if (!Object.prototype.hasOwnProperty.call(PARSERS, authority) || path === undefined || ENCODED_SEPARATORS.test(path)) {
      return null;
    }
    var segments = path.slice(1).split("/");
    if (segments.length && segments[segments.length - 1] === "") { segments.pop(); }
    try {
      if (authority === "docs.google.com" && match[4]) {
        var fragmentGid = param(match[4], "gid");
        if (fragmentGid !== null) { query = query ? query + "&gid=" + fragmentGid : "gid=" + fragmentGid; }
      }
      return PARSERS[authority](authority, segments, query);
    } catch (err) {
      if (err === REJECT) { return null; }
      throw err;
    }
  }

  function enc(value) { return encodeURIComponent(value); }

  function join(pairs) {
    return pairs.map(function (pair) { return enc(pair[0]) + "=" + enc(pair[1]); }).join("&");
  }

  function playerQuery(ref) {
    var pairs = [["p", ref.provider], ["id", ref.fields.id]];
    var keys = ["h", "k", "n"];
    for (var i = 0; i < keys.length; i++) {
      if (Object.prototype.hasOwnProperty.call(ref.fields, keys[i])) { pairs.push([keys[i], ref.fields[keys[i]]]); }
    }
    return join(pairs);
  }

  function playerUrl(ref) {
    var f = ref.fields;
    if (ref.provider === "youtube") { return "https://www.youtube-nocookie.com/embed/" + f.id; }
    if (ref.provider === "vimeo") {
      return "https://player.vimeo.com/video/" + f.id + (f.h ? "?" + join([["h", f.h]]) : "");
    }
    if (ref.provider === "loom") { return "https://www.loom.com/embed/" + f.id; }
    if (ref.provider === "figma") {
      var pairs = [["embed-host", "agnes"]];
      if (f.n) { pairs.push(["node-id", f.n]); }
      return "https://embed.figma.com/" + f.k + "/" + f.id + "?" + join(pairs);
    }
    return null;
  }

  function frameUrl(ref) {
    var f = ref.fields;
    var pairs = [];
    if (f.gid) { pairs.push(["gid", f.gid]); }
    if (f.resourcekey) { pairs.push(["resourcekey", f.resourcekey]); }
    var suffix = pairs.length ? "?" + join(pairs) : "";
    if (ref.provider === "google_sheets") { return "https://docs.google.com/spreadsheets/d/" + f.id + "/preview" + suffix; }
    if (ref.provider === "google_docs") { return "https://docs.google.com/document/d/" + f.id + "/preview" + suffix; }
    return null;
  }

  function targetUrl(ref) {
    return PROVIDERS[ref.provider].inline ? frameUrl(ref) : playerUrl(ref);
  }

  if (typeof module !== "undefined" && module && module.exports) {
    module.exports = {
      parse: parse,
      playerQuery: playerQuery,
      playerUrl: playerUrl,
      frameUrl: frameUrl,
      targetUrl: targetUrl,
      PROVIDERS: PROVIDERS
    };
  }

  var script = document.currentScript || document.querySelector('script[src$="/_static/embeds.js"]');
  if (!script) { return; }

  function attr(name) { return script.getAttribute(name) || ""; }

  var mode = attr("data-mode");
  if (mode !== "framed" && mode !== "inert") { mode = "top"; }
  var googleOn = attr("data-google") === "on";
  var googleOff = attr("data-google-off") === "preview" ? "preview" : "live-data";
  var parentOrigin = attr("data-parent-origin");
  var playerBase = /^https?:\/\/[^\/?#\s]+\/_embed\/play$/.test(attr("data-player")) ? attr("data-player") : "";

  var CSS = [
    ".agnes-embed-card { box-sizing: border-box; display: block; max-width: 340px; margin: 12px 0; border: 1px solid var(--agnes-embed-line, #d9dde4); border-radius: 12px; overflow: hidden; background: var(--agnes-embed-paper, #ffffff); color: var(--agnes-embed-fg, #1b1f27); font: 14px/1.4 system-ui, -apple-system, 'Segoe UI', sans-serif; text-align: left; }",
    ".agnes-embed-open { display: block; width: 100%; margin: 0; padding: 0; border: 0; background: transparent; color: inherit; font: inherit; text-align: left; }",
    "button.agnes-embed-open { cursor: pointer; }",
    "button.agnes-embed-open:hover, button.agnes-embed-open:focus-visible { outline: 3px solid var(--agnes-embed-accent-soft, #e8eefc); outline-offset: -3px; }",
    ".agnes-embed-poster { aspect-ratio: 16 / 9; display: grid; place-items: center; position: relative; color: var(--agnes-embed-on-poster, #ffffff); }",
    ".agnes-embed-play { width: 52px; height: 52px; border-radius: 50%; background: var(--agnes-embed-play-bg, rgba(0, 0, 0, .55)); display: grid; place-items: center; }",
    ".agnes-embed-play::before { content: ''; border-left: 16px solid var(--agnes-embed-on-poster, #ffffff); border-top: 10px solid transparent; border-bottom: 10px solid transparent; margin-left: 4px; }",
    ".agnes-embed-provider { position: absolute; left: 10px; top: 10px; font-size: 12px; font-weight: 600; background: var(--agnes-embed-pill-bg, rgba(0, 0, 0, .35)); padding: 2px 8px; border-radius: 999px; }",
    ".agnes-embed-youtube { background: linear-gradient(135deg, var(--agnes-embed-yt-a, #3a0a12), var(--agnes-embed-yt-b, #ff0033)); }",
    ".agnes-embed-vimeo { background: linear-gradient(135deg, var(--agnes-embed-vimeo-a, #07384a), var(--agnes-embed-vimeo-b, #1ab7ea)); }",
    ".agnes-embed-loom { background: linear-gradient(135deg, var(--agnes-embed-loom-a, #1e1a5c), var(--agnes-embed-loom-b, #625df5)); }",
    ".agnes-embed-figma { background: linear-gradient(135deg, var(--agnes-embed-figma-a, #2d1650), var(--agnes-embed-figma-b, #a259ff)); }",
    ".agnes-embed-body { display: grid; gap: 2px; padding: 10px 12px 4px; }",
    ".agnes-embed-title { font-weight: 600; overflow-wrap: anywhere; }",
    ".agnes-embed-sub { font-size: 12px; color: var(--agnes-embed-muted, #5b6372); }",
    ".agnes-embed-links { display: flex; flex-wrap: wrap; gap: 4px 14px; padding: 4px 12px 12px; font-size: 13px; }",
    ".agnes-embed-links a, .agnes-embed-open-link { color: var(--agnes-embed-accent, #2f5bd3); text-decoration: none; }",
    ".agnes-embed-links a:hover, .agnes-embed-links a:focus-visible { text-decoration: underline; }",
    ".agnes-embed-sr { position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }",
    ".agnes-embed-frame { margin: 12px 0 4px; border: 1px solid var(--agnes-embed-line, #d9dde4); border-radius: 10px; overflow: hidden; background: var(--agnes-embed-paper, #ffffff); }",
    ".agnes-embed-frame iframe { display: block; width: 100%; height: 480px; border: 0; }",
    ".agnes-embed-note { margin: 4px 0 12px; font-size: 12px; color: var(--agnes-embed-muted, #5b6372); }",
    "@media (prefers-color-scheme: dark) {",
    ".agnes-embed-card { border-color: var(--agnes-embed-line, #2c313a); background: var(--agnes-embed-paper, #181c23); color: var(--agnes-embed-fg, #e8eaee); }",
    "button.agnes-embed-open:hover, button.agnes-embed-open:focus-visible { outline-color: var(--agnes-embed-accent-soft, #1f2a44); }",
    ".agnes-embed-sub, .agnes-embed-note { color: var(--agnes-embed-muted, #9aa2b1); }",
    ".agnes-embed-links a { color: var(--agnes-embed-accent, #7a9cff); }",
    ".agnes-embed-frame { border-color: var(--agnes-embed-line, #2c313a); background: var(--agnes-embed-paper, #181c23); }",
    "}"
  ].join("\n");

  var styled = false;
  var processed = 0;
  var frames = 0;
  var handled = typeof WeakSet === "function" ? new WeakSet() : null;

  function ensureStyle() {
    if (styled) { return; }
    var style = document.createElement("style");
    style.setAttribute("data-agnes-embed-style", "");
    style.textContent = CSS;
    (document.head || document.documentElement).appendChild(style);
    styled = true;
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) { node.className = className; }
    if (text !== undefined) { node.textContent = text; }
    return node;
  }

  function titleOf(link, info) {
    var text = String(link.textContent || "").replace(/\s+/g, " ").trim();
    if (!text) { text = info.name + (info.noun ? " " + info.noun : ""); }
    return text.length > MAX_TITLE ? text.slice(0, MAX_TITLE - 1) + "\u2026" : text;
  }

  function playUrl(ref) {
    return playerBase ? playerBase + "?" + playerQuery(ref) : "";
  }

  function wideAndPrecise() {
    try {
      return !!(window.matchMedia && window.matchMedia("(pointer: fine)").matches && window.innerWidth >= 768);
    } catch (err) {
      return false;
    }
  }

  function play(ref, title) {
    if (mode === "inert") { return; }
    if (mode === "framed") {
      if (!parentOrigin || window.parent === window) { return; }
      window.parent.postMessage(
        { type: "agnes:embed-play", v: 1, provider: ref.provider, fields: ref.fields, title: title },
        parentOrigin
      );
      return;
    }
    var url = playUrl(ref);
    if (!url) { return; }
    window.open(url, "_blank", wideAndPrecise() ? "popup,width=960,height=600,noopener" : "noopener");
  }

  function newTabLink(link, text) {
    link.removeAttribute("aria-label");
    link.removeAttribute("aria-labelledby");
    link.textContent = text;
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
    link.appendChild(el("span", "agnes-embed-sr", " (opens in a new tab)"));
  }

  function buildCard(link, ref, info) {
    var title = titleOf(link, info);
    var card = el("div", "agnes-embed-card");
    var poster = el("span", "agnes-embed-poster agnes-embed-" + ref.provider);
    poster.appendChild(el("span", "agnes-embed-provider", info.name));
    var body = el("span", "agnes-embed-body");
    body.appendChild(el("span", "agnes-embed-title", title));
    var links = el("div", "agnes-embed-links");

    if (mode === "inert") {
      var still = el("div", "agnes-embed-open");
      still.appendChild(poster);
      still.appendChild(body);
      body.appendChild(el("span", "agnes-embed-sub", "Open the artifact to play"));
      card.appendChild(still);
    } else {
      poster.appendChild(el("span", "agnes-embed-play"));
      body.appendChild(el("span", "agnes-embed-sub", info.name + (info.noun ? " " + info.noun : "")));
      var open = el("button", "agnes-embed-open");
      open.setAttribute("type", "button");
      open.setAttribute(
        "aria-label",
        "Play " + title + " (" + info.name + ")" + (mode === "top" ? ", opens in a new window" : "")
      );
      open.appendChild(poster);
      open.appendChild(body);
      open.addEventListener("click", function (event) {
        if (event.defaultPrevented || event.button !== 0) { return; }
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) { return; }
        event.preventDefault();
        event.stopPropagation();
        play(ref, title);
      });
      card.appendChild(open);
    }
    card.appendChild(links);

    newTabLink(link, "Open on " + info.name + " \u2197");

    if (mode === "top") {
      var url = playUrl(ref);
      if (url) {
        var fallback = el("a", "");
        fallback.setAttribute("href", url);
        newTabLink(fallback, "Open player \u2197");
        links.appendChild(fallback);
      }
    }
    return { card: card, links: links };
  }

  function noteText() {
    return mode === "inert" || googleOff === "preview" ? "Open the artifact to see it" : "Shown as a link on pages with live data";
  }

  function convert(link) {
    var ref = parse(link.getAttribute("href"));
    if (!ref) { return; }
    var info = PROVIDERS[ref.provider];
    var parent = link.parentNode;
    if (!parent) { return; }
    if (info.inline) {
      ensureStyle();
      if (!googleOn) {
        var plainTitle = titleOf(link, info);
        parent.insertBefore(el("span", "agnes-embed-title", plainTitle + " "), link);
        newTabLink(link, "Open on " + info.name + " \u2197");
        link.setAttribute("data-agnes-embed-done", "");
        parent.insertBefore(el("div", "agnes-embed-note", noteText()), link.nextSibling);
        return;
      }
      if (frames >= MAX_GOOGLE_FRAMES) { return; }
      frames++;
      var title = titleOf(link, info);
      var wrap = el("div", "agnes-embed-frame");
      var frame = document.createElement("iframe");
      frame.setAttribute("src", frameUrl(ref));
      frame.setAttribute("title", info.name + ": " + title);
      frame.setAttribute("loading", "lazy");
      wrap.appendChild(frame);
      newTabLink(link, "Open on " + info.name + " \u2197");
      link.setAttribute("data-agnes-embed-done", "");
      parent.insertBefore(wrap, link);
      return;
    }
    ensureStyle();
    var built = buildCard(link, ref, info);
    link.setAttribute("data-agnes-embed-done", "");
    parent.insertBefore(built.card, link);
    built.links.insertBefore(link, built.links.firstChild);
  }

  function run() {
    var links = document.querySelectorAll("a[data-agnes-embed]");
    for (var i = 0; i < links.length; i++) {
      var link = links[i];
      if (link.hasAttribute("data-agnes-embed-done")) { continue; }
      if (handled) {
        if (handled.has(link)) { continue; }
        handled.add(link);
      }
      if (processed >= MAX_MARKERS) { break; }
      processed++;
      convert(link);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", run);
  } else {
    run();
  }
  window.addEventListener("load", run);
}());
