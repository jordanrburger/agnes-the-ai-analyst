/* =====================================================================
 * artifact_dock.js — the artifact docked beside a /chat conversation
 * (#2983, the unified Ask Agnes / Discuss conversation).
 *
 * The frame half of the Ask Agnes page (`artifact_ask.js`), extracted for
 * the full chat. That page keeps its own copy until its chat half is
 * retired; the two follow the same rules, and the selection itself lives in
 * the one shared module (`artifact_selection_panel.js`), used unchanged.
 *
 *  1. THE FRAME. One artifact version at a time, shown through the reader
 *     host's ask-mode embed with a one-time code minted per load
 *     (`POST /api/artifacts/{ref}/embed-codes`, purpose "ask", exactly one
 *     version; single-use, 120 s). The mint is authoritative: a 404 (not
 *     readable, not live) or a 409 (the instance switch is off) is shown as
 *     a sentence and nothing is framed. The frame is `sandbox="allow-scripts"`
 *     with no `allow-same-origin` and `referrerpolicy="no-referrer"`, and
 *     only a URL on the reader host's origin is ever framed.
 *
 *  2. THE MESSAGES. The author's document has an opaque origin and reaches
 *     this page only by `postMessage`. A message counts only when
 *     `event.source` is the CURRENT frame's window and `event.origin` is
 *     "null" (the sandboxed frame) or the reader host's origin. Showing
 *     another artifact REPLACES the iframe element, so a message still in
 *     flight from the previous document names a window that is no longer
 *     ours and is dropped; it also resets the mode and clears the staged
 *     chip, so a selection can never ride with a question about a
 *     different document than the one it came from. Mode, validation,
 *     caps, the capture ids and the user-activation gate are the panel's.
 *
 *  3. THE CHIP. A staged selection is shown above the composer as text only
 *     (`textContent`), with the full text behind "Show all" when the
 *     excerpt cut it — what rides with the question is on screen before
 *     Send. `payload()` is what the `user_msg` frame carries as
 *     `selection`: the panel's payload plus `target: {artifact, version}`,
 *     the reference the frame was minted with and its version, which the
 *     server re-checks as the sender (`app/chat/artifact_selection.py`).
 *
 * Also here, because the chat page needs them for artifact conversations:
 * `neutraliseRemoteImages` (an assistant answer's remote image becomes a
 * link and never loads — the Ask page had a CSP for that, /chat has none)
 * and `refusalCopy` (a closed artifact conversation, in the full chat's
 * words rather than the Ask Agnes page's).
 *
 * Classic script (no module syntax): chat.js (a module) reads
 * `window.ArtifactDock` after this ran.
 * ===================================================================== */

