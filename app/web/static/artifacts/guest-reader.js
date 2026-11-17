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

  function sendConfig() {
    if (frame && frame.contentWindow) {
      frame.contentWindow.postMessage({ type: "guest-config", link: !!passageUrl }, "*");
    }
  }

  if (frame) { frame.addEventListener("load", sendConfig); }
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
    if (data.type === "guest-ready") { sendConfig(); return; }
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
          (path === prefix || path.indexOf(prefix + "/pages/") === 0 || path.indexOf(prefix + "/v/") === 0)) {
        window.location.assign(path + url.search);
      }
    }
  });
})();
