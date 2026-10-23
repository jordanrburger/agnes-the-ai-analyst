(function (window) {
  "use strict";

  var MODES = ["off", "text", "pick", "region"];
  var DEFAULT_MODE = "text";
  var MODE_SETTLE_MS = 300;
  var TITLE_MAX = 120;
  var PNG_DATA_URL = "data:image/png;base64,";

  function cleanTitle(title) {
    var t = typeof title === "string" ? title.trim() : "";
    if (!t) return "";
    return t.length > TITLE_MAX ? t.slice(0, TITLE_MAX - 1) + "…" : t;
  }

  function configuredReaderOrigin() {
    return typeof document !== "undefined" && document.body ? document.body.dataset.artifactReaderOrigin || "" : "";
  }

  function httpUrl(url) {
    if (typeof url !== "string") return "";
    if (/^https:\/\//.test(url)) return url;
    var origin = configuredReaderOrigin();
    if (!origin || !/^http:\/\//.test(url)) return "";
    try { return new URL(url).origin === origin ? url : ""; } catch (_) { return ""; }
  }

  function shareIdFromUrl(url) {
    var u = httpUrl(url);
    if (!u) return "";
    var m = /^https?:\/\/[^/]+\/p\/([A-Za-z0-9_-]{1,128})\/?$/.exec(u);
    return m ? m[1] : "";
  }

  function targetFrom(item) {
    if (!item || typeof item !== "object") return null;
    var url = httpUrl(item.url);
    var version = item.version;
    if (!url || !Number.isInteger(version) || version < 1) return null;
    var share = typeof item.share_id === "string" && item.share_id ? item.share_id : shareIdFromUrl(url);
    var ref = share || (typeof item.ref === "string" ? item.ref : "") || (typeof item.artifact_id === "string" ? item.artifact_id : "");
    if (!ref) return null;
    return { ref: ref, version: version, title: cleanTitle(item.title), url: url.replace(/\/+$/, "") };
  }

  function sameTarget(a, b) {
    return !!a && !!b && a.ref === b.ref && a.version === b.version;
  }

  function mintErrorCopy(status, code) {
    if (code === "artifact_chat_disabled") return "Chat about artifacts is turned off on this instance, so the document cannot be shown here.";
    if (code === "version_not_found") return "That version of the artifact is no longer available.";
    if (code === "artifacts_disabled") return "Artifacts are not available on this instance.";
    if (code === "embed_codes_interactive_only") return "The document can be shown here only in your own signed-in browser session.";
    if (status === 404 || code === "artifact_not_found") return "You cannot open this artifact with your access.";
    if (status === 409) return "The document cannot be shown here right now.";
    return "The document could not be opened (" + (code || "HTTP " + status) + "). Try again, or reload the page.";
  }

  var REFUSAL_CLAUSE = {
    artifact_not_found: "you no longer have access to the artifact",
    artifact_chat_disabled: "chat about this artifact was turned off",
    companion_pin_changed: "the agent pinned to the artifact changed",
    companion_agent_gone: "the agent pinned to the artifact was deleted",
    companion_persona_changed: "the instructions for the artifact's chat changed",
    companion_version_unavailable: "the version it was about is no longer available",
    companion_sender_mismatch: "only the person who started it can continue it",
  };

  var SELECTION_REFUSAL = {
    artifact_not_found: "You cannot use a selection from that artifact with your access, so it was not sent.",
    artifact_chat_disabled: "Chat about artifacts is turned off, so the selection was not sent.",
    selection_version_unavailable: "That version of the artifact is no longer available, so the selection was not sent.",
    selection_sender_not_owner: "Only the person who started this conversation can send a selection in it.",
  };

  function selectionRefusalCopy(reason) {
    return Object.prototype.hasOwnProperty.call(SELECTION_REFUSAL, reason) ? SELECTION_REFUSAL[reason] : "The selection could not be sent.";
  }

  function isSelectionRefusal(reason) {
    var r = String(reason || "");
    return r.indexOf("selection_") === 0 || Object.prototype.hasOwnProperty.call(SELECTION_REFUSAL, r);
  }

  function refusalCopy(reason, title) {
    var t = cleanTitle(title);
    var about = t ? "about “" + t + "” " : "about this artifact ";
    var clause = Object.prototype.hasOwnProperty.call(REFUSAL_CLAUSE, reason) ? REFUSAL_CLAUSE[reason] : "it can no longer continue";
    return "This conversation " + about + "was closed because " + clause + ". Start a new conversation to go on.";
  }

  function isLocalUrl(value, pageOrigin) {
    var v = String(value || "").trim();
    if (!v) return true;
    if (/^data:/i.test(v)) return true;
    if (/^\/(?!\/)/.test(v)) return true;
    if (/^[a-z][a-z0-9+.-]*:/i.test(v) || /^\/\//.test(v)) {
      try { return new URL(v).origin === pageOrigin; } catch (_) { return false; }
    }
    return true;
  }

  var LOADING_ATTRS = ["src", "href", "xlink:href", "poster", "background", "srcset", "data"];
  var LOADING_TAGS = ["img", "image", "video", "audio", "source", "track", "input", "picture", "use", "feimage"];

  function neutraliseRemoteImages(root, pageOrigin) {
    if (!root || typeof root.querySelectorAll !== "function") return 0;
    var origin = pageOrigin || (window.location && window.location.origin) || "";
    var doc = root.ownerDocument || window.document;
    var changed = 0;
    var all = Array.prototype.slice.call(root.querySelectorAll("*"));
    all.forEach(function (el) {
      var tag = String(el.tagName || "").toLowerCase();
      if (tag === "img") {
        var src = el.getAttribute("src") || "";
        if (isLocalUrl(src, origin) && !el.getAttribute("srcset")) return;
        var alt = (el.getAttribute("alt") || "").trim();
        var link = doc.createElement("a");
        var safe = window.AgnesMarkdown && typeof window.AgnesMarkdown.isSafeUrl === "function" ? window.AgnesMarkdown.isSafeUrl(src) : /^https?:/i.test(src);
        if (src && safe) {
          link.setAttribute("href", src);
          link.setAttribute("target", "_blank");
          link.setAttribute("rel", "noopener noreferrer");
        }
        link.className = "msg-image-link";
        link.textContent = "[image" + (alt ? ": " + alt : "") + "] (" + src + ")";
        el.parentNode.replaceChild(link, el);
        changed++;
        return;
      }
      for (var i = 0; i < LOADING_ATTRS.length; i++) {
        var name = LOADING_ATTRS[i];
        if (!el.hasAttribute || !el.hasAttribute(name)) continue;
        if (name === "href" && LOADING_TAGS.indexOf(tag) < 0) continue;
        if (name === "data" && tag !== "object") continue;
        if (name === "srcset" || name === "background" || !isLocalUrl(el.getAttribute(name), origin)) {
          el.removeAttribute(name);
          changed++;
        }
      }
    });
    return changed;
  }

  function create(opts) {
    var o = opts || {};
    var readerOrigin = o.readerOrigin || "";
    var brand = o.brand || "Agnes";
    var doFetch = typeof o.fetch === "function" ? o.fetch : function (url, init) { return window.fetch(url, init); };
    var onChange = typeof o.onChange === "function" ? o.onChange : function () {};
    var chipEls = o.chip || {};
    var frame = o.frame || null;
    var current = null;
    var loaded = false;
    var generation = 0;
    var chipExpanded = false;

    var now = typeof o.now === "function" ? o.now : function () { return Date.now(); };
    var modeChangedAt = -Infinity;

    function probe() {
      if (typeof o.readerActing === "function") return o.readerActing();
      var nav = typeof navigator !== "undefined" ? navigator : null;
      if (!frame || typeof document === "undefined" || document.activeElement !== frame) return false;
      if (!nav || !nav.userActivation || typeof nav.userActivation.isActive !== "boolean") return true;
      return nav.userActivation.isActive;
    }

    var panel = window.ArtifactSelectionPanel.create({ mode: DEFAULT_MODE, readerActing: probe });

    function notify(what) { try { onChange(what); } catch (_) { return; } }

    function setStatus(text) {
      if (!o.status) return;
      o.status.textContent = text || "";
      o.status.hidden = !text;
    }

    function hardenFrame(el) {
      el.setAttribute("sandbox", "allow-scripts");
      el.setAttribute("referrerpolicy", "no-referrer");
      if (!el.getAttribute("title")) el.setAttribute("title", "Docked artifact");
      return el;
    }

    function freshFrame() {
      if (!frame) return null;
      var next = frame.cloneNode(false);
      next.removeAttribute("src");
      hardenFrame(next);
      if (frame.parentNode) frame.parentNode.replaceChild(next, frame);
      frame = next;
      return frame;
    }

    function syncModeBox() {
      if (!o.modeBox) return;
      var inputs = o.modeBox.querySelectorAll ? o.modeBox.querySelectorAll("input[type=radio]") : [];
      Array.prototype.forEach.call(inputs, function (input) { input.checked = input.value === panel.mode(); });
    }

    function renderChip() {
      var box = chipEls.box;
      if (!box) return;
      var staged = panel.staged();
      var d = panel.describe();
      if (chipEls.text) chipEls.text.textContent = staged ? d.text : "";
      if (chipEls.label) chipEls.label.textContent = staged ? d.label : "";
      var cut = !!staged && d.truncated === true;
      if (chipEls.more) {
        chipEls.more.hidden = !cut;
        chipEls.more.textContent = chipExpanded ? "Show less" : "Show all";
        chipEls.more.setAttribute("aria-expanded", chipExpanded && cut ? "true" : "false");
      }
      if (chipEls.full) {
        chipEls.full.textContent = cut ? d.full : "";
        chipEls.full.hidden = !(cut && chipExpanded);
      }
      renderThumbnails(staged ? d.images || [] : []);
      box.hidden = !staged;
    }

    function renderThumbnails(urls) {
      var holder = chipEls.images;
      if (!holder) return;
      var thumbs = [];
      for (var i = 0; i < urls.length; i++) {
        if (typeof urls[i] !== "string" || urls[i].indexOf(PNG_DATA_URL) !== 0) continue;
        var img = document.createElement("img");
        img.className = "cloud-chat-artifact-selection-thumb";
        img.setAttribute("alt", "Chart image " + (thumbs.length + 1) + " sent with your question");
        img.setAttribute("src", urls[i]);
        thumbs.push(img);
      }
      holder.replaceChildren.apply(holder, thumbs);
      holder.hidden = !thumbs.length;
    }

    function clearStaged() {
      panel.clear();
      chipExpanded = false;
      renderChip();
      notify("cleared");
    }

    function sendMode() {
      if (!frame || !frame.contentWindow) return;
      frame.contentWindow.postMessage({ type: "ask-mode", mode: panel.mode() }, "*");
    }

    function onMessage(event) {
      if (!frame || !current || event.source !== frame.contentWindow) return;
      if (event.origin !== "null" && event.origin !== readerOrigin) return;
      var data = event.data;
      if (!data || typeof data !== "object") return;
      if (data.type === "agnes-artifact-embed-gate") {
        loaded = false;
        setStatus(data.reason === "password"
          ? "This artifact is password-protected. Open it once on the reader host to unlock it, then show it here again."
          : data.reason === "unavailable"
            ? "This version's preview isn't available. Open the artifact to see it."
            : "Open the artifact once on the reader host to sign in there, then show it here again.");
        return;
      }
      if (data.type === "ask-ready") { sendMode(); return; }
      if (data.type === "open-numbers") {
        var resultId = typeof data.result === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(data.result) ? data.result : "";
        var numbersUrl = current.url + "/numbers" + (resultId ? "?result=" + encodeURIComponent(resultId) : "");
        if (onReaderHost(current.url)) { window.open(numbersUrl, "_blank", "noopener"); }
        return;
      }
      if (data.type === "ask-select" || data.type === "ask-pick" || data.type === "ask-region" || data.type === "ask-capture-start") {
        if (now() - modeChangedAt < MODE_SETTLE_MS) return;
        if (panel.accept(data)) {
          chipExpanded = false;
          renderChip();
          notify("staged");
        }
      }
    }

    function frameUrl(target, code) {
      return target.url + "/v/" + encodeURIComponent(String(target.version)) +
        "/embed?c=" + encodeURIComponent(code) + "&ask=1";
    }

    function onReaderHost(url) {
      if (!readerOrigin) return false;
      try { return new URL(url).origin === readerOrigin; } catch (_) { return false; }
    }

    function show(target) {
      var gen = ++generation;
      var t = target && typeof target === "object" ? target : null;
      current = t;
      loaded = false;
      freshFrame();
      panel.setMode(DEFAULT_MODE);
      syncModeBox();
      clearStaged();
      if (o.title) o.title.textContent = t ? (t.title || "Untitled artifact") + " · v" + t.version : "";
      notify("target");
      if (!t) { setStatus(""); return Promise.resolve(false); }
      if (!onReaderHost(t.url)) {
        setStatus("This instance has no reader host for this artifact, so it cannot be shown here.");
        notify("error");
        return Promise.resolve(false);
      }
      setStatus("Opening the document…");
      return Promise.resolve()
        .then(function () {
          return doFetch("/api/artifacts/" + encodeURIComponent(t.ref) + "/embed-codes", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify({ versions: [t.version], purpose: "ask" }),
          });
        })
        .then(function (res) {
          if (gen !== generation) return false;
          return Promise.resolve(res.json ? res.json().catch(function () { return null; }) : null).then(function (body) {
            if (gen !== generation) return false;
            if (!res.ok) {
              var detail = body && body.detail;
              var code = (detail && typeof detail === "object" && (detail.error || detail.kind)) || (body && body.error) || "";
              setStatus(mintErrorCopy(res.status, String(code || "")));
              notify("error");
              return false;
            }
            var code_ = body && body.codes && body.codes[String(t.version)];
            if (typeof code_ !== "string" || !code_) {
              setStatus("The document could not be opened. Try again, or reload the page.");
              notify("error");
              return false;
            }
            setStatus("");
            hardenFrame(frame);
            frame.hidden = false;
            frame.setAttribute("src", frameUrl(t, code_));
            loaded = true;
            return true;
          });
        }, function () {
          if (gen !== generation) return false;
          setStatus("Could not reach " + brand + " to open the document. Try again.");
          notify("error");
          return false;
        });
    }

    function payload() {
      var p = panel.payload();
      if (!p || !current) return undefined;
      p.target = { artifact: current.ref, version: current.version };
      return p;
    }

    function canRestore(entry) {
      if (!entry || !entry.staged || !entry.wire || !current) return false;
      var tgt = entry.wire.target || {};
      return loaded && tgt.artifact === current.ref && tgt.version === current.version && !panel.staged();
    }

    function hide() {
      generation++;
      current = null;
      loaded = false;
      freshFrame();
      if (frame) frame.hidden = true;
      panel.setMode(DEFAULT_MODE);
      syncModeBox();
      clearStaged();
      setStatus("");
      if (o.title) o.title.textContent = "";
      notify("target");
    }

    if (o.modeBox && o.modeBox.addEventListener) {
      o.modeBox.addEventListener("change", function (e) {
        var t = e.target;
        if (!t || t.type !== "radio") return;
        panel.setMode(MODES.indexOf(t.value) >= 0 ? t.value : "off");
        modeChangedAt = now();
        sendMode();
        notify("mode");
      });
    }
    if (chipEls.clear && chipEls.clear.addEventListener) chipEls.clear.addEventListener("click", clearStaged);
    if (chipEls.more && chipEls.more.addEventListener) {
      chipEls.more.addEventListener("click", function () { chipExpanded = !chipExpanded; renderChip(); });
    }
    if (frame) hardenFrame(frame);
    if (o.listen !== false && window.addEventListener) window.addEventListener("message", onMessage);

    return {
      show: show,
      hide: hide,
      target: function () { return current; },
      frame: function () { return frame; },
      mode: function () { return panel.mode(); },
      handleMessage: onMessage,
      staged: function () { return panel.staged(); },
      clear: clearStaged,
      canRestore: canRestore,
      restore: function (entry) {
        if (!canRestore(entry)) return false;
        panel.stage(entry.staged);
        chipExpanded = false;
        renderChip();
        notify("staged");
        return true;
      },
      payload: payload,
      take: function () {
        var staged = panel.staged();
        var wire = payload();
        if (!staged || !wire) return null;
        clearStaged();
        return { staged: staged, wire: wire };
      },
      describe: function (sel) { return panel.describe(sel); },
    };
  }

  window.ArtifactDock = {
    create: create,
    targetFrom: targetFrom,
    sameTarget: sameTarget,
    shareIdFromUrl: shareIdFromUrl,
    mintErrorCopy: mintErrorCopy,
    refusalCopy: refusalCopy,
    selectionRefusalCopy: selectionRefusalCopy,
    isSelectionRefusal: isSelectionRefusal,
    neutraliseRemoteImages: neutraliseRemoteImages,
    DEFAULT_MODE: DEFAULT_MODE,
  };
})(window);
