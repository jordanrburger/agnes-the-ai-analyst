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

  if (window.AgnesWhen && window.AgnesWhen.hydrate) { window.AgnesWhen.hydrate(root); }

  function toast(text) {
    if (!toastEl) { return; }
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
    var start = function () { frame.contentWindow.postMessage({ type: "guest-present" }, "*"); };
    if (frame.requestFullscreen) { frame.requestFullscreen().then(start, start); } else { start(); }
  }

  function aiText() {
    var base = copyUrl.split("?")[0].split("#")[0];
    return "Read this document: " + title + "\n" + copyUrl + "\n\nPlain text for assistants: " + base +
      "/context\nHow to read Agnes documents: " + window.location.origin + "/llms.txt";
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
    else if (action === "comments") { setPanel(panel ? panel.hidden : false); }
    else if (action === "copy-link") { copy(copyUrl, "Link copied"); }
    else if (action === "copy-ai") { copy(aiText(), "Copied with reading instructions"); }
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") { return; }
    if (menu && !menu.hidden) { setMenu(false); if (menuButton) { menuButton.focus(); } }
    else if (panel && !panel.hidden) { setPanel(false); }
  });

  window.addEventListener("message", function (event) {
    if (!frame || event.source !== frame.contentWindow) { return; }
    var data = event.data;
    if (!data || typeof data !== "object") { return; }
    if (data.type === "guest-open" && typeof data.path === "string") {
      var prefix = "/p/" + encodeURIComponent(share);
      if (data.path === prefix || data.path.indexOf(prefix + "/pages/") === 0 || data.path.indexOf(prefix + "/v/") === 0) {
        window.location.assign(data.path);
      }
    }
  });
})();