(function (window) {
  "use strict";

  var MODES = ["off", "text", "pick", "region"];
  var DEFAULT_MODE = "text";
  var TITLE_MAX = 120;

  function cleanTitle(title) {
    var t = typeof title === "string" ? title.trim() : "";
    if (!t) return "";
    return t.length > TITLE_MAX ? t.slice(0, TITLE_MAX - 1) + "…" : t;
  }

  function httpUrl(url) {
    return typeof url === "string" && /^https:\/\//.test(url) ? url : "";
  }

  /* The share id at the end of a reader URL (`https://<host>/p/<share>`),
     or "". */
  function shareIdFromUrl(url) {
    var u = httpUrl(url);
    if (!u) return "";
    var m = /^https:\/\/[^/]+\/p\/([A-Za-z0-9_-]{1,128})\/?$/.exec(u);
    return m ? m[1] : "";
  }

  /* A dock target — `{ref, version, title, url}` — from anything that names
     an artifact: the conversation's subject, a strip row, a staged "+ →
     Artifact" chip. The reference is the share id when there is one (it
     mints for a grant holder and for a public-link reader alike, and a
     rotated link cuts both off), else the ref the item carries. Null when
     there is nothing that can be framed: no reader URL or no version. */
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

  /* What a failed mint says, keyed by the server's error code. */
  function mintErrorCopy(status, code) {
    if (code === "artifact_chat_disabled") return "Chat about artifacts is turned off on this instance, so the document cannot be shown here.";
    if (code === "version_not_found") return "That version of the artifact is no longer available.";
    if (code === "artifacts_disabled") return "Artifacts are not available on this instance.";
    if (code === "embed_codes_interactive_only") return "The document can be shown here only in your own signed-in browser session.";
    if (status === 404 || code === "artifact_not_found") return "You cannot open this artifact with your access.";
    if (status === 409) return "The document cannot be shown here right now.";
    return "The document could not be opened (" + (code || "HTTP " + status) + "). Try again, or reload the page.";
  }

  /* Why an artifact conversation was closed — the server's refusal reason
     (the companion's vocabulary, shared with bound Discuss conversations),
     in the full chat's words. Never names the Ask Agnes page. */
  var REFUSAL_CLAUSE = {
    artifact_not_found: "you no longer have access to the artifact",
    artifact_chat_disabled: "chat about this artifact was turned off",
    companion_pin_changed: "the agent pinned to the artifact changed",
    companion_agent_gone: "the agent pinned to the artifact was deleted",
    companion_persona_changed: "the instructions for the artifact's chat changed",
    companion_version_unavailable: "the version it was about is no longer available",
    companion_sender_mismatch: "only the person who started it can continue it",
  };

  function refusalCopy(reason, title) {
    var t = cleanTitle(title);
    var about = t ? "about “" + t + "” " : "about this artifact ";
    var clause = Object.prototype.hasOwnProperty.call(REFUSAL_CLAUSE, reason) ? REFUSAL_CLAUSE[reason] : "it can no longer continue";
    return "This conversation " + about + "was closed because " + clause + ". Start a new conversation to go on.";
  }

  /* ---- output channel: remote images never load ----------------------- */

  /* True for a URL that stays on this page's origin or is inline data — the
     same set the Ask page's `img-src 'self' data:` allowed. */
  function isLocalUrl(value, pageOrigin) {
    var v = String(value || "").trim();
    if (!v) return true;
    if (/^data:/i.test(v)) return true;
    if (/^\/(?!\/)/.test(v)) return true;
    if (/^[a-z][a-z0-9+.-]*:/i.test(v) || /^\/\//.test(v)) {
      try { return new URL(v).origin === pageOrigin; } catch (_) { return false; }
    }
    // Relative ("img.png", "./x") resolves against this page.
    return true;
  }

  var LOADING_ATTRS = ["src", "href", "xlink:href", "poster", "background", "srcset", "data"];
  var LOADING_TAGS = ["img", "image", "video", "audio", "source", "track", "input", "picture", "use", "feimage"];

  /* Walk a sanitized fragment (the inert <template> content
     `AgnesMarkdown.render` hands its decorator) and make sure nothing in it
     fetches from another origin once it is inserted: an <img> becomes a
     link that shows where it points; any other element that would load
     (`<video poster>`, SVG `<image href>`, a legacy `background=`) loses the
     attribute. An answer in an artifact conversation can carry author text
     the model repeated, and an image URL is a way to send data out without
     a click. */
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

  /* ---- the dock ---------------------------------------------------------- */

  /* `opts`:
       frame      — the <iframe> the template carries (its attributes are
                    re-asserted here); replaced on every switch
       status     — the status line
       title      — where the docked artifact's title goes
       modeBox    — the fieldset with the Off / Text / Pick / Region radios
       chip       — {box, label, text, more, full, clear}: the staged chip
       readerOrigin, brand
       fetch      — defaults to window.fetch
       readerActing — the user-activation probe (default: navigator)
       onChange(what) — "target" | "staged" | "cleared" | "mode" | "error" */
  function create(opts) {
    var o = opts || {};
    var readerOrigin = o.readerOrigin || "";
    var brand = o.brand || "Agnes";
    var doFetch = typeof o.fetch === "function" ? o.fetch : function (url, init) { return window.fetch(url, init); };
    var onChange = typeof o.onChange === "function" ? o.onChange : function () {};
    var chipEls = o.chip || {};
    var frame = o.frame || null;
    var current = null;
    var generation = 0;
    var chipExpanded = false;

    function probe() {
      if (typeof o.readerActing === "function") return o.readerActing();
      var nav = typeof navigator !== "undefined" ? navigator : null;
      if (!nav || !nav.userActivation || typeof nav.userActivation.isActive !== "boolean") return null;
      return nav.userActivation.isActive;
    }

    var panel = window.ArtifactSelectionPanel.create({ mode: DEFAULT_MODE, readerActing: probe });

    function notify(what) { try { onChange(what); } catch (_) { /* the page's handler is its own */ } }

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

    /* A NEW iframe element: a message from the previous document's window
       can no longer match `event.source`. */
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
      var cut = !!staged && d.full.length > 0 && d.text.indexOf(d.full) !== 0;
      if (chipEls.more) {
        chipEls.more.hidden = !cut;
        chipEls.more.textContent = chipExpanded ? "Show less" : "Show all";
        chipEls.more.setAttribute("aria-expanded", chipExpanded && cut ? "true" : "false");
      }
      if (chipEls.full) {
        chipEls.full.textContent = cut ? d.full : "";
        chipEls.full.hidden = !(cut && chipExpanded);
      }
      box.hidden = !staged;
    }

    function clearStaged() {
      panel.clear();
      chipExpanded = false;
      renderChip();
      notify("cleared");
    }

    function sendMode() {
      if (!frame || !frame.contentWindow) return;
      /* "*" on purpose: the sandboxed frame's origin is null and nothing
         else can address it; the message carries only the mode. */
      frame.contentWindow.postMessage({ type: "ask-mode", mode: panel.mode() }, "*");
    }

    function onMessage(event) {
      if (!frame || !current || event.source !== frame.contentWindow) return;
      if (event.origin !== "null" && event.origin !== readerOrigin) return;
      var data = event.data;
      if (!data || typeof data !== "object") return;
      if (data.type === "agnes-artifact-embed-gate") {
        setStatus(data.reason === "password"
          ? "This artifact is password-protected. Open it once on the reader host to unlock it, then show it here again."
          : "Open the artifact once on the reader host to sign in there, then show it here again.");
        return;
      }
      if (data.type === "ask-ready") { sendMode(); return; }
      if (data.type === "ask-select" || data.type === "ask-pick" || data.type === "ask-region" || data.type === "ask-capture-start") {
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

    /* Show `target` ({ref, version, title, url}). Resolves true when the
       frame was pointed at it, false when the mint (or the target) refused
       — the status line then says why. A later `show` supersedes an earlier
       one still minting. */
    function show(target) {
      var gen = ++generation;
      var t = target && typeof target === "object" ? target : null;
      current = t;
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

    function hide() {
      generation++;
      current = null;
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
      /* Put a selection back (a send that never left, Restore on a refused
         one) — only onto the SAME artifact and version, and never over a
         newer chip. -> true when staged. */
      restore: function (entry) {
        if (!entry || !entry.staged || !entry.wire || !current) return false;
        var tgt = entry.wire.target || {};
        if (tgt.artifact !== current.ref || tgt.version !== current.version || panel.staged()) return false;
        panel.stage(entry.staged);
        chipExpanded = false;
        renderChip();
        notify("staged");
        return true;
      },
      /* What the next `user_msg` carries as `selection`, or undefined. */
      payload: payload,
      /* Take the staged selection for a send: `{staged, wire}` (the chip
         clears with the text, in the same tick), or null. */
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
    neutraliseRemoteImages: neutraliseRemoteImages,
    DEFAULT_MODE: DEFAULT_MODE,
  };
})(window);
