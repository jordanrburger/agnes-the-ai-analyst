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

  function newNonce() {
    var bytes = new Uint8Array(16);
    if (window.crypto && window.crypto.getRandomValues) {
      window.crypto.getRandomValues(bytes);
    } else {
      for (var i = 0; i < bytes.length; i++) { bytes[i] = Math.floor(Math.random() * 256); }
    }
    return Array.prototype.map.call(bytes, function (b) { return (b < 16 ? "0" : "") + b.toString(16); }).join("");
  }

  var DRAFT_WORDS = {
    kept: "Answers kept on this device",
    full: "Answers not kept on this device: too much text",
    refused: "Answers not kept on this device: a field cannot be kept",
    quota: "Answers not kept on this device: the browser has no room left",
    blocked: "Answers not kept on this device: this browser does not allow it"
  };
  var draftApi = window.AgnesDrafts || null;
  var draftReader = root.getAttribute("data-draft-reader") || "";
  var draftVersion = root.getAttribute("data-draft-version") || "";
  var draftPage = root.getAttribute("data-draft-page") || "";
  var draftStatus = document.getElementById("gr-draft");
  var drafts = draftApi && draftReader && frame ?
    draftApi.store(draftApi.PREFIX + share + ":" + draftVersion + ":" + draftPage + ":" + draftReader, draftReader, showDraft) : null;
  var draftNonce = drafts ? newNonce() : "";
  var boundNonce = "";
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

  function toFrame(message) {
    if (frame && frame.contentWindow) { frame.contentWindow.postMessage(message, "*"); }
  }

  function showDraft() {
    if (!drafts) { return; }
    var state = drafts.gone() ? "" : drafts.status();
    if (state === "pending") { state = draftState; }
    var text = DRAFT_WORDS[state] || "";
    if (draftStatus && draftStatus.textContent !== text) {
      draftStatus.textContent = text;
      draftStatus.className = "gr-draft" + (text && state !== "kept" ? " gr-draft--warn" : "");
      draftStatus.setAttribute("data-state", text ? state : "");
    }
    if (state && state !== draftState && boundNonce && boundNonce === draftNonce) {
      toFrame({ type: "draft-state", nonce: draftNonce, state: state });
    }
    draftState = state;
    var unsent = !leaving && !drafts.gone() && drafts.unsent();
    if (unsent && !warning) { window.addEventListener("beforeunload", warnOnLeave); warning = true; }
    if (!unsent) { stopWarning(); }
  }

  function sameDocument(data) {
    return data.share === share && data.version === draftVersion && (data.page || "") === draftPage;
  }

  function draftMessage(data) {
    if (!drafts || !draftNonce || leaving || drafts.gone() || typeof data.nonce !== "string" || data.nonce !== draftNonce) { return; }
    if (data.type === "draft-hello") {
      if (!sameDocument(data)) { return; }
      boundNonce = draftNonce;
      toFrame({ type: "draft-restore", nonce: draftNonce, fields: drafts.values() });
      draftState = "";
    } else if (boundNonce !== draftNonce) {
      return;
    } else if (data.type === "draft-set" && typeof data.key === "string" && typeof data.value === "string") {
      drafts.set(data.key, data.value);
    } else if (data.type === "draft-clear" && typeof data.key === "string") {
      drafts.clear(data.key);
    } else if (data.type === "draft-skip" && typeof data.key === "string") {
      drafts.skip(data.key);
    } else if (data.type === "respond-opened") {
      drafts.markOpened(data.keys);
    } else {
      return;
    }
    showDraft();
  }

  function mayLeave() {
    if (leaving) { return true; }
    if (drafts) { drafts.flush(); }
    if (drafts && !drafts.gone() && drafts.unsent() &&
        !window.confirm(drafts.status() === "kept" ? draftApi.PROMPTS.kept : draftApi.PROMPTS.unkept)) {
      return false;
    }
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
    var reader = form.getAttribute("data-draft-reader") || draftReader;
    if (!draftApi || !reader) { return; }
    if (drafts) { drafts.flush(); }
    if (!draftApi.confirmSignOut(reader, drafts && !drafts.gone() ? drafts : null)) {
      event.preventDefault();
      return;
    }
    leaving = true;
    stopWarning();
    if (drafts) { drafts.wipe(); }
    draftApi.wipe(reader);
  });

  function sendConfig() {
    if (frame && frame.contentWindow) {
      var config = { type: "guest-config", link: !!passageUrl };
      if (drafts && draftNonce) { config.nonce = draftNonce; }
      frame.contentWindow.postMessage(config, "*");
    }
  }

  var frameLoads = 0;

  function newLoad() {
    if (drafts) { draftNonce = frameLoads > 1 ? "" : newNonce(); }
    sendConfig();
  }

  if (frame) {
    frame.addEventListener("load", function () {
      frameLoads += 1;
      newLoad();
    });
  }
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
    if (data.type === "guest-ready") {
      if (frameLoads > 0) { frameLoads += 1; }
      newLoad();
      return;
    }
    if (data.type === "draft-hello" || data.type === "draft-set" || data.type === "draft-clear" ||
        data.type === "draft-skip" || data.type === "respond-opened") {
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
