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

  var DRAFT_WORDS = {
    kept: "Answers kept on this device",
    full: "Answers not kept on this device: too much text",
    refused: "Answers not kept on this device: a field cannot be kept",
    quota: "Answers not kept on this device: the browser has no room left",
    blocked: "Answers not kept on this device: this browser does not allow it",
    account: "Answers kept on this device and for your account",
    unconfirmed: "Answers not confirmed as sent yet",
    sent: "Answers sent"
  };
  var RECEIPT_MS = 2000;
  var RECEIPT_WATCH_MS = 600000;
  var SYNC_MS = 15000;
  var LOAD_WAIT_MS = 4000;
  var KEEPALIVE_BYTES = 60000;
  var draftApi = window.AgnesDrafts || null;
  var draftReader = root.getAttribute("data-draft-reader") || "";
  var draftVersion = root.getAttribute("data-draft-version") || "";
  var draftPage = root.getAttribute("data-draft-page") || "";
  var draftLoad = root.getAttribute("data-draft-load") || "";
  var draftStatus = document.getElementById("gr-draft");
  var drafts = draftApi && draftReader && frame && /^[0-9a-f]{32}$/.test(draftLoad) ?
    draftApi.store(draftApi.PREFIX + share + ":" + draftVersion + ":" + draftPage + ":" + draftReader, draftReader, showDraft, refreshSent) : null;
  var draftPort = null;
  var draftDoc = "";
  var draftState = "";
  var draftBase = "";
  var leaving = false;
  var warning = false;
  var draftsUrl = drafts && typeof window.fetch === "function" ? "/p/" + encodeURIComponent(share) + "/drafts" : "";
  var rowUrl = draftsUrl && draftVersion ? draftRowUrl(draftVersion) : "";
  var serverState = rowUrl ? "loading" : "off";
  var syncing = false;
  var synced = false;
  var restoreWaiting = false;
  var restoredEarly = false;
  var serverLoaded = false;
  var receiptTimer = 0;
  var receiptsChecking = false;
  var receiptsOff = false;
  var receiptsAll = false;
  var sentClock = 0;

  function draftRowUrl(version) {
    return draftsUrl + "/" + encodeURIComponent(version) + "?page=" + encodeURIComponent(draftPage);
  }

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

  function toDocument(message) {
    if (draftPort) { draftPort.postMessage(message); }
  }

  function showDraft() {
    if (!drafts) { return; }
    var state = drafts.gone() ? "" : drafts.status();
    if (state === "pending") { state = draftBase; }
    draftBase = state;
    if (state === "kept" && drafts.allSent()) {
      drafts.dropPending();
      state = "sent";
    } else if (state === "kept" && drafts.pending().length) {
      state = "unconfirmed";
    }
    var text = DRAFT_WORDS[state] || "";
    if (state === "kept" && synced && !Object.keys(drafts.unacked()).length) { text = DRAFT_WORDS.account; }
    if (draftStatus && draftStatus.textContent !== text) {
      draftStatus.textContent = text;
      draftStatus.className = "gr-draft" + (text && state !== "kept" && state !== "sent" ? " gr-draft--warn" : "");
      draftStatus.setAttribute("data-state", text ? state : "");
    }
    if (state && state !== draftState && draftPort) {
      toDocument({ type: "draft-state", state: state });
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
    if (!drafts || leaving || drafts.gone() || data.load !== draftLoad || !sameDocument(data)) { return; }
    if (typeof data.doc !== "string" || !/^[0-9a-f]{32}$/.test(data.doc) || data.doc === draftDoc) { return; }
    if (typeof MessageChannel !== "function" || !frame.contentWindow) { return; }
    if (draftPort) {
      draftPort.onmessage = null;
      draftPort.close();
    }
    var channel = new MessageChannel();
    draftPort = channel.port1;
    draftPort.onmessage = portMessage;
    draftDoc = data.doc;
    frame.contentWindow.postMessage({ type: "draft-bind", doc: draftDoc }, "*", [channel.port2]);
    draftState = "";
    draftBase = "";
    if (serverState === "loading") { restoreWaiting = true; } else { restore(); }
    showDraft();
  }

  function portMessage(event) {
    var data = event && event.data;
    if (!drafts || leaving || drafts.gone() || !data || typeof data !== "object") { return; }
    if (data.type === "draft-set" && typeof data.key === "string" && typeof data.value === "string") {
      drafts.set(data.key, data.value);
    } else if (data.type === "draft-clear" && typeof data.key === "string") {
      drafts.clear(data.key);
    } else if (data.type === "draft-skip" && typeof data.key === "string") {
      drafts.skip(data.key, data.h);
    } else if (data.type === "respond-opened") {
      if (!drafts.pend(data.ref)) { return; }
      watchReceipts(0);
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

  function restore() {
    restoreWaiting = false;
    if (!serverLoaded) { restoredEarly = true; }
    if (drafts && !drafts.gone() && draftPort) {
      toDocument({ type: "draft-restore", fields: drafts.values() });
    }
  }

  function serverRefused() {
    serverState = "off";
    restoreWaiting = false;
    var elsewhere = document.getElementById("gr-elsewhere");
    if (elsewhere) { elsewhere.hidden = true; }
    if (drafts) { drafts.wipe(); }
    if (draftApi) { draftApi.wipe(draftReader); }
  }

  function serverStopped() {
    var waiting = restoreWaiting;
    serverState = "off";
    if (waiting) { restore(); }
  }

  function refusal(response) {
    if (response.status === 401) {
      serverStopped();
      return Promise.resolve(true);
    }
    if (response.status !== 403 && response.status !== 409) { return Promise.resolve(false); }
    return Promise.resolve().then(function () { return response.json(); }).then(function (body) {
      return body && typeof body.error === "string" ? body.error : "";
    }, function () { return ""; }).then(function (error) {
      if (response.status === 409 && error !== "reader_mismatch") {
        var failure = new Error("failed");
        failure.status = 409;
        throw failure;
      }
      if (error === "access_ended") { serverRefused(); } else { serverStopped(); }
      return true;
    });
  }

  function stopsSync(failure) {
    var status = failure && failure.status;
    return !!status && (status === 501 || (status !== 429 && status < 500));
  }

  function lateRestore(shown) {
    if (!shown || !draftPort) { return; }
    var fields = drafts.values();
    Object.keys(shown).forEach(function (key) { fields[key] = shown[key]; });
    toDocument({ type: "draft-restore-late", fields: fields });
  }

  function serverCall(method, url, body) {
    var init = { method: method, credentials: "same-origin",
      headers: { accept: "application/json", "x-agnes-draft-reader": draftReader } };
    if (body !== undefined) {
      init.headers["content-type"] = "application/json";
      init.body = body;
    }
    return window.fetch(url, init).then(function (response) {
      return refusal(response).then(function (refused) {
        if (refused) {
          var stop = new Error("refused");
          stop.refused = true;
          throw stop;
        }
        if (!response.ok) {
          var failure = new Error("failed");
          failure.status = response.status;
          throw failure;
        }
        return response.status === 204 ? null : response.json();
      });
    });
  }

  function receiptUrl(ref) {
    return "/p/" + encodeURIComponent(share) + "/receipts/" + encodeURIComponent(ref);
  }

  function visible() {
    return !document.visibilityState || document.visibilityState === "visible";
  }

  function stamp() {
    sentClock = Math.max(Date.now(), sentClock + 1);
    return sentClock;
  }

  function watchReceipts(wait, all) {
    if (all) { receiptsAll = true; }
    if (receiptTimer || receiptsOff || !rowUrl || !drafts || drafts.gone()) { return; }
    receiptTimer = window.setTimeout(checkReceipts, wait);
  }

  function freshRefs() {
    var now = Date.now();
    return drafts.pending().filter(function (item) { return now - item.at < RECEIPT_WATCH_MS; });
  }

  function nextReceiptCheck() {
    if (receiptsAll) {
      watchReceipts(0);
      return;
    }
    var fresh = freshRefs().length;
    if (fresh && visible()) { watchReceipts(RECEIPT_MS * fresh); }
  }

  function lookUp(ref) {
    return serverCall("GET", receiptUrl(ref)).then(function () { return ref; }, function (failure) {
      if ((failure && failure.refused) || (failure && failure.status === 501)) { receiptsOff = true; }
      return null;
    });
  }

  function refreshSent() {
    if (!rowUrl || leaving || !drafts || drafts.gone()) { return; }
    var issued = stamp();
    serverCall("GET", rowUrl).then(function (body) {
      if (drafts.gone() || leaving || !body || typeof body !== "object") { return; }
      if (drafts.known(body.sent || {}, issued, true)) { showDraft(); }
    }, function () {});
  }

  function confirmReceipts(found) {
    var issued = stamp();
    return serverCall("GET", rowUrl).then(function (body) {
      if (drafts.gone() || leaving || !body || typeof body !== "object") { return; }
      drafts.known(body.sent || {}, issued, true);
      found.forEach(function (ref) {
        drafts.settle(ref);
        toDocument({ type: "response-saved", ref: ref });
      });
      showDraft();
    }, function () {});
  }

  function checkReceipts() {
    receiptTimer = 0;
    if (receiptsChecking || receiptsOff || leaving || drafts.gone()) { return; }
    var all = receiptsAll;
    receiptsAll = false;
    var refs = (all ? drafts.pending() : freshRefs()).map(function (item) { return item.ref; });
    if (!refs.length) { return; }
    receiptsChecking = true;
    Promise.all(refs.map(lookUp)).then(function (results) {
      var found = results.filter(function (ref) { return !!ref; });
      if (!found.length || drafts.gone() || leaving) { return null; }
      return confirmReceipts(found);
    }).then(function () {
      receiptsChecking = false;
      if (!drafts.gone() && !leaving && !receiptsOff) { nextReceiptCheck(); }
    }, function () {
      receiptsChecking = false;
    });
  }

  function serverReady() {
    if (serverState !== "loading") { return; }
    serverState = "ready";
    if (restoreWaiting) { restore(); }
  }

  function loadServer() {
    window.setTimeout(serverReady, LOAD_WAIT_MS);
    var since = drafts.since();
    var issued = stamp();
    serverCall("GET", rowUrl).then(function (body) {
      if (body && body.fields && typeof body.fields === "object" && !drafts.gone()) {
        serverLoaded = true;
        var shown = drafts.load(body.fields, since);
        drafts.known(body.sent || {}, issued, false);
        synced = !drafts.gone();
        if (restoredEarly) { lateRestore(shown); }
      }
      serverReady();
      showDraft();
    }, function (failure) {
      if (stopsSync(failure)) { serverStopped(); } else { serverReady(); }
    });
  }

  function recheck(event) {
    if (!event || !event.persisted || serverState === "off" || drafts.gone()) { return; }
    var since = drafts.since();
    var issued = stamp();
    serverCall("GET", rowUrl).then(function (body) {
      if (body && body.fields && typeof body.fields === "object" && !drafts.gone()) {
        lateRestore(drafts.load(body.fields, since));
        drafts.known(body.sent || {}, issued, false);
        showDraft();
      }
    }, function () {});
  }

  function sync() {
    if (serverState !== "ready" || syncing || leaving || drafts.gone()) { return; }
    if (document.visibilityState && document.visibilityState !== "visible") { return; }
    var changes = drafts.unacked();
    if (!Object.keys(changes).length) { return; }
    syncing = true;
    serverCall("PUT", rowUrl, JSON.stringify({ fields: changes })).then(function (body) {
      syncing = false;
      if (!body || drafts.gone()) { return; }
      drafts.ack(body.acked || {}, changes);
      synced = true;
      showDraft();
    }, function (failure) {
      syncing = false;
      if (stopsSync(failure)) { serverState = "off"; }
    });
  }

  function sendOnLeave() {
    if (serverState !== "ready" || drafts.gone()) { return; }
    var changes = drafts.unacked();
    if (!Object.keys(changes).length) { return; }
    var body = JSON.stringify({ fields: changes });
    if (draftApi.byteLength(body) > KEEPALIVE_BYTES) { return; }
    try {
      window.fetch(rowUrl, {
        method: "PUT", keepalive: true, credentials: "same-origin",
        headers: { "content-type": "application/json", "x-agnes-draft-reader": draftReader }, body: body
      }).then(function (response) {
        return refusal(response).then(function (refused) {
          if (refused || !response.ok) { return null; }
          return response.json().then(function (answer) {
            if (answer && !drafts.gone()) { drafts.ack(answer.acked || {}, changes); }
          });
        });
      }).catch(function () {});
    } catch (e) { return; }
  }

  function otherVersionUrl(version) {
    var path = "/p/" + encodeURIComponent(share);
    if (draftPage) { path += "/pages/" + encodeURIComponent(draftPage); }
    return path + "/v/" + encodeURIComponent(version);
  }

  function showElsewhere(version) {
    var box = document.getElementById("gr-elsewhere");
    var text = document.getElementById("gr-elsewhere-text");
    var open = document.getElementById("gr-elsewhere-open");
    var discard = document.getElementById("gr-elsewhere-discard");
    if (!box || !text || !open || !discard) { return; }
    text.textContent = "You have unsent answers on Version " + version + ".";
    open.textContent = "Open Version " + version;
    open.setAttribute("href", otherVersionUrl(version));
    open.addEventListener("click", function (event) {
      if (!mayLeave()) { event.preventDefault(); }
    });
    discard.addEventListener("click", function () {
      if (!window.confirm("Discard your unsent answers on Version " + version + "? They are removed from this device and from your account.")) {
        return;
      }
      serverCall("DELETE", draftRowUrl(String(version))).then(function () {
        box.hidden = true;
        var place = null;
        try { place = window.localStorage; } catch (e) { place = null; }
        try {
          if (place) { place.removeItem(draftApi.PREFIX + share + ":" + version + ":" + draftPage + ":" + draftReader); }
        } catch (e) { place = null; }
      }, function () { toast("Your answers on Version " + version + " were not discarded. Try again."); });
    });
    box.hidden = false;
  }

  function loadElsewhere() {
    serverCall("GET", draftsUrl).then(function (body) {
      var items = body && Array.isArray(body.data) ? body.data : [];
      var other = items.filter(function (item) {
        return item && typeof item.version === "number" && (item.page || "") === draftPage &&
          String(item.version) !== draftVersion && item.fields > 0;
      })[0];
      if (other && !drafts.gone()) { showElsewhere(other.version); }
    }, function () {});
  }

  if (drafts) {
    window.addEventListener("pagehide", function () {
      drafts.flush();
      sendOnLeave();
    });
    if (rowUrl) {
      window.addEventListener("pageshow", recheck);
      loadServer();
      loadElsewhere();
      if (typeof window.setInterval === "function") { window.setInterval(sync, SYNC_MS); }
      window.addEventListener("focus", function () { watchReceipts(0, true); });
      if (typeof document.addEventListener === "function") {
        document.addEventListener("visibilitychange", function () { if (visible()) { watchReceipts(0, true); } });
      }
      if (drafts.pending().length) { watchReceipts(0, true); }
    }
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
      frame.contentWindow.postMessage(config, "*");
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
    if (data.type === "draft-hello") {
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
