(function () {
  "use strict";

  var MAX_TITLE = 200;
  var GAP_MS = 1000;

  var PROVIDERS = {
    youtube: { name: "YouTube", noun: "video", allow: "autoplay; encrypted-media; picture-in-picture; fullscreen", required: ["id"], optional: [] },
    vimeo: { name: "Vimeo", noun: "video", allow: "autoplay; fullscreen; picture-in-picture", required: ["id"], optional: ["h"] },
    loom: { name: "Loom", noun: "video", allow: "fullscreen", required: ["id"], optional: [] },
    figma: { name: "Figma", noun: "design", allow: "fullscreen", required: ["id", "k"], optional: ["n"] }
  };

  var FIELDS = {
    youtube_id: /^[A-Za-z0-9_-]{11}$/,
    vimeo_id: /^[0-9]{1,12}$/,
    vimeo_h: /^[0-9a-f]{6,20}$/,
    loom_id: /^[0-9a-f]{32}$/,
    figma_id: /^[A-Za-z0-9]{10,64}$/,
    figma_k: /^(?:design|proto|board)$/,
    figma_n: /^[0-9]{1,20}-[0-9]{1,20}$/
  };

  function hasControl(value) {
    for (var i = 0; i < value.length; i++) {
      var code = value.charCodeAt(i);
      if (code < 32 || code === 127) { return true; }
    }
    return false;
  }

  function readRequest(data) {
    if (!data || typeof data !== "object" || Array.isArray(data)) { return null; }
    if (data.type !== "agnes:embed-play" || data.v !== 1) { return null; }
    if (typeof data.provider !== "string" || !Object.prototype.hasOwnProperty.call(PROVIDERS, data.provider)) { return null; }
    if (typeof data.title !== "string" || !data.title || data.title.length > MAX_TITLE) { return null; }
    var raw = data.fields;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) { return null; }
    var info = PROVIDERS[data.provider];
    var allowed = info.required.concat(info.optional);
    var keys = Object.keys(raw);
    for (var i = 0; i < keys.length; i++) {
      if (allowed.indexOf(keys[i]) < 0) { return null; }
    }
    var fields = {};
    for (var j = 0; j < allowed.length; j++) {
      var key = allowed[j];
      var value = raw[key];
      if (value === undefined) {
        if (info.required.indexOf(key) >= 0) { return null; }
        continue;
      }
      var pattern = FIELDS[data.provider + "_" + key];
      if (typeof value !== "string" || hasControl(value) || !pattern || !pattern.test(value)) { return null; }
      fields[key] = value;
    }
    return { provider: data.provider, fields: fields, title: data.title };
  }

  function playerPath(request) {
    var pairs = [["p", request.provider]];
    var keys = ["id", "h", "k", "n"];
    for (var i = 0; i < keys.length; i++) {
      if (request.fields[keys[i]] !== undefined) { pairs.push([keys[i], request.fields[keys[i]]]); }
    }
    return "/_embed/play?" + pairs.map(function (pair) {
      return encodeURIComponent(pair[0]) + "=" + encodeURIComponent(pair[1]);
    }).join("&");
  }

  function publicLink(request) {
    var f = request.fields;
    if (request.provider === "youtube") { return "https://www.youtube.com/watch?v=" + encodeURIComponent(f.id); }
    if (request.provider === "vimeo") { return "https://vimeo.com/" + f.id + (f.h ? "/" + f.h : ""); }
    if (request.provider === "loom") { return "https://www.loom.com/share/" + f.id; }
    return "https://www.figma.com/" + f.k + "/" + f.id + (f.n ? "?node-id=" + encodeURIComponent(f.n) : "");
  }

  if (typeof module !== "undefined" && module && module.exports) {
    module.exports = { readRequest: readRequest, playerPath: playerPath, publicLink: publicLink };
  }

  var CSS = [
    ".rv-embed { position: fixed; inset: 0; z-index: 50; display: grid; place-items: center; padding: 16px; background: var(--rv-embed-scrim, rgba(10, 14, 22, .62)); }",
    ".rv-embed-card { width: min(960px, 100%); max-height: 100%; display: flex; flex-direction: column; background: var(--rv-embed-paper, var(--panel, #ffffff)); color: var(--rv-embed-fg, var(--ink, #0d1622)); border: 1px solid var(--rv-embed-line, var(--line, #d5dbe4)); border-radius: 12px; overflow: hidden; }",
    ".rv-embed-head { display: flex; align-items: center; gap: 12px; padding: 10px 14px; border-bottom: 1px solid var(--rv-embed-line, var(--line, #d5dbe4)); }",
    ".rv-embed-head strong { flex: 1; }",
    ".rv-embed-body { padding: 14px; overflow: auto; }",
    ".rv-embed-body p { margin: 0 0 8px; }",
    ".rv-embed-muted { color: var(--rv-embed-muted, var(--muted, #5b6372)); }",
    ".rv-embed-frame { width: 100%; height: 60vh; border: 0; background: var(--rv-embed-player-bg, #000000); display: block; }",
    ".rv-embed-foot { display: flex; align-items: center; gap: 12px; padding: 10px 14px; border-top: 1px solid var(--rv-embed-line, var(--line, #d5dbe4)); }",
    ".rv-embed-foot .spacer { flex: 1; }",
    ".rv-embed-sr { position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }"
  ].join("\n");

  var script = document.currentScript || document.querySelector('script[src$="/_static/review-embed.js"]');
  if (!script) { return; }

  var frameId = script.getAttribute("data-frame") || "rv-frame";
  var open = false;
  var dismissed = false;
  var lastAt = 0;
  var overlay = null;
  var opener = null;
  var styled = false;

  function frame() { return document.getElementById(frameId); }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined) { node.textContent = text; }
    return node;
  }

  function button(label, className) {
    var node = el("button", className || "btn btn-sm", label);
    node.setAttribute("type", "button");
    return node;
  }

  function close() {
    if (!overlay) { return; }
    document.removeEventListener("keydown", onKey, true);
    overlay.parentNode.removeChild(overlay);
    overlay = null;
    open = false;
    dismissed = true;
    var back = opener && opener.isConnected ? opener : frame();
    opener = null;
    if (back) { back.focus(); }
  }

  function focusables() {
    if (!overlay) { return []; }
    var nodes = overlay.querySelectorAll("button, a[href], iframe");
    var list = [];
    for (var i = 0; i < nodes.length; i++) {
      if (!nodes[i].disabled) { list.push(nodes[i]); }
    }
    return list;
  }

  function onKey(event) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (event.key !== "Tab" || !overlay) { return; }
    var list = focusables();
    if (!list.length) { return; }
    var first = list[0];
    var last = list[list.length - 1];
    var active = document.activeElement;
    var inside = overlay.contains(active);
    if (event.shiftKey && (!inside || active === first)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (!inside || active === last)) {
      event.preventDefault();
      first.focus();
    }
  }

  function mount(request, staged) {
    if (!styled) {
      var style = document.createElement("style");
      style.textContent = CSS;
      document.head.appendChild(style);
      styled = true;
    }
    var info = PROVIDERS[request.provider];
    opener = document.activeElement;
    overlay = el("div", "rv-embed");
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", info.name + " " + info.noun);
    var card = el("div", "rv-embed-card");
    var head = el("div", "rv-embed-head");
    head.appendChild(el("strong", "", info.name + " " + info.noun));
    var closeTop = button("Close");
    closeTop.addEventListener("click", close);
    head.appendChild(closeTop);
    var body = el("div", "rv-embed-body");
    var titleLine = el("p", staged ? "" : "rv-embed-muted", request.title);
    var playerBox = el("div", "rv-embed-player");
    body.appendChild(titleLine);
    body.appendChild(playerBox);
    var foot = el("div", "rv-embed-foot");
    var link = el("a", "", "Open on " + info.name + " \u2197");
    link.setAttribute("href", publicLink(request));
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
    link.appendChild(el("span", "rv-embed-sr", " (opens in a new tab)"));
    foot.appendChild(link);
    foot.appendChild(el("span", "spacer"));

    function mountPlayer() {
      while (playerBox.firstChild) { playerBox.removeChild(playerBox.firstChild); }
      var player = document.createElement("iframe");
      player.className = "rv-embed-frame";
      player.setAttribute("src", playerPath(request));
      player.setAttribute("title", info.name + " player");
      player.setAttribute("allow", info.allow);
      player.setAttribute("allowfullscreen", "");
      player.setAttribute("referrerpolicy", "no-referrer");
      playerBox.appendChild(player);
    }

    if (staged) {
      playerBox.appendChild(el("p", "rv-embed-muted", "This page asked to play a " + info.noun + " from " + info.name + ". Nothing is loaded from " + info.name + " until you press Play."));
      var play = button("Play", "btn btn-primary btn-sm");
      play.addEventListener("click", function () {
        mountPlayer();
        titleLine.className = "rv-embed-muted";
        foot.removeChild(play);
        closeTop.focus();
      });
      foot.appendChild(play);
    } else {
      mountPlayer();
    }
    card.appendChild(head);
    card.appendChild(body);
    card.appendChild(foot);
    overlay.appendChild(card);
    document.body.appendChild(overlay);
    document.addEventListener("keydown", onKey, true);
    open = true;
    var first = staged ? foot.querySelector("button") : closeTop;
    if (first) { first.focus(); }
  }

  window.addEventListener("message", function (event) {
    var target = frame();
    if (!target || !event.source || event.source !== target.contentWindow) { return; }
    var request = readRequest(event.data);
    if (!request || open) { return; }
    var now = Date.now();
    if (now - lastAt < GAP_MS) { return; }
    lastAt = now;
    var acting = !dismissed
      && !!(navigator.userActivation && navigator.userActivation.isActive === true)
      && document.activeElement === target;
    mount(request, !acting);
  });

  var current = frame();
  if (current) {
    current.addEventListener("load", function () {
      dismissed = false;
      lastAt = 0;
    });
  }
}());
