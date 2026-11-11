(function () {
  "use strict";

  var script = document.currentScript;
  if (!script) { return; }
  var share = script.getAttribute("data-share");
  var token = script.getAttribute("data-token");
  if (!share || !token || !/^[A-Za-z0-9_-]{1,128}$/.test(share)) { return; }
  if (typeof WebSocket !== "function" || typeof fetch !== "function" || typeof Map !== "function") { return; }

  var origin;
  try { origin = new URL(script.src).origin; } catch (error) { return; }
  var path = "/p/" + encodeURIComponent(share) + "/presence";
  var endpoint = origin + path;

  var MAX_DRAWN = 50;
  var MAX_PEERS = 200;
  var SEND_MS = 33;
  var MIN_DELTA = 0.002;
  var IDLE_MS = 60000;
  var BACKOFF = [1000, 2000, 5000, 10000, 30000];
  var CHROME = "[data-agnes-chrome]";
  var SVG = "http://www.w3.org/2000/svg";
  var STEP = /^([^\/:#]+):([1-9][0-9]{0,5})$/;
  var REFUSED = {};

  var CSS = `
:host { all: initial; }
.cur {
  position: absolute;
  top: 0;
  left: 0;
  display: block;
  pointer-events: none;
  will-change: transform;
  transition: opacity .4s ease;
}
.cur[hidden] { display: none; }
.cur.idle { opacity: .35; }
.cur svg {
  display: block;
  width: 16px;
  height: 20px;
  overflow: visible;
  filter: drop-shadow(0 1px 1px rgba(13, 22, 34, .35));
}
.tag {
  position: absolute;
  left: 12px;
  top: 17px;
  max-width: 160px;
  padding: 1px 6px;
  border-radius: 6px;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: 11px;
  font-weight: 600;
  line-height: 16px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  box-shadow: 0 1px 3px rgba(13, 22, 34, .25);
}
@media (prefers-reduced-motion: reduce) {
  .cur { transition: none; }
}
`;

  var visibility = "unset";
  var count = 0;
  var status = "connecting";
  var selfId = null;
  var choiceUrl = null;
  var peers = new Map();
  var socket = null;
  var authed = false;
  var stopped = false;
  var connecting = false;
  var attempt = 0;
  var retryTimer = null;
  var retryDue = false;
  var idleTimer = null;
  var frame = 0;
  var allStale = false;
  var debugged = false;
  var host = null;
  var layer = null;
  var motion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;

  var pendingMove = null;
  var lastSent = null;
  var lastSendAt = -Infinity;
  var cache = { target: null, a: null, el: null };

  function now() { return window.performance && performance.now ? performance.now() : Date.now(); }
  function hiddenTab() { return document.visibilityState === "hidden"; }

  function quiet(reason) {
    if (debugged) { return; }
    debugged = true;
    try { console.debug("Agnes live cursors off: " + reason); } catch (error) {}
  }

  function notify() {
    try { document.dispatchEvent(new CustomEvent("agnes:presence")); } catch (error) {}
  }

  function unit(value) {
    if (typeof value !== "number" || !isFinite(value)) { return null; }
    return Math.min(1, Math.max(0, value));
  }

  function round4(value) { return Math.round(value * 10000) / 10000; }

  function luminance(hex) {
    var channels = [1, 3, 5].map(function (at) {
      var c = parseInt(hex.slice(at, at + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
  }

  function inkFor(hex) {
    var l = luminance(hex);
    return (l + 0.05) / 0.058 >= 1.05 / (l + 0.05) ? "rgb(13, 22, 34)" : "rgb(255, 255, 255)";
  }

  function platform(el) { return !!(el && el.closest && el.closest(CHROME)); }

  function escapeId(value) {
    if (window.CSS && typeof window.CSS.escape === "function") { return window.CSS.escape(value); }
    return null;
  }

  function uniqueId(el) {
    var id = el.id;
    if (typeof id !== "string" || !id || id.length > 100) { return null; }
    if (document.getElementById(id) !== el) { return null; }
    var escaped = escapeId(id);
    if (escaped === null) { return null; }
    try {
      if (document.querySelectorAll("#" + escaped).length !== 1) { return null; }
    } catch (error) { return null; }
    return id;
  }

  function stepOf(el) {
    var tag = el.localName;
    if (!tag || /[\/:#]/.test(tag)) { return null; }
    var n = 1;
    for (var sibling = el.previousElementSibling; sibling; sibling = sibling.previousElementSibling) {
      if (sibling.localName === tag) { n += 1; }
    }
    return tag + ":" + n;
  }

  function encode(el) {
    var body = document.body;
    var steps = [];
    var node = el;
    while (node && node !== body) {
      var id = uniqueId(node);
      if (id !== null) { return "#" + encodeURIComponent(id) + (steps.length ? "/" + steps.reverse().join("/") : ""); }
      var step = stepOf(node);
      if (step === null) { return null; }
      steps.push(step);
      node = node.parentElement;
    }
    if (!body || node !== body) { return null; }
    return "body" + (steps.length ? "/" + steps.reverse().join("/") : "");
  }

  function anchorFor(el) {
    var body = document.body;
    if (!body) { return null; }
    if (!body.contains(el)) { el = body; }
    var a = encode(el);
    return a !== null && a.length <= 256 && /^[\x20-\x7e]+$/.test(a) ? { a: a, el: el } : null;
  }

  function resolve(a) {
    if (typeof a !== "string" || !a) { return null; }
    var parts = a.split("/");
    var node = null;
    if (parts[0] === "body") {
      node = document.body;
    } else if (parts[0].charAt(0) === "#") {
      var id;
      try { id = decodeURIComponent(parts[0].slice(1)); } catch (error) { return null; }
      if (!id) { return null; }
      node = document.getElementById(id);
      if (!node || uniqueId(node) === null) { return null; }
    }
    if (!node) { return null; }
    for (var i = 1; i < parts.length; i += 1) {
      var match = STEP.exec(parts[i]);
      if (!match) { return null; }
      var n = Number(match[2]);
      var found = null;
      for (var child = node.firstElementChild; child; child = child.nextElementSibling) {
        if (child.localName === match[1]) {
          n -= 1;
          if (n === 0) { found = child; break; }
        }
      }
      if (!found) { return null; }
      node = found;
    }
    if (platform(node) || !node.getClientRects().length) { return null; }
    var shown = window.getComputedStyle(node).visibility;
    if (shown === "hidden" || shown === "collapse") { return null; }
    return node;
  }

  function send(message, beforeAuth) {
    if (!socket || socket.readyState !== 1 || (!authed && !beforeAuth)) { return false; }
    try {
      var text = JSON.stringify(message);
      if (encodeURIComponent(text).replace(/%[0-9A-F]{2}/g, "x").length > 1024) { return false; }
      socket.send(text);
      return true;
    } catch (error) {
      return false;
    }
  }

  function canSend() { return authed && visibility === "visible"; }

  function clearCursor() {
    pendingMove = null;
    if (lastSent === null) { return; }
    lastSent = null;
    if (send({ t: "cur", a: null })) { lastSendAt = now(); }
  }

  function under(event) {
    var el = event.target;
    if (el && el.nodeType !== 1) { el = el.parentElement; }
    if (el && el.nodeType === 1 && !platform(el)) { return el; }
    if (!document.elementsFromPoint) { return null; }
    var list = document.elementsFromPoint(event.clientX, event.clientY);
    for (var i = 0; i < list.length; i += 1) {
      if (!platform(list[i])) { return list[i]; }
    }
    return null;
  }

  function flush() {
    if (!pendingMove) { return false; }
    var at = now();
    if (at - lastSendAt < SEND_MS) { return true; }
    var move = pendingMove;
    pendingMove = null;
    if (!canSend()) { return false; }
    if (move.el !== cache.target || !cache.el || !cache.el.isConnected) {
      var found = anchorFor(move.el);
      cache.target = move.el;
      cache.a = found ? found.a : null;
      cache.el = found ? found.el : null;
    }
    if (!cache.a) { clearCursor(); return false; }
    var rect = cache.el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) { clearCursor(); return false; }
    var x = round4(unit((move.x - rect.left) / rect.width));
    var y = round4(unit((move.y - rect.top) / rect.height));
    if (lastSent && lastSent.a === cache.a &&
        Math.abs(lastSent.x - x) < MIN_DELTA && Math.abs(lastSent.y - y) < MIN_DELTA) { return false; }
    if (send({ t: "cur", a: cache.a, x: x, y: y })) {
      lastSent = { a: cache.a, x: x, y: y };
      lastSendAt = at;
    }
    return false;
  }

  function onMove(event) {
    if (!event.isTrusted || !canSend()) { return; }
    if (event.pointerType !== "mouse" && event.pointerType !== "pen") { clearCursor(); return; }
    var el = under(event);
    if (!el) { clearCursor(); return; }
    pendingMove = { el: el, x: event.clientX, y: event.clientY };
    if (flush()) { schedule(); }
  }

  function ensureLayer() {
    if (!host) {
      host = document.createElement("agnes-presence");
      host.setAttribute("aria-hidden", "true");
      host.setAttribute("data-agnes-chrome", "");
      [["display", "block"], ["position", "fixed"], ["top", "0"], ["left", "0"], ["width", "0"],
        ["height", "0"], ["margin", "0"], ["padding", "0"], ["border", "0"], ["overflow", "visible"],
        ["pointer-events", "none"], ["z-index", "2147483647"], ["transform", "none"], ["opacity", "1"],
        ["visibility", "visible"]].forEach(function (pair) {
        host.style.setProperty(pair[0], pair[1], "important");
      });
      if (typeof host.attachShadow !== "function") { return null; }
      try { layer = host.attachShadow({ mode: "closed" }); } catch (error) { return null; }
      var style = document.createElement("style");
      style.textContent = CSS;
      layer.appendChild(style);
    }
    if (!layer) { return null; }
    if (!host.isConnected) { (document.body || document.documentElement).appendChild(host); }
    return layer;
  }

  function paint(peer) {
    if (!peer.node) { return; }
    peer.arrow.setAttribute("fill", peer.c);
    peer.tag.textContent = peer.n;
    peer.tag.style.backgroundColor = peer.c;
    peer.tag.style.color = inkFor(peer.c);
  }

  function ensureNode(peer) {
    if (peer.node) { return peer.node; }
    var root = ensureLayer();
    if (!root) { return null; }
    var node = document.createElement("div");
    node.className = "cur";
    var svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 16 20");
    var arrow = document.createElementNS(SVG, "path");
    arrow.setAttribute("d", "M1 1 L1 16.5 L5 12.8 L8 19 L10.6 17.8 L7.7 11.8 L13 11.8 Z");
    arrow.setAttribute("stroke", "white");
    arrow.setAttribute("stroke-width", "1.2");
    arrow.setAttribute("stroke-linejoin", "round");
    svg.appendChild(arrow);
    var tag = document.createElement("span");
    tag.className = "tag";
    node.appendChild(svg);
    node.appendChild(tag);
    node.hidden = true;
    root.appendChild(node);
    peer.node = node;
    peer.arrow = arrow;
    peer.tag = tag;
    paint(peer);
    return node;
  }

  function hide(peer) {
    if (peer.node) { peer.node.hidden = true; }
    peer.shown = false;
  }

  function removeNode(peer) {
    if (peer.node && peer.node.parentNode) { peer.node.parentNode.removeChild(peer.node); }
    peer.node = null;
  }

  function clearPeers() {
    peers.forEach(removeNode);
    peers.clear();
  }

  function upsert(raw) {
    if (!raw || typeof raw !== "object" || typeof raw.p !== "string" || !raw.p || raw.p.length > 64 || raw.p === selfId) { return; }
    var peer = peers.get(raw.p);
    if (!peer) {
      if (peers.size >= MAX_PEERS) { return; }
      peer = { p: raw.p, u: raw.p, n: "", c: "", a: null, x: null, y: null, el: null, resolved: false,
        rect: null, dirty: true, snap: true, shown: false, dx: 0, dy: 0, moved: now(), node: null };
      peers.set(raw.p, peer);
    }
    var name = typeof raw.n === "string" ? raw.n.trim().slice(0, 80) : "";
    var colour = typeof raw.c === "string" && /^#[0-9a-fA-F]{6}$/.test(raw.c) ? raw.c : "#697687";
    var changedLook = (name || "Reader") !== peer.n || colour !== peer.c;
    peer.u = typeof raw.u === "string" && raw.u ? raw.u.slice(0, 128) : raw.p;
    peer.n = name || "Reader";
    peer.c = colour;
    if (changedLook) { paint(peer); }
    var a = typeof raw.a === "string" && raw.a.length > 0 && raw.a.length <= 256 ? raw.a : null;
    var x = unit(raw.x);
    var y = unit(raw.y);
    if (x === null || y === null) { a = null; }
    if (a !== peer.a || x !== peer.x || y !== peer.y) {
      peer.moved = now();
      peer.dirty = true;
    }
    if (a !== peer.a) {
      peer.a = a;
      peer.el = null;
      peer.resolved = false;
      peer.snap = true;
    }
    peer.x = x;
    peer.y = y;
  }

  function drop(id) {
    var peer = typeof id === "string" ? peers.get(id) : null;
    if (!peer) { return; }
    removeNode(peer);
    peers.delete(id);
  }

  function setVisibilityState(value) {
    if (value !== "unset" && value !== "visible" && value !== "hidden") { return; }
    if (value !== "visible" && visibility === "visible") { clearCursor(); }
    visibility = value;
  }

  function setCount(value) {
    count = typeof value === "number" && isFinite(value) && value >= 0 ? Math.floor(value) : count;
  }

  function schedule() {
    if (frame || hiddenTab() || typeof window.requestAnimationFrame !== "function") { return; }
    frame = window.requestAnimationFrame(draw);
  }

  function scheduleIdle() {
    if (idleTimer !== null) { window.clearTimeout(idleTimer); idleTimer = null; }
    if (hiddenTab()) { return; }
    var next = Infinity;
    var at = now();
    peers.forEach(function (peer) {
      if (peer.shown && at - peer.moved < IDLE_MS) { next = Math.min(next, peer.moved + IDLE_MS); }
    });
    if (next === Infinity) { return; }
    idleTimer = window.setTimeout(function () { idleTimer = null; schedule(); }, Math.max(50, next - at + 20));
  }

  function draw() {
    frame = 0;
    var again = false;
    if (pendingMove && flush()) { again = true; }
    var reduced = !!(motion && motion.matches);
    var at = now();
    var drawn = 0;
    peers.forEach(function (peer) {
      var target = null;
      if (peer.a !== null && drawn < MAX_DRAWN) {
        if (!peer.resolved || (peer.el && !peer.el.isConnected)) {
          peer.el = resolve(peer.a);
          peer.resolved = true;
          peer.rect = null;
        }
        if (peer.el) {
          if (!peer.rect || peer.dirty || allStale) {
            if (allStale && !peer.dirty) { peer.snap = true; }
            peer.rect = peer.el.getBoundingClientRect();
          }
          var rect = peer.rect;
          if (rect.width > 0 || rect.height > 0) {
            target = { x: rect.left + peer.x * rect.width, y: rect.top + peer.y * rect.height };
          }
        }
      }
      peer.dirty = false;
      if (!target || !ensureNode(peer)) {
        hide(peer);
        return;
      }
      drawn += 1;
      if (!peer.shown || reduced || peer.snap) {
        peer.dx = target.x;
        peer.dy = target.y;
      } else {
        peer.dx += (target.x - peer.dx) * 0.4;
        peer.dy += (target.y - peer.dy) * 0.4;
        if (Math.abs(target.x - peer.dx) < 0.5 && Math.abs(target.y - peer.dy) < 0.5) {
          peer.dx = target.x;
          peer.dy = target.y;
        } else {
          again = true;
        }
      }
      peer.snap = false;
      peer.node.style.transform = "translate(" + peer.dx.toFixed(1) + "px, " + peer.dy.toFixed(1) + "px)";
      peer.node.classList.toggle("idle", at - peer.moved >= IDLE_MS);
      if (!peer.shown) {
        peer.node.hidden = false;
        peer.shown = true;
      }
    });
    allStale = false;
    if (again) { schedule(); }
    scheduleIdle();
  }

  function clearRetry() {
    if (retryTimer !== null) { window.clearTimeout(retryTimer); retryTimer = null; }
    retryDue = false;
  }

  function retryLater() {
    if (stopped) { return; }
    status = "connecting";
    clearRetry();
    if (hiddenTab()) { retryDue = true; return; }
    var delay = BACKOFF[Math.min(attempt, BACKOFF.length - 1)];
    attempt += 1;
    delay = Math.round(delay * (0.75 + Math.random() * 0.5));
    retryTimer = window.setTimeout(function () { retryTimer = null; connect(); }, delay);
  }

  function closeSocket() {
    var ws = socket;
    socket = null;
    authed = false;
    lastSent = null;
    pendingMove = null;
    if (!ws) { return; }
    ws.onopen = null;
    ws.onmessage = null;
    ws.onclose = null;
    ws.onerror = null;
    try { ws.close(1000); } catch (error) {}
  }

  function stop(reason) {
    stopped = true;
    status = "off";
    clearRetry();
    closeSocket();
    clearPeers();
    count = 0;
    quiet(reason);
    notify();
  }

  function closed(code) {
    socket = null;
    authed = false;
    lastSent = null;
    pendingMove = null;
    clearPeers();
    if (code === 4403 || code === 4429 || code === 4400) {
      stop("closed " + code);
      return;
    }
    status = "connecting";
    notify();
    if (code === 4408) {
      attempt = 0;
      connect();
      return;
    }
    retryLater();
  }

  function receive(data) {
    if (typeof data !== "string" || data.length > 1048576) { return; }
    var message;
    try { message = JSON.parse(data); } catch (error) { return; }
    if (!message || typeof message !== "object") { return; }
    if (message.t === "hello") {
      authed = true;
      attempt = 0;
      status = "live";
      selfId = typeof message.self === "string" ? message.self : null;
      clearPeers();
      setVisibilityState(message.visibility);
      if (Array.isArray(message.peers)) { message.peers.forEach(upsert); }
      setCount(message.count);
    } else if (message.t === "delta" && authed) {
      if (Array.isArray(message.up)) { message.up.forEach(upsert); }
      if (Array.isArray(message.gone)) { message.gone.forEach(drop); }
      setCount(message.count);
    } else if (message.t === "vis" && authed) {
      setVisibilityState(message.visibility);
    } else {
      return;
    }
    notify();
    schedule();
  }

  function open(ticket, wsPath) {
    var target = typeof wsPath === "string" && /^\/p\/[A-Za-z0-9_%-]{1,400}\/presence\/ws$/.test(wsPath) ? wsPath : path + "/ws";
    var ws;
    try { ws = new WebSocket(origin.replace(/^http/, "ws") + target); } catch (error) { retryLater(); return; }
    socket = ws;
    ws.onopen = function () { if (socket === ws) { send({ t: "auth", ticket: ticket }, true); } };
    ws.onmessage = function (event) { if (socket === ws) { receive(event.data); } };
    ws.onerror = function () {};
    ws.onclose = function (event) { if (socket === ws) { closed(event.code); } };
  }

  function connect() {
    if (stopped || connecting || socket) { return; }
    connecting = true;
    fetch(endpoint + "/ticket", {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: { Authorization: "Bearer " + token }
    }).then(function (response) {
      if (response.status === 401 || response.status === 403 || response.status === 404 || response.status === 429) { return REFUSED; }
      return response.ok ? response.json() : null;
    }).then(function (body) {
      connecting = false;
      if (stopped) { return; }
      if (body === REFUSED) { stop("ticket refused"); return; }
      if (!body || typeof body.ticket !== "string" || !body.ticket) { retryLater(); return; }
      if (typeof body.token === "string" && body.token) { token = body.token; }
      setChoice(body.choice);
      setVisibilityState(body.visibility);
      open(body.ticket, body.ws);
    }).catch(function () {
      connecting = false;
      retryLater();
    });
  }

  function setChoice(value) {
    if (typeof value !== "string" || value.charAt(0) !== "/" || value.charAt(1) === "/") { return; }
    try {
      var url = new URL(value, origin);
      if (url.origin === origin) { choiceUrl = url.href; }
    } catch (error) {}
  }

  function snapshot() {
    var seen = new Set();
    var people = [];
    peers.forEach(function (peer) {
      if (seen.has(peer.u)) { return; }
      seen.add(peer.u);
      people.push({ name: peer.n, color: peer.c });
    });
    return { status: status, visibility: visibility, count: count, people: people, choiceUrl: choiceUrl };
  }

  function changeVisibility(next) {
    if (next !== "hidden") { return Promise.reject(new Error("only hidden can be set here")); }
    if (stopped) { return Promise.reject(new Error("unavailable")); }
    return fetch(endpoint + "/visibility", {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: JSON.stringify({ visibility: next })
    }).then(function (response) {
      if (!response.ok) { throw new Error("refused"); }
      return response.json();
    }).then(function (body) {
      setVisibilityState(body && body.visibility);
      notify();
      return visibility;
    });
  }

  var api = Object.freeze({ state: snapshot, setVisibility: changeVisibility });
  try {
    Object.defineProperty(window, "AgnesPresence", { value: api, writable: false, configurable: false, enumerable: false });
  } catch (error) {
    return;
  }
  if (window.AgnesPresence !== api) { return; }

  function stale() {
    if (!peers.size) { return; }
    allStale = true;
    schedule();
  }

  document.addEventListener("pointermove", onMove, { capture: true, passive: true });
  document.documentElement.addEventListener("pointerleave", function (event) {
    if (event.pointerType === "mouse" || event.pointerType === "pen") { clearCursor(); }
  });
  window.addEventListener("scroll", stale, { capture: true, passive: true });
  window.addEventListener("resize", stale, { passive: true });
  document.addEventListener("visibilitychange", function () {
    if (hiddenTab()) {
      clearCursor();
      if (idleTimer !== null) { window.clearTimeout(idleTimer); idleTimer = null; }
      if (retryTimer !== null) { clearRetry(); retryDue = true; }
      return;
    }
    if (retryDue) { retryDue = false; retryLater(); }
    stale();
    schedule();
  });
  window.addEventListener("pagehide", function () {
    clearCursor();
    clearRetry();
    closeSocket();
    clearPeers();
    if (!stopped) { status = "connecting"; }
  });
  window.addEventListener("pageshow", function (event) {
    if (event.persisted && !stopped) {
      attempt = 0;
      notify();
      connect();
    }
  });

  notify();
  connect();
})();
