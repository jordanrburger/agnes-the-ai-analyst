(function () {
  "use strict";
  var root = document.querySelector(".gr");
  if (!root) { return; }
  var frame = document.getElementById("gr-frame");
  var menu = document.getElementById("gr-menu");
  var panel = document.getElementById("gr-panel");
  var toastEl = document.getElementById("gr-toast");
  var menuButton = root.querySelector('[data-gr="menu"]');
  var share = root.getAttribute("data-share") || "";
  var copyUrl = root.getAttribute("data-copy-url") || window.location.href;
  var title = root.getAttribute("data-title") || document.title;
  var toastTimer = 0;
  var PASSAGE_RE = /^(?:[A-Za-z0-9!$&'()*+,\-./:;=?@_~%]{0,512}&)?agnes-passage=[A-Za-z0-9!'()*\-._~%]{1,4100}$/;
  var PASSAGE_MAX = 4200;

  function passageHash(hash) {
    var raw = String(hash || "").replace(/^#/, "");
    return raw.length <= PASSAGE_MAX && PASSAGE_RE.test(raw) ? "#" + raw : "";
  }

  var passage = frame ? passageHash(window.location.hash) : "";
  if (passage) { frame.setAttribute("src", String(frame.getAttribute("src") || "").split("#")[0] + passage); }

  var passageUrl = root.getAttribute("data-passage-url") || "";

  var DRAFT_PREFIX = "agnes.draft.v1:";
  var DRAFT_FIELDS = 200;
  var DRAFT_KEY_CHARS = 256;
  var DRAFT_VALUE_BYTES = 32768;
  var DRAFT_TOTAL_BYTES = 262144;
  var DRAFT_SAVE_MS = 300;

  function draftStorage() {
    try { return window.localStorage || null; } catch (e) { return null; }
  }

  function byteLength(text) {
    if (typeof TextEncoder === "function") { return new TextEncoder().encode(text).length; }
    return text.length * 3;
  }

  function counters(raw) {
    var out = {};
    if (!raw || typeof raw !== "object") { return out; }
    Object.keys(raw).forEach(function (key) {
      if (typeof raw[key] === "number" && isFinite(raw[key])) { out[key] = raw[key]; }
    });
    return out;
  }

  function draftStore(storageKey) {
    var record = load();
    var sizes = {};
    var timer = 0;
    var gone = false;

    function load() {
      var parsed = null;
      var storage = draftStorage();
      try { parsed = storage ? JSON.parse(storage.getItem(storageKey) || "null") : null; } catch (e) { parsed = null; }
      var fields = {};
      var raw = parsed && typeof parsed === "object" && parsed.fields && typeof parsed.fields === "object" ? parsed.fields : {};
      Object.keys(raw).forEach(function (key) {
        var entry = raw[key];
        if (key.length > DRAFT_KEY_CHARS || !entry || typeof entry.v !== "string" || typeof entry.rev !== "number") { return; }
        fields[key] = { v: entry.v, rev: entry.rev, at: Number(entry.at) || 0, deleted: entry.deleted === true };
      });
      return { fields: fields, acked: counters(parsed && parsed.acked), opened: counters(parsed && parsed.opened) };
    }

    function save() {
      timer = 0;
      var storage = draftStorage();
      if (gone || !storage) { return; }
      try {
        if (Object.keys(record.fields).length) { storage.setItem(storageKey, JSON.stringify(record)); } else { storage.removeItem(storageKey); }
      } catch (e) { return; }
    }

    function schedule() {
      if (!timer && !gone) { timer = window.setTimeout(save, DRAFT_SAVE_MS); }
    }

    function size(key) {
      if (!Object.prototype.hasOwnProperty.call(sizes, key)) { sizes[key] = byteLength(key) + byteLength(record.fields[key].v); }
      return sizes[key];
    }

    function live() {
      var count = 0;
      var bytes = 0;
      Object.keys(record.fields).forEach(function (key) {
        if (!record.fields[key].deleted) { count++; bytes += size(key); }
      });
      return { count: count, bytes: bytes };
    }

    function each(test) {
      var out = {};
      Object.keys(record.fields).forEach(function (key) {
        var entry = record.fields[key];
        if (test(key, entry)) { out[key] = { v: entry.v, rev: entry.rev, at: entry.at, deleted: entry.deleted }; }
      });
      return out;
    }

    function dropOldTombstones() {
      var tombs = Object.keys(record.fields).filter(function (key) { return record.fields[key].deleted; });
      if (tombs.length <= DRAFT_FIELDS) { return; }
      tombs.sort(function (a, b) { return record.fields[a].at - record.fields[b].at; });
      tombs.slice(0, tombs.length - DRAFT_FIELDS).forEach(function (key) { delete record.fields[key]; delete sizes[key]; });
    }

    function put(key, value, deleted) {
      var entry = record.fields[key];
      record.fields[key] = { v: value, rev: (entry ? entry.rev : 0) + 1, at: Date.now(), deleted: deleted };
      delete sizes[key];
      schedule();
    }

    return {
      get: function (key) {
        var entry = record.fields[key];
        return entry ? { v: entry.v, rev: entry.rev, at: entry.at, deleted: entry.deleted } : null;
      },
      set: function (key, value) {
        if (gone || typeof key !== "string" || !key || key.length > DRAFT_KEY_CHARS || typeof value !== "string") { return "refused"; }
        var entry = record.fields[key];
        if (entry && !entry.deleted && entry.v === value) { return "kept"; }
        var adding = byteLength(key) + byteLength(value);
        if (byteLength(value) > DRAFT_VALUE_BYTES) { return "full"; }
        var now = live();
        var current = entry && !entry.deleted ? size(key) : 0;
        if ((!entry || entry.deleted) && now.count >= DRAFT_FIELDS) { return "full"; }
        if (now.bytes - current + adding > DRAFT_TOTAL_BYTES) { return "full"; }
        put(key, value, false);
        return "kept";
      },
      clear: function (key) {
        var entry = record.fields[key];
        if (gone || !entry || entry.deleted) { return false; }
        put(key, "", true);
        dropOldTombstones();
        return true;
      },
      list: function () { return each(function () { return true; }); },
      values: function () {
        var out = {};
        Object.keys(record.fields).forEach(function (key) {
          if (!record.fields[key].deleted) { out[key] = record.fields[key].v; }
        });
        return out;
      },
      unacked: function () {
        return each(function (key, entry) { return entry.rev > (record.acked[key] || 0); });
      },
      ack: function (revs) {
        Object.keys(revs || {}).forEach(function (key) {
          if (typeof revs[key] === "number" && revs[key] > (record.acked[key] || 0)) { record.acked[key] = revs[key]; }
        });
        schedule();
      },
      markOpened: function () {
        Object.keys(record.fields).forEach(function (key) { record.opened[key] = record.fields[key].rev; });
        schedule();
      },
      kept: function () {
        return Object.keys(record.fields).some(function (key) {
          return !record.fields[key].deleted && record.fields[key].v !== "";
        });
      },
      unsent: function () {
        return Object.keys(record.fields).some(function (key) {
          var entry = record.fields[key];
          return !entry.deleted && entry.v !== "" && entry.rev > (record.opened[key] || 0);
        });
      },
      flush: function () {
        if (timer) { window.clearTimeout(timer); save(); }
      },
      wipe: function () {
        if (timer) { window.clearTimeout(timer); timer = 0; }
        gone = true;
        record = { fields: {}, acked: {}, opened: {} };
        sizes = {};
      }
    };
  }

  function wipeDrafts(reader) {
    var storage = draftStorage();
    if (!storage || !reader) { return; }
    try {
      for (var i = storage.length - 1; i >= 0; i--) {
        var key = storage.key(i);
        if (key && key.indexOf(DRAFT_PREFIX) === 0 && key.slice(-(reader.length + 1)) === ":" + reader) { storage.removeItem(key); }
      }
    } catch (e) { return; }
  }

  function newNonce() {
    var bytes = new Uint8Array(16);
    if (window.crypto && window.crypto.getRandomValues) {
      window.crypto.getRandomValues(bytes);
    } else {
      for (var i = 0; i < bytes.length; i++) { bytes[i] = Math.floor(Math.random() * 256); }
    }
    return Array.prototype.map.call(bytes, function (b) { return (b < 16 ? "0" : "") + b.toString(16); }).join("");
  }

  var draftReader = root.getAttribute("data-draft-reader") || "";
  var drafts = draftReader && frame ? draftStore(DRAFT_PREFIX + share + ":" + (root.getAttribute("data-draft-version") || "") + ":" +
    (root.getAttribute("data-draft-page") || "") + ":" + draftReader) : null;
  var draftStatus = document.getElementById("gr-draft");
  var draftNonce = drafts ? newNonce() : "";
  var draftState = "";
  var leaving = false;
  var warning = false;

  function warnOnLeave(event) {
    if (drafts) { drafts.flush(); }
    event.preventDefault();
    event.returnValue = "";
    return "";
  }

  function stopWarning() {
    if (warning) { window.removeEventListener("beforeunload", warnOnLeave); }
    warning = false;
  }

  function showDraft() {
    if (!drafts) { return; }
    if (draftStatus) { draftStatus.hidden = !drafts.kept(); }
    var unsent = !leaving && drafts.unsent();
    if (unsent && !warning) { window.addEventListener("beforeunload", warnOnLeave); warning = true; }
    if (!unsent) { stopWarning(); }
  }

  function toFrame(message) {
    if (frame && frame.contentWindow) { frame.contentWindow.postMessage(message, "*"); }
  }

  function draftMessage(data) {
    if (!drafts || leaving || typeof data.nonce !== "string" || data.nonce !== draftNonce) { return; }
    if (data.type === "draft-hello") {
      toFrame({ type: "draft-restore", nonce: draftNonce, fields: drafts.values() });
    } else if (data.type === "draft-set" && typeof data.key === "string" && typeof data.value === "string") {
      var state = drafts.set(data.key, data.value);
      if (state !== "refused" && state !== draftState) {
        draftState = state;
        toFrame({ type: "draft-state", nonce: draftNonce, state: state });
      }
    } else if (data.type === "draft-clear" && typeof data.key === "string") {
      drafts.clear(data.key);
    } else if (data.type === "respond-opened") {
      drafts.markOpened();
    } else {
      return;
    }
    showDraft();
  }

  function mayLeave() {
    if (leaving) { return true; }
    if (drafts && drafts.unsent() &&
        !window.confirm("You have not sent what you typed. It stays on this device, but nobody else sees it. Leave this page?")) {
      return false;
    }
    if (drafts) { drafts.flush(); }
    leaving = true;
    stopWarning();
    return true;
  }

  window.AgnesGuestDrafts = { mayLeave: mayLeave };

  if (drafts) {
    window.addEventListener("pagehide", function () { drafts.flush(); });
    showDraft();
  }

  root.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.hasAttribute || !form.hasAttribute("data-guest-signout")) { return; }
    if (drafts && drafts.unsent() &&
        !window.confirm("Signing out removes what you typed and have not sent from this device. Sign out?")) {
      event.preventDefault();
      return;
    }
    leaving = true;
    stopWarning();
    if (drafts) { drafts.wipe(); }
    wipeDrafts(form.getAttribute("data-draft-reader") || draftReader);
  });

  function sendConfig() {
    if (frame && frame.contentWindow) {
      var config = { type: "guest-config", link: !!passageUrl };
      if (drafts) { config.nonce = draftNonce; }
      frame.contentWindow.postMessage(config, "*");
    }
  }

  function newLoad() {
    if (drafts) { draftNonce = newNonce(); draftState = ""; }
    sendConfig();
  }

  if (frame) { frame.addEventListener("load", newLoad); }
  sendConfig();

  if (window.AgnesWhen && window.AgnesWhen.hydrate) { window.AgnesWhen.hydrate(root); }

  function toast(text) {
    if (!toastEl) { return; }
    offering = false;
    toastEl.textContent = text;
    toastEl.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { toastEl.hidden = true; }, 2200);
  }

  function copy(text, done) {
    var fallback = function () {
      var area = document.createElement("textarea");
      area.value = text;
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy"); toast(done); } catch (e) { toast("Copy failed. Copy it from the address bar."); }
      document.body.removeChild(area);
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { toast(done); }, fallback);
    } else {
      fallback();
    }
  }

  var offering = false;

  function closeOffer() {
    if (!offering || !toastEl) { return; }
    offering = false;
    toastEl.hidden = true;
    toastEl.textContent = "";
  }

  function offerLink(url) {
    if (!toastEl) { return; }
    window.clearTimeout(toastTimer);
    toastEl.textContent = "Your browser blocked the clipboard. Copy the link below.";
    var field = document.createElement("input");
    field.type = "text";
    field.readOnly = true;
    field.value = url;
    field.setAttribute("aria-label", "Link to the passage");
    var close = document.createElement("button");
    close.type = "button";
    close.textContent = "Close";
    close.addEventListener("click", closeOffer);
    toastEl.appendChild(field);
    toastEl.appendChild(close);
    toastEl.hidden = false;
    offering = true;
    field.focus();
    field.select();
  }

  function copyPassage(url) {
    var fallback = function () {
      var area = document.createElement("textarea");
      area.value = url;
      document.body.appendChild(area);
      area.select();
      var done = false;
      try { done = document.execCommand("copy"); } catch (e) { done = false; }
      document.body.removeChild(area);
      if (done) { toast("Link copied"); } else { offerLink(url); }
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(function () { toast("Link copied"); }, fallback);
    } else {
      fallback();
    }
  }

  function setMenu(open) {
    if (!menu || !menuButton) { return; }
    menu.hidden = !open;
    menuButton.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      var first = menu.querySelector("button:not(.gr-narrow), a, button");
      var visible = Array.prototype.filter.call(menu.children, function (el) { return el.offsetParent !== null; });
      (visible[0] || first || menuButton).focus();
    }
  }

  function setPanel(open) {
    if (!panel) { return; }
    panel.hidden = !open;
    Array.prototype.forEach.call(root.querySelectorAll('[data-gr="comments"][aria-expanded]'), function (b) {
      b.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  function present() {
    if (!frame || !frame.contentWindow) { return; }
    var start = function () {
      frame.focus();
      frame.contentWindow.postMessage({ type: "guest-present" }, "*");
    };
    if (frame.requestFullscreen) { frame.requestFullscreen().then(start, start); } else { start(); }
  }

  function aiText() {
    return "Read this document: " + title + "\n" + copyUrl + "\n\nHow to read it: " + window.location.origin +
      "/context\nAbout these links: " + window.location.origin + "/llms.txt";
  }

  root.addEventListener("click", function (event) {
    var target = event.target.closest("[data-gr]");
    if (!target) {
      if (menu && !menu.hidden && !event.target.closest(".gr-more")) { setMenu(false); }
      return;
    }
    var action = target.getAttribute("data-gr");
    if (action === "menu") { setMenu(menu.hidden); return; }
    setMenu(false);
    if (action === "present") { present(); }
    else if (action === "comments") { root.classList.remove("gr-show-contents"); setPanel(panel ? panel.hidden : false); }
    else if (action === "contents") { setPanel(false); root.classList.toggle("gr-show-contents"); }
    else if (action === "copy-link") { copy(copyUrl, "Link copied"); }
    else if (action === "copy-ai") { copy(aiText(), "Copied the link and instructions for your AI assistant"); }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") { return; }
    if (offering) { closeOffer(); return; }
    if (menu && !menu.hidden) { setMenu(false); if (menuButton) { menuButton.focus(); } }
    else if (panel && !panel.hidden) { setPanel(false); }
    else if (root.classList.contains("gr-show-contents")) { root.classList.remove("gr-show-contents"); }
  });

  document.addEventListener("fullscreenchange", function () {
    if (!document.fullscreenElement && frame && frame.contentWindow) {
      frame.contentWindow.postMessage({ type: "guest-present-stop" }, "*");
    }
  });

  window.addEventListener("message", function (event) {
    if (!frame || event.source !== frame.contentWindow) { return; }
    var data = event.data;
    if (!data || typeof data !== "object") { return; }
    if (data.type === "guest-present-ended" && document.fullscreenElement === frame && document.exitFullscreen) {
      document.exitFullscreen().catch(function () {});
      return;
    }
    if (data.type === "guest-ready") { newLoad(); return; }
    if (data.type === "draft-hello" || data.type === "draft-set" || data.type === "draft-clear" || data.type === "respond-opened") {
      draftMessage(data);
      return;
    }
    if (data.type === "guest-passage-link" && typeof data.fragment === "string") {
      var hash = passageHash(data.fragment);
      if (passageUrl && hash) { copyPassage(passageUrl + hash); }
      return;
    }
    if (data.type === "guest-open" && typeof data.path === "string") {
      var url;
      try { url = new URL(data.path, window.location.origin); } catch (e) { return; }
      var prefix = "/p/" + encodeURIComponent(share);
      var path = url.pathname;
      if (url.origin === window.location.origin &&
          (path === prefix || path.indexOf(prefix + "/pages/") === 0 || path.indexOf(prefix + "/v/") === 0) && mayLeave()) {
        window.location.assign(path + url.search);
      }
    }
  });
})();
