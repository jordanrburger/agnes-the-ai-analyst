/* The review shell — the TRUSTED half of spec §8.4.
 *
 * The trust boundary, stated once: the document under review runs in an
 * opaque origin inside `<iframe sandbox="allow-scripts">`, and everything it
 * says arrives here as a `postMessage`. This file therefore treats every
 * message as untrusted DATA:
 *
 *   - `event.source` must be the review frame's own window. `event.origin` is
 *     the string "null" for a sandboxed frame, so it cannot be used as the
 *     check — the source identity can.
 *   - every field is schema-checked (`readSelection` / `readAnchored`): the
 *     right type, a length bound, and nothing else carried through.
 *
 * And the part that makes a forged selection harmless: the SERVER verifies
 * that `selector.exact` occurs in the referenced version's text before it
 * creates a thread (422 `anchor_not_found`). An author script can propose a
 * wrong quote from its own document and nothing more.
 *
 * All comment reads and writes go to the reader host's own routes
 * (`/p/{share_id}/comments…`) with `credentials: "same-origin"`, so the
 * viewer cookie and the unlock cookie ride along and no main-origin
 * credential is involved at any point.
 *
 * Two kinds of comment share the list: a PASSAGE comment (a quote, made by
 * selecting text in the document) and a DOCUMENT comment (Markdown about the
 * whole version — typically what someone's assistant sent). Each has a
 * status: open / addressed (in vN) / dismissed, which only an Editor moves;
 * the author may withdraw their own open comment.
 */
(function () {
  "use strict";

  var script = document.currentScript;
  var SHARE = script ? String(script.getAttribute("data-share") || "") : "";
  if (!SHARE) { return; }
  var PATH = "/p/" + encodeURIComponent(SHARE);
  var PAGE = String(script.getAttribute("data-page") || "");
  var REVISION = parseInt(script.getAttribute("data-revision") || "", 10);
  var PAGE_HEAD = parseInt(script.getAttribute("data-head") || "", 10);
  var PAGE_MODE = /^[A-Za-z0-9_-]{1,128}$/.test(PAGE) && REVISION > 0;
  var REVIEW_PATH = PAGE_MODE ? PATH + "/pages/" + encodeURIComponent(PAGE) : PATH;

  document.addEventListener("submit", function (event) {
    var form = event.target;
    var reader = form && form.getAttribute ? String(form.getAttribute("data-draft-reader") || "") : "";
    if (!reader || !form.hasAttribute("data-guest-signout") || !window.AgnesDrafts) { return; }
    if (!window.AgnesDrafts.confirmSignOut(reader, null)) { event.preventDefault(); return; }
    window.AgnesDrafts.wipe(reader);
  });

  var FLOW = script ? script.getAttribute("data-comment-flow") === "1" : false;
  var MAX_QUOTE = 2000;
  var MAX_COPY = 100000;
  var MAX_BODY = 20000;
  var MAX_DOCUMENT_BODY = 200 * 1024;
  var LIVE_INTERVAL_MS = 10000;
  var SCROLL_GRACE_MS = 4000;
  var RESTART_RETRY_MS = 10000;
  var RESTART_RETRY_LIMIT_MS = 180000;
  var RESTARTING = "Agnes is restarting. Your text is kept here; send it again in a minute.";
  var WAITING = "Agnes is restarting. Your text is kept and will be sent automatically when it is back.";

  var threads = [];
  var drafts = {};
  var anchored = {};
  var anchoredKey = null;
  var selection = null;
  var activeId = null;
  var headVersion = null;
  var canComment = false;
  var canAttachImages = false;
  var canModerate = false;
  var docScrollY = null;
  var docLoadedAt = Date.now();
  var liveSnapshot = null;
  var mentionStores = {};
  var targetReplyId = null;
  var busy = {};
  var failures = {};
  var composerSend = null;
  var peopleFilter = [];
  var peopleNames = {};
  var STATUS_FILTER_KEY = "agnes.review.status-filter";
  var STATUS_FILTERS = ["all", "open", "addressed", "dismissed"];
  var STATUS_LABELS = { open: "Open", addressed: "Addressed", dismissed: "Dismissed" };
  var THREAD_ORDER_KEY = "agnes.review.thread-order";
  var THREAD_ORDERS = ["newest", "oldest"];
  var statusFilter = storedChoice(STATUS_FILTER_KEY, STATUS_FILTERS, "all");
  var threadOrder = storedChoice(THREAD_ORDER_KEY, THREAD_ORDERS, "newest");
  var peopleSearch = "";
  var filterMenuOpen = false;
  var peopleListOpen = false;
  var pendingFocusKey = null;
  var pinnedOnOpen = [];
  var MENTION_DEBOUNCE_MS = 200;
  var MOBILE_QUERY = "(max-width: 55rem)";
  var VIEW_LABELS = {
    "comments": "Comments",
    "composing-passage": "Comment on selection",
    "composing-document": "Comment on the whole document"
  };
  var mview = "reading";
  var pendingSelection = null;
  var copyable = "";
  var retarget = null;
  var backThreadId = null;
  var openerNode = null;
  var viewportFrame = null;
  var actionPressedAt = 0;
  var ACTION_PRESS_GRACE_MS = 1500;

  function $(id) { return document.getElementById(id); }
  function show(node, on) { if (node) { node.hidden = !on; } }

  function takePreselect() {
    var match = /^#rv-select=([^&]{1,20000})$/.exec(location.hash || "");
    if (!match) { return null; }
    var spec = null;
    try { spec = JSON.parse(decodeURIComponent(match[1])); } catch (err) { spec = null; }
    try { history.replaceState(null, "", location.pathname + location.search); } catch (err2) {}
    if (!spec || typeof spec !== "object") { return null; }
    return readSelection(spec);
  }

  var preselect = takePreselect();
  var frameReady = false;
  var threadsLoaded = false;

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  function openLinksOutside(fragment) {
    fragment.querySelectorAll("a[href]").forEach(function (link) {
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener noreferrer");
    });
  }

  var COMMENT_IMAGE = /(!\[[^\]\n]{0,300}\]\(\s*<?)agnes-asset:([0-9a-f]{64})/g;
  var IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];

  function insideRanges(ranges, at) {
    var low = 0;
    var high = ranges.length - 1;
    while (low <= high) {
      var middle = (low + high) >> 1;
      if (at < ranges[middle][0]) { high = middle - 1; }
      else if (at >= ranges[middle][1]) { low = middle + 1; }
      else { return true; }
    }
    return false;
  }

  function pairTicks(text, runs, spans) {
    var following = [];
    var latest = {};
    for (var back = runs.length - 1; back >= 0; back -= 1) {
      var size = runs[back][1] - runs[back][0];
      following[back] = Object.prototype.hasOwnProperty.call(latest, size) ? latest[size] : -1;
      latest[size] = back;
    }
    var byLength = null;
    var index = 0;
    while (index < runs.length) {
      var start = runs[index][0];
      var end = runs[index][1];
      var width = end - start;
      var closing = following[index];
      if (start > 0 && text.charAt(start - 1) === "\\") {
        var slashes = 1;
        while (start - slashes > 0 && text.charAt(start - slashes - 1) === "\\") { slashes += 1; }
        if (slashes % 2) {
          width -= 1;
          if (byLength === null) {
            byLength = {};
            runs.forEach(function (other, position) {
              var key = other[1] - other[0];
              (byLength[key] = byLength[key] || []).push(position);
            });
          }
          var candidates = byLength[width] || [];
          var low = 0;
          var high = candidates.length;
          while (low < high) {
            var middle = (low + high) >> 1;
            if (candidates[middle] <= index) { low = middle + 1; } else { high = middle; }
          }
          closing = low < candidates.length ? candidates[low] : -1;
        }
      }
      if (width === 0 || closing === -1) { index += 1; continue; }
      spans.push([end - width, runs[closing][1]]);
      index = closing + 1;
    }
  }

  function codeRanges(text) {
    var fences = [];
    var fence = null;
    var opened = 0;
    var offset = 0;
    text.split(/(?<=\n)/).forEach(function (line) {
      var found = /^ {0,3}(`{3,}|~{3,})/.exec(line);
      var run = found ? found[1] : "";
      if (fence === null) {
        if (run) { fence = run; opened = offset; }
      } else if (run && run.charAt(0) === fence.charAt(0) && run.length >= fence.length &&
        line.slice(found[0].length).trim() === "") {
        fences.push([opened, offset + line.length]);
        fence = null;
      }
      offset += line.length;
    });
    if (fence !== null) { fences.push([opened, text.length]); }
    var spans = [];
    var ticks = /`+/g;
    var blanks = /\n[ \t]*(?=\n)/g;
    var blank = null;
    var blankSearched = false;
    function nextBlank(from) {
      if (!blankSearched || (blank !== null && blank.index < from)) {
        blanks.lastIndex = from;
        blank = blanks.exec(text);
        blankSearched = true;
      }
      return blank;
    }
    var pending = ticks.exec(text);
    fences.concat([[text.length, text.length]]).forEach(function (region) {
      var segment = [];
      var segmentEnd = -1;
      while (pending && pending.index < region[0]) {
        if (pending.index >= segmentEnd) {
          pairTicks(text, segment, spans);
          segment = [];
          var found = nextBlank(pending.index);
          segmentEnd = found && found.index < region[0] ? found.index : region[0];
        }
        segment.push([pending.index, pending.index + pending[0].length]);
        pending = ticks.exec(text);
      }
      pairTicks(text, segment, spans);
      if (pending && pending.index < region[1]) {
        ticks.lastIndex = region[1];
        pending = ticks.exec(text);
      }
    });
    return fences.concat(spans).sort(function (left, right) { return left[0] - right[0]; });
  }

  function resolveImages(source, threadId) {
    if (!threadId) { return source; }
    var base = PATH + "/comments/" + encodeURIComponent(threadId) + "/images/";
    var code = codeRanges(source);
    return source.replace(COMMENT_IMAGE, function (match, lead, sha, at) {
      var slashes = 0;
      while (at - slashes > 0 && source.charAt(at - slashes - 1) === "\\") { slashes += 1; }
      return insideRanges(code, at) || slashes % 2 === 1 ? match : lead + base + sha;
    });
  }

  function markdownBody(text, threadId) {
    var source = text || "";
    if (!window.AgnesMarkdown) { return el("p", "rv-text", source); }
    var node = el("div", "rv-text rv-md");
    node.innerHTML = window.AgnesMarkdown.render(resolveImages(source, threadId), openLinksOutside, { breaks: true });
    return node;
  }

  function imageAlt(file) {
    var name = String(file && file.name || "").replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ");
    name = name.replace(/[\[\]()<>\n\r]/g, "").trim();
    return name || "image";
  }

  function imageError(status, data, text) {
    var code = data && typeof data.error === "string" ? data.error : "";
    if (code === "image_too_large") { return "That image is too big for a comment. Add a smaller one."; }
    if (code === "not_an_image") { return "Only PNG, JPEG, GIF and WebP images can be added to a comment."; }
    return "Could not add the image: " + message(status, data, text) + ". Try again.";
  }

  function uploadImage(file) {
    return fetch(PATH + "/comment-images", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/octet-stream" },
      body: file
    }).then(function (resp) {
      return resp.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
        if (data && data.detail && typeof data.detail === "object") { data = data.detail; }
        if (!resp.ok || !data || typeof data.marker !== "string") {
          throw new Error(imageError(resp.status, data, text));
        }
        return data;
      });
    }, function () {
      throw new Error("Could not reach Agnes to add the image. Try again.");
    });
  }

  function changed(box) {
    box.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function insertAtCursor(box, text) {
    var start = typeof box.selectionStart === "number" ? box.selectionStart : box.value.length;
    var end = typeof box.selectionEnd === "number" ? box.selectionEnd : start;
    var before = box.value.slice(0, start);
    var after = box.value.slice(end);
    var lead = !before || before.slice(-2) === "\n\n" ? "" : before.slice(-1) === "\n" ? "\n" : "\n\n";
    var trail = !after || after.slice(0, 2) === "\n\n" ? "" : after.charAt(0) === "\n" ? "\n" : "\n\n";
    box.value = before + lead + text + trail + after;
    var caret = (before + lead + text).length;
    try { box.setSelectionRange(caret, caret); } catch (err) {}
    changed(box);
  }

  function dropText(box, text) {
    var at = box.value.indexOf(text);
    if (at === -1) { return; }
    var before = box.value.slice(0, at).replace(/\n{1,2}$/, "");
    var after = box.value.slice(at + text.length).replace(/^\n{1,2}/, "");
    box.value = before && after ? before + "\n\n" + after : before + after;
    changed(box);
  }

  function swapText(box, from, to) {
    var at = box.value.indexOf(from);
    if (at === -1) { return; }
    box.value = box.value.slice(0, at) + to + box.value.slice(at + from.length);
    changed(box);
  }

  var uploadCount = 0;
  var uploadsRunning = 0;
  var uploadsActive = 0;
  var uploadQueue = [];
  var UPLOADS_AT_ONCE = 2;
  var UPLOAD_WAIT = "Wait for the image to finish uploading.";

  function addImages(getBox, errBox, files, isBusy) {
    if (isBusy && isBusy()) {
      setError(errBox, "Wait until it is posted, then add the image.");
      return;
    }
    var images = files.filter(function (file) { return IMAGE_TYPES.indexOf(file.type) !== -1; });
    if (images.length < files.length) {
      setError(errBox, "Only PNG, JPEG, GIF and WebP images can be added to a comment.");
    } else {
      setError(errBox, "");
    }
    if (!images.length) { return; }
    var batch = images.map(function (file) {
      uploadCount += 1;
      var alt = imageAlt(file);
      return { file: file, alt: alt, placeholder: "![Uploading " + alt + " " + uploadCount + "…]()" };
    });
    insertAtCursor(getBox(), batch.map(function (item) { return item.placeholder; }).join("\n\n"));
    batch.forEach(function (item) {
      item.getBox = getBox;
      item.errBox = errBox;
      uploadQueue.push(item);
    });
    uploadsRunning += batch.length;
    pumpUploads();
  }

  function pumpUploads() {
    while (uploadsActive < UPLOADS_AT_ONCE && uploadQueue.length) {
      startUpload(uploadQueue.shift());
    }
  }

  function startUpload(item) {
    uploadsActive += 1;
    function finished() {
      uploadsActive -= 1;
      uploadsRunning -= 1;
      pumpUploads();
    }
    uploadImage(item.file).then(function (data) {
      swapText(item.getBox(), item.placeholder, "![" + item.alt + "](" + data.marker + ")");
      finished();
    }, function (err) {
      dropText(item.getBox(), item.placeholder);
      setError(item.errBox, err.message);
      finished();
    });
  }

  function carriesFiles(data) {
    return !!data && Array.prototype.indexOf.call(data.types || [], "Files") !== -1;
  }

  function attachImages(box, errBox, getBox, isBusy) {
    var target = getBox || function () { return box; };
    box.addEventListener("paste", function (event) {
      var data = event.clipboardData;
      if (!canAttachImages || !data || !data.files || !data.files.length) { return; }
      if (data.getData("text/plain").trim() !== "") { return; }
      event.preventDefault();
      addImages(target, errBox, Array.prototype.slice.call(data.files), isBusy);
    });
    box.addEventListener("dragover", function (event) {
      if (!canAttachImages || !carriesFiles(event.dataTransfer)) { return; }
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    });
    box.addEventListener("drop", function (event) {
      if (!canAttachImages || !carriesFiles(event.dataTransfer)) { return; }
      event.preventDefault();
      addImages(target, errBox, Array.prototype.slice.call(event.dataTransfer.files || []), isBusy);
    });
    var pick = el("button", "btn btn-sm", "Add image");
    pick.type = "button";
    pick.title = "Add an image (you can also paste or drop one into the box)";
    pick.addEventListener("click", function (event) {
      event.stopPropagation();
      var picker = document.createElement("input");
      picker.type = "file";
      picker.accept = IMAGE_TYPES.join(",");
      picker.multiple = true;
      picker.addEventListener("change", function () {
        var files = Array.prototype.slice.call(picker.files || []);
        if (files.length) { addImages(target, errBox, files, isBusy); }
      });
      picker.click();
    });
    pick.hidden = !canAttachImages;
    return pick;
  }

  var staticAttach = [];

  function setupStaticAttach() {
    if (staticAttach.length) { return; }
    [
      ["rv-comment", "rv-composer-error", "rv-cancel", function () { return composerSend !== null; }],
      ["rv-doc-comment", "rv-doc-error", "rv-doc-post", function () { return $("rv-doc-post").disabled; }]
    ].forEach(function (ids) {
      var box = $(ids[0]);
      var anchor = $(ids[2]);
      if (!box || !anchor || !anchor.parentNode) { return; }
      var pick = attachImages(box, $(ids[1]), null, ids[3]);
      anchor.parentNode.appendChild(pick);
      staticAttach.push(pick);
    });
  }

  function badge(text, kind) {
    return el("span", "badge" + (kind ? " badge--" + kind : ""), text);
  }

  function setNote(message) {
    var note = $("rv-note");
    if (!note) { return; }
    note.textContent = message || "";
    note.hidden = !message;
  }

  function setError(node, message) {
    if (!node) { return; }
    node.classList.remove("wait");
    node.textContent = message || "";
    node.hidden = !message;
  }

  function setWaiting(node) {
    if (!node) { return; }
    setError(node, WAITING);
    node.classList.add("wait");
  }

  function when(value) {
    if (window.AgnesWhen) { return window.AgnesWhen.element(value); }
    return el("time", "", value || "");
  }

  function who(row) {
    if (row && row.author_name) { return String(row.author_name); }
    return "unknown";
  }

  function originallyNode(row, lead) {
    var name = row && row.imported_author_name ? String(row.imported_author_name).trim() : "";
    var stamp = row && row.imported_created_at ? row.imported_created_at : "";
    if (!name && !stamp) { return null; }
    var text = (lead ? "" : "Originally") + (name ? (lead ? "" : " ") + name : "") + (name && stamp ? "," : "") + (stamp ? " " : "");
    var node = el("span", "rv-hint", text);
    if (stamp) { node.appendChild(when(stamp)); }
    return node;
  }

  function statusLabel(thread) {
    if (thread.status === "addressed") {
      return thread.addressed_in_version ? "Addressed in v" + thread.addressed_in_version : "Addressed";
    }
    return thread.status === "dismissed" ? "Dismissed" : "Open";
  }

  /* ------------------------------------------------------------- fetch */

  function headers(withBody) {
    var out = {};
    if (withBody) { out["Content-Type"] = "application/json"; }
    return out;
  }

  function message(status, data, text) {
    if (data && typeof data.message === "string") { return data.message; }
    if (data && typeof data.error === "string") { return data.error; }
    if (data && typeof data.detail === "string") { return data.detail; }
    if (status === 502 || status === 503 || status === 504) { return RESTARTING; }
    if (text && text.trim().charAt(0) !== "<") { return "HTTP " + status + ": " + text.slice(0, 300); }
    return "HTTP " + status;
  }

  function call(path, options) {
    var opts = options || {};
    var hasBody = opts.body !== undefined;
    return fetch(PATH + path, {
      method: opts.method || "GET",
      credentials: "same-origin",
      headers: headers(hasBody),
      body: hasBody ? JSON.stringify(opts.body) : undefined
    }).then(function (resp) {
      return resp.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
        if (!resp.ok) {
          var err2 = new Error(message(resp.status, data, text));
          err2.status = resp.status;
          throw err2;
        }
        return data;
      });
    });
  }

  function restarting(err) {
    return err.status === 502 || err.status === 503;
  }

  function send(path, options, hooks) {
    var started = Date.now();
    function expired() { return Date.now() - started >= RESTART_RETRY_LIMIT_MS; }
    function pause() {
      return new Promise(function (resolve) { window.setTimeout(resolve, RESTART_RETRY_MS); });
    }
    function stopIfCancelled() {
      if (!hooks.cancelled || !hooks.cancelled()) { return; }
      var err = new Error("cancelled");
      err.cancelled = true;
      throw err;
    }
    function retry() {
      stopIfCancelled();
      if (!hooks.landed) { return attempt(); }
      return call(commentsPath()).then(function (data) {
        stopIfCancelled();
        if (hooks.landed((data && data.threads) || [])) { return data; }
        if (expired()) { throw new Error(RESTARTING); }
        return attempt();
      }, function (err) {
        if (!restarting(err) || expired()) { throw err; }
        return pause().then(retry);
      });
    }
    function attempt() {
      return call(path, options).catch(function (err) {
        if (!restarting(err) || expired()) { throw err; }
        if (hooks.onWait) { hooks.onWait(); }
        return pause().then(retry);
      });
    }
    return attempt();
  }

  function countMyThreads(list, body) {
    return list.filter(function (t) { return t.mine && t.body === body; }).length;
  }

  function countReplies(list, threadId, body) {
    var thread = list.filter(function (t) { return t.id === threadId; })[0];
    if (!thread) { return 0; }
    return (thread.replies || []).filter(function (r) { return r.body === body; }).length;
  }

  function threadLink(threadId) {
    return location.origin + REVIEW_PATH + "/review#rv-thread-" + threadId;
  }

  function replyLink(replyId) {
    return location.origin + REVIEW_PATH + "/review#rv-reply-" + replyId;
  }

  function commentsPath() {
    if (!PAGE_MODE) { return "/comments"; }
    return "/comments?page_id=" + encodeURIComponent(PAGE) + "&revision=" + REVISION;
  }

  function withPage(body) {
    if (PAGE_MODE) { body.page_id = PAGE; body.revision = REVISION; }
    return body;
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text);
    }
    return new Promise(function (resolve, reject) {
      var previous = document.activeElement;
      var field = document.createElement("textarea");
      field.value = text;
      document.body.appendChild(field);
      field.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
      document.body.removeChild(field);
      if (previous && previous.focus) { previous.focus(); }
      if (ok) { resolve(); } else { reject(new Error("copy failed")); }
    });
  }

  function copyKeyWanted(event) {
    if (!copyable || String(event.key).toLowerCase() !== "c") { return false; }
    if (!(event.metaKey || event.ctrlKey) || event.shiftKey || event.altKey) { return false; }
    var field = document.activeElement;
    if (field && field.selectionStart !== undefined) {
      if (field !== $("rv-comment") || field.selectionStart !== field.selectionEnd) { return false; }
    }
    var page = window.getSelection ? window.getSelection() : null;
    return !(page && !page.isCollapsed);
  }

  function copyPassage(text) {
    var node = $("rv-copy-quote");
    if (!text) { return; }
    copyText(text).then(function () {
      if (!node) { return; }
      var label = node.getAttribute("aria-label");
      node.classList.add("is-copied");
      node.setAttribute("aria-label", "Passage copied");
      window.setTimeout(function () {
        node.classList.remove("is-copied");
        node.setAttribute("aria-label", label);
      }, 1500);
    }, function () {
      setError($("rv-composer-error"), "Could not copy. Select the text and copy it again.");
    });
  }

  function copyButton(getLink) {
    var node = el("button", "btn btn-sm", "Copy link");
    node.type = "button";
    node.addEventListener("click", function (event) {
      event.stopPropagation();
      copyText(getLink()).then(function () {
        node.textContent = "Link copied";
      }, function () {
        node.textContent = "Copy failed";
      }).then(function () {
        window.setTimeout(function () { node.textContent = "Copy link"; }, 1500);
      });
    });
    return node;
  }

  function attachMentions(box, storeKey, threadId) {
    var store = mentionStores[storeKey] || (mentionStores[storeKey] = {});
    var popup = null;
    var options = [];
    var selected = 0;
    var timer = null;
    var token = null;

    function close() {
      if (popup) { popup.remove(); popup = null; }
      options = [];
      token = null;
    }

    function tokenBeforeCaret() {
      var upto = box.value.slice(0, box.selectionStart);
      var match = /(^|\s)@([^\s@]{1,40})$/.exec(upto);
      if (!match) { return null; }
      return { query: match[2], start: upto.length - match[2].length - 1 };
    }

    function choose(person) {
      var label = String(person.name || person.email || "");
      Object.keys(store).forEach(function (other) {
        if (other !== person.user_id && store[other] === label) { label = label + " (" + person.email + ")"; }
      });
      var end = box.selectionStart;
      box.value = box.value.slice(0, token.start) + "@" + label + " " + box.value.slice(end);
      var caret = token.start + label.length + 2;
      box.setSelectionRange(caret, caret);
      store[person.user_id] = label;
      box.dispatchEvent(new Event("input"));
      close();
      box.focus();
    }

    function paint() {
      if (!popup) {
        popup = el("ul", "rv-mentions");
        box.parentNode.insertBefore(popup, box.nextSibling);
      }
      popup.textContent = "";
      options.forEach(function (person, index) {
        var row = el("li", "rv-mention" + (index === selected ? " is-selected" : ""));
        row.appendChild(el("span", "rv-who", person.name || person.email));
        row.appendChild(el("span", "rv-when", person.email));
        row.addEventListener("mousedown", function (event) {
          event.preventDefault();
          event.stopPropagation();
          choose(person);
        });
        popup.appendChild(row);
      });
    }

    function search() {
      var found = tokenBeforeCaret();
      if (!found) { close(); return; }
      token = found;
      var path = "/comments/mentionable?q=" + encodeURIComponent(found.query) +
        (threadId ? "&thread=" + encodeURIComponent(threadId) : "");
      call(path).then(function (data) {
        var current = tokenBeforeCaret();
        if (!current || current.query !== found.query || current.start !== found.start) { return; }
        token = current;
        options = (data && data.data) || [];
        selected = 0;
        if (options.length) { paint(); } else { close(); }
      }, close);
    }

    box.addEventListener("input", function () {
      window.clearTimeout(timer);
      timer = window.setTimeout(search, MENTION_DEBOUNCE_MS);
    });
    box.addEventListener("click", function (event) { event.stopPropagation(); });
    box.addEventListener("blur", function () { window.setTimeout(close, 150); });
    box.addEventListener("keydown", function (event) {
      if (FLOW && event.key === "Enter" && (event.metaKey || event.ctrlKey)) { close(); return; }
      if (!popup || !options.length) { return; }
      if (event.key === "ArrowDown") { selected = (selected + 1) % options.length; paint(); event.preventDefault(); }
      else if (event.key === "ArrowUp") { selected = (selected + options.length - 1) % options.length; paint(); event.preventDefault(); }
      else if (event.key === "Enter" || event.key === "Tab") { choose(options[selected]); event.preventDefault(); }
      else if (event.key === "Escape") { close(); event.preventDefault(); }
    });

    return {
      collect: function () {
        var remaining = box.value;
        return Object.keys(store).sort(function (a, b) {
          return store[b].length - store[a].length;
        }).filter(function (userId) {
          var at = remaining.indexOf("@" + store[userId]);
          if (at === -1) { return false; }
          remaining = remaining.slice(0, at) + remaining.slice(at + store[userId].length + 1);
          return true;
        });
      },
      reset: function () { mentionStores[storeKey] = {}; store = mentionStores[storeKey]; }
    };
  }

  /* --------------------------------------------- message schema checks */

  /* A selection the frame proposed. Every field is coerced to a bounded
     string; anything else is rejected outright rather than "cleaned". */
  function copyTextFor(text, exact) {
    if (typeof text !== "string" || !text) { return exact; }
    var bare = text.replace(/\s+/g, "");
    var quote = exact.replace(/\s+/g, "");
    var fits = exact.length >= MAX_QUOTE ? bare.indexOf(quote) === 0 : bare === quote;
    return fits ? text.slice(0, MAX_COPY) : exact;
  }

  function readSelection(data) {
    if (!data || typeof data.exact !== "string") { return null; }
    var exact = data.exact.slice(0, MAX_QUOTE);
    if (!exact.replace(/\s+/g, "")) { return null; }
    return {
      exact: exact,
      text: copyTextFor(data.text, exact),
      prefix: typeof data.prefix === "string" ? data.prefix.slice(0, 200) : "",
      suffix: typeof data.suffix === "string" ? data.suffix.slice(0, 200) : "",
      pending: data.pending === true,
      requested: data.requested === true
    };
  }

  /* Which thread ids anchored. Only ids we ALREADY know are accepted, so the
     frame cannot invent a thread by naming one. */
  function readAnchored(data) {
    var known = {};
    threads.forEach(function (t) { known[String(t.id)] = true; });
    var out = {};
    var list = Array.isArray(data && data.tids) ? data.tids : [];
    for (var i = 0; i < list.length; i++) {
      var tid = String(list[i]);
      if (known[tid]) { out[tid] = true; }
    }
    return out;
  }

  /* ------------------------------------------------------------ render */

  function fold(text) {
    return String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  function personKey(row) {
    if (row && row.author_key) { return "k:" + row.author_key; }
    return "n:" + who(row);
  }

  function threadKeys(thread) {
    var keys = {};
    keys[personKey(thread)] = true;
    (thread.replies || []).forEach(function (reply) { keys[personKey(reply)] = true; });
    return keys;
  }

  function participants() {
    var map = {};
    threads.forEach(function (thread) {
      var seen = {};
      [thread].concat(thread.replies || []).forEach(function (row) {
        var key = personKey(row);
        var entry = map[key] || (map[key] = { key: key, name: who(row), count: 0, mine: false });
        if (row.mine) { entry.mine = true; }
        if (!seen[key]) { seen[key] = true; entry.count += 1; }
      });
    });
    return Object.keys(map).map(function (key) { return map[key]; });
  }

  function threadVisible(thread) {
    if (statusFilter !== "all" && (thread.status || "open") !== statusFilter) { return false; }
    if (!peopleFilter.length) { return true; }
    var keys = threadKeys(thread);
    return peopleFilter.some(function (key) { return keys[key]; });
  }

  function visibleThreads() { return threads.filter(threadVisible); }

  function storedChoice(key, allowed, fallback) {
    try {
      var saved = window.localStorage.getItem(key);
      return allowed.indexOf(saved) === -1 ? fallback : saved;
    } catch (err) {
      return fallback;
    }
  }

  function rememberChoice(key, value) {
    try { window.localStorage.setItem(key, value); } catch (err) { return; }
  }

  function setStatusFilter(value, remember) {
    statusFilter = STATUS_FILTERS.indexOf(value) === -1 ? "all" : value;
    $("rv-status-filter").value = statusFilter;
    if (remember) { rememberChoice(STATUS_FILTER_KEY, statusFilter); }
  }

  function setThreadOrder(value) {
    threadOrder = THREAD_ORDERS.indexOf(value) === -1 ? "newest" : value;
    $("rv-sort").value = threadOrder;
    rememberChoice(THREAD_ORDER_KEY, threadOrder);
  }

  function orderedThreads(list) {
    return threadOrder === "oldest" ? list.slice() : list.slice().reverse();
  }

  function findPostedThread(result, body) {
    if (result && result.id) {
      return threads.filter(function (t) { return String(t.id) === String(result.id); })[0];
    }
    var mine = threads.filter(function (t) { return t.mine && t.body === body; });
    return mine[mine.length - 1];
  }

  function showPostedThread(result, body) {
    var posted = findPostedThread(result, body);
    if (!posted) { return; }
    if (!threadVisible(posted)) {
      revealThread(posted);
      renderThreads();
    }
    if (threadOrder !== "oldest") { return; }
    var node = $("rv-thread-" + posted.id);
    if (node && node.scrollIntoView) { node.scrollIntoView({ block: "nearest" }); }
  }

  function revealThread(thread) {
    if (threadVisible(thread)) { return; }
    peopleFilter = [];
    setStatusFilter("all", false);
    sendAnchors();
  }

  function countLabel(shown) {
    if (shown !== threads.length) { return shown + " of " + threads.length + " comments"; }
    return threads.length + (threads.length === 1 ? " comment" : " comments");
  }

  function noMatchText(hidden) {
    if (statusFilter !== "open" || peopleFilter.length) { return "No comments match these filters."; }
    return "No open comments. " + hidden + " addressed or dismissed " + (hidden === 1 ? "is" : "are") + " hidden.";
  }

  function applyFilters() {
    renderThreads();
    sendAnchors();
  }

  function togglePerson(key) {
    var at = peopleFilter.indexOf(key);
    if (at === -1) { peopleFilter = peopleFilter.concat([key]); } else {
      peopleFilter = peopleFilter.filter(function (other) { return other !== key; });
    }
    pendingFocusKey = key;
    applyFilters();
  }

  function onlyPerson(key) {
    peopleFilter = peopleFilter.length === 1 && peopleFilter[0] === key ? [] : [key];
    applyFilters();
  }

  function toggleMe(myKeys) {
    var all = myKeys.every(function (key) { return peopleFilter.indexOf(key) !== -1; });
    peopleFilter = peopleFilter.filter(function (key) { return myKeys.indexOf(key) === -1; });
    if (!all) { peopleFilter = peopleFilter.concat(myKeys); }
    pendingFocusKey = "me";
    applyFilters();
  }

  function clearFilters() {
    peopleFilter = [];
    setStatusFilter("all", true);
    peopleSearch = "";
    $("rv-people-search").value = "";
    applyFilters();
  }

  function setFilterMenu(open, refocus) {
    filterMenuOpen = open;
    peopleListOpen = false;
    $("rv-filter-btn").setAttribute("aria-expanded", open ? "true" : "false");
    show($("rv-filter-pop"), open);
    renderPeople();
    if (open) { $("rv-status-filter").focus(); }
    if (refocus) { $("rv-filter-btn").focus(); }
  }

  function setPeopleList(open) {
    if (open === peopleListOpen) { return; }
    peopleListOpen = open;
    if (open) { pinnedOnOpen = peopleFilter.slice(); }
    renderPeople();
  }

  function peopleRow(key, name, count, checked, onChange) {
    var item = el("li", "rv-people-row");
    var label = el("label", "rv-people-label");
    var box = document.createElement("input");
    box.type = "checkbox";
    box.checked = checked;
    box.setAttribute("data-key", key);
    box.addEventListener("change", onChange);
    label.appendChild(box);
    label.appendChild(el("span", "rv-people-name", name));
    label.appendChild(el("span", "rv-when", count));
    item.appendChild(label);
    return { item: item, box: box };
  }

  function renderPeople() {
    var all = participants();
    all.forEach(function (person) { peopleNames[person.key] = person.name; });
    var shown = all.length >= 2 || peopleFilter.length > 0;
    show($("rv-people"), shown);
    show($("rv-people-list"), peopleListOpen);
    if (!shown || !filterMenuOpen || !peopleListOpen) { return; }

    var list = $("rv-people-list");
    var focused = document.activeElement;
    var keepKey = focused && list.contains(focused) ? focused.getAttribute("data-key") : null;
    list.textContent = "";
    var focusTarget = null;
    var wantKey = pendingFocusKey || keepKey;
    var query = fold(peopleSearch);
    var mine = all.filter(function (person) { return person.mine; });
    if (mine.length && !query) {
      var myKeys = mine.map(function (person) { return person.key; });
      var myCount = threads.filter(function (thread) {
        var keys = threadKeys(thread);
        return myKeys.some(function (key) { return keys[key]; });
      }).length;
      var meRow = peopleRow("me", "Me", myCount, myKeys.every(function (key) {
        return peopleFilter.indexOf(key) !== -1;
      }), function () { toggleMe(myKeys); });
      list.appendChild(meRow.item);
      if (wantKey === "me") { focusTarget = meRow.box; }
    }
    all.filter(function (person) {
      return !query || fold(person.name).indexOf(query) !== -1;
    }).sort(function (a, b) {
      var sa = pinnedOnOpen.indexOf(a.key) !== -1 ? 0 : 1;
      var sb = pinnedOnOpen.indexOf(b.key) !== -1 ? 0 : 1;
      return sa - sb || a.name.localeCompare(b.name);
    }).forEach(function (person) {
      var row = peopleRow(person.key, person.name, person.count, peopleFilter.indexOf(person.key) !== -1,
        function () { togglePerson(person.key); });
      list.appendChild(row.item);
      if (wantKey === person.key) { focusTarget = row.box; }
    });
    if (focusTarget) { focusTarget.focus(); }
    pendingFocusKey = null;
  }

  function statusChip() {
    var name = "Status: " + STATUS_LABELS[statusFilter];
    var chip = el("li", "rv-chip rv-chip-status");
    chip.appendChild(el("span", null, name));
    var remove = el("button", "rv-chip-x", "\u00d7");
    remove.type = "button";
    remove.setAttribute("aria-label", "Remove filter: " + name);
    remove.addEventListener("click", function () {
      setStatusFilter("all", true);
      applyFilters();
    });
    chip.appendChild(remove);
    return chip;
  }

  function renderChips() {
    var list = $("rv-chips");
    list.textContent = "";
    if (statusFilter !== "all") { list.appendChild(statusChip()); }
    var present = {};
    participants().forEach(function (person) { present[person.key] = true; });
    peopleFilter.forEach(function (key) {
      var name = peopleNames[key] || "unknown";
      var chip = el("li", "rv-chip" + (present[key] ? "" : " is-stale"));
      chip.appendChild(el("span", null, name));
      var remove = el("button", "rv-chip-x", "\u00d7");
      remove.type = "button";
      remove.setAttribute("aria-label", "Remove filter: " + name);
      remove.addEventListener("click", function () {
        peopleFilter = peopleFilter.filter(function (other) { return other !== key; });
        applyFilters();
      });
      chip.appendChild(remove);
      list.appendChild(chip);
    });
  }

  function appendWho(parent, row) {
    var lead = Boolean(row && row.imported_first);
    var origin = originallyNode(row, lead);
    if (lead && origin) {
      parent.appendChild(origin);
      parent.appendChild(el("span", "rv-hint", "imported by"));
      parent.appendChild(whoNode(row));
      return;
    }
    parent.appendChild(whoNode(row));
    if (origin) { parent.appendChild(origin); }
  }

  function whoNode(row) {
    var key = personKey(row);
    var selected = peopleFilter.indexOf(key) !== -1;
    var only = peopleFilter.length === 1 && selected;
    var node = el("button", "rv-who rv-who-btn" + (selected ? " is-match" : ""), who(row));
    node.type = "button";
    node.setAttribute("aria-pressed", only ? "true" : "false");
    node.setAttribute("title", only ? "Show all comments" : "Show only comments by " + who(row));
    node.addEventListener("click", function (event) {
      event.stopPropagation();
      onlyPerson(key);
    });
    return node;
  }

  function renderThreads() {
    var list = $("rv-threads");
    if (!list) { return; }
    list.textContent = "";
    var shown = visibleThreads();
    $("rv-count").textContent = countLabel(shown.length);
    $("rv-nomatch").textContent = noMatchText(threads.length - shown.length);
    show($("rv-empty"), threads.length === 0);
    show($("rv-nomatch"), threads.length > 0 && shown.length === 0);
    show($("rv-filters"), threads.length > 0 || peopleFilter.length > 0);
    show($("rv-clear-filters"), peopleFilter.length > 0 || shown.length < threads.length);
    $("rv-filter-btn").classList[shown.length < threads.length ? "add" : "remove"]("is-on");
    orderedThreads(shown).forEach(function (thread) { list.appendChild(threadCard(thread)); });
    renderPeople();
    renderChips();
    show($("rv-closed"), !canComment);
    updateBar();
  }

  function isMobile() {
    return !!(window.matchMedia && window.matchMedia(MOBILE_QUERY).matches);
  }

  function applyViewport() {
    viewportFrame = null;
    var root = $("rv-root");
    var vv = window.visualViewport;
    if (!vv || !root || !root.style || !root.style.setProperty) { return; }
    root.style.setProperty("--rv-vh", vv.height + "px");
    root.style.setProperty("--rv-vtop", vv.offsetTop + "px");
    root.style.setProperty("--rv-vbottom", Math.max(0, window.innerHeight - vv.offsetTop - vv.height) + "px");
    var active = document.activeElement;
    var side = $("rv-side");
    if (mview === "comments" && active && active.tagName === "TEXTAREA" && side && side.contains && side.contains(active) && active.scrollIntoView) {
      active.scrollIntoView({ block: "nearest" });
    }
  }

  function scheduleViewport() {
    if (viewportFrame !== null) { return; }
    if (!window.requestAnimationFrame) { applyViewport(); return; }
    viewportFrame = window.requestAnimationFrame(applyViewport);
  }

  function updateBar() {
    var count = threads.length;
    var countButton = $("rv-mcount");
    if (countButton) {
      countButton.textContent = count ? countLabel(visibleThreads().length) : "No comments yet";
    }
    var reading = mview === "reading";
    var action = $("rv-maction");
    if (action) {
      action.textContent = "Comment";
      show(action, canComment && reading);
    }
    show($("rv-mback"), backThreadId !== null && reading);
  }

  function setMView(next, opener) {
    var overlay = next !== "reading";
    if (mview === "reading" && overlay) { openerNode = opener || $("rv-mcount"); }
    mview = next;
    if (overlay) { backThreadId = null; }
    var root = $("rv-root");
    if (root) { root.setAttribute("data-mview", next); }
    var side = $("rv-side");
    var label = overlay ? VIEW_LABELS[next] : VIEW_LABELS.comments;
    if (side && overlay) { side.hidden = false; }
    if (side) {
      side.setAttribute("role", overlay ? "dialog" : "complementary");
      side.setAttribute("aria-modal", overlay ? "true" : "false");
      side.setAttribute("aria-label", label);
    }
    $("rv-mtitle").textContent = label;
    if (overlay) { scheduleViewport(); }
    updateBar();
  }

  function bindSend(box, button) {
    button.setAttribute("aria-keyshortcuts", "Meta+Enter Control+Enter");
    box.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || !(event.metaKey || event.ctrlKey)) { return; }
      if (event.isComposing || !box.value.trim()) { return; }
      event.preventDefault();
      button.click();
    });
  }

  function showKeyHints() {
    var mac = /Mac|iPhone|iPad/.test((navigator && navigator.platform) || "");
    ["rv-post-hint", "rv-doc-post-hint"].forEach(function (id) {
      var node = $(id);
      if (node) { node.textContent = mac ? "\u2318\u21b5" : "Ctrl\u21b5"; }
    });
  }

  function dismissView() {
    if (mview === "reading") { return; }
    if (mview === "composing-passage" && !$("rv-comment").value.trim()) {
      releaseComposer();
      selection = null;
      show($("rv-composer"), false);
    }
    setMView("reading");
    var target = openerNode;
    if (!target || target.hidden) { target = $("rv-mcount"); }
    openerNode = null;
    if (target && target.focus) { target.focus(); }
  }

  function leaveComposing() {
    if (mview === "composing-passage" || mview === "composing-document") { setMView("reading"); }
  }

  function selectionWithin(node) {
    var selection = window.getSelection ? window.getSelection() : null;
    if (!node || !selection || selection.isCollapsed || !selection.rangeCount || !String(selection)) { return false; }
    return selection.getRangeAt(0).intersectsNode(node);
  }

  function anchorNote(thread) {
    if (!PAGE_MODE) {
      return anchored[String(thread.id)] ? null : { cls: "rv-orphan", text: "quote not found on this version" };
    }
    var resolution = thread.resolution;
    var madeOn = thread.anchor ? thread.anchor.revision : thread.version_number;
    if (!resolution) { return null; }
    if (resolution.state === "missing") {
      return { cls: "rv-orphan", text: "quote not found in v" + resolution.revision + " (made on v" + madeOn + ")" };
    }
    if (resolution.state === "ambiguous") {
      return { cls: "rv-orphan", text: "quote appears more than once in v" + resolution.revision + " (made on v" + madeOn + ")" };
    }
    if (madeOn !== resolution.revision) {
      return { cls: "rv-hint", text: "quote still in v" + resolution.revision + " (made on v" + madeOn + ")" };
    }
    return null;
  }

  function threadCard(thread) {
    var item = el("li", "rv-thread");
    item.id = "rv-thread-" + thread.id;
    var isDocument = thread.kind === "document";
    if (thread.status && thread.status !== "open") { item.classList.add("is-resolved"); }
    if (activeId === thread.id) { item.classList.add("is-active"); }

    var top = el("div", "rv-thread-top");
    appendWho(top, thread);
    top.appendChild(el("span", "rv-when")).appendChild(when(thread.created_at));
    if (thread.version_number !== headVersion) {
      top.appendChild(badge("v" + thread.version_number));
    }
    if (isDocument) { top.appendChild(badge("document")); }
    top.appendChild(badge(statusLabel(thread), thread.status === "open" ? "" : "live"));
    item.appendChild(top);

    if (isDocument) {
      if (thread.title) { item.appendChild(el("strong", "rv-title", thread.title)); }
    } else {
      var selector = thread.selector || {};
      item.appendChild(el("div", "rv-quote", selector.exact || ""));
      var note = anchorNote(thread);
      if (note) { item.appendChild(el("div", note.cls, note.text)); }
    }
    if (thread.status_note) { item.appendChild(el("p", "rv-hint", "Note: " + thread.status_note)); }
    item.appendChild(markdownBody(thread.body, thread.id));

    var replies = thread.replies || [];
    if (replies.length) {
      var replyList = el("ul", "rv-replies");
      replies.forEach(function (reply) {
        var row = document.createElement("li");
        row.id = "rv-reply-" + reply.id;
        if (targetReplyId === reply.id) { row.classList.add("is-target"); }
        var head = el("div", "rv-thread-top");
        appendWho(head, reply);
        head.appendChild(el("span", "rv-when")).appendChild(when(reply.created_at));
        if (peopleFilter.indexOf(personKey(reply)) !== -1) {
          row.classList.add("is-match");
          head.appendChild(badge("matches filter", "live"));
        }
        head.appendChild(copyButton(function () { return replyLink(reply.id); }));
        row.appendChild(head);
        row.appendChild(markdownBody(reply.body, thread.id));
        replyList.appendChild(row);
      });
      item.appendChild(replyList);
    }

    /* The SERVER decides what each caller may actually do (an Editor moves
       any thread, an author withdraws or deletes their own) and says so in
       the error line; these buttons only follow what it told us. */
    item.appendChild(threadActions(thread));
    item.addEventListener("click", function (event) {
      if (selectionWithin(item)) { return; }
      var control = event.target && event.target.closest && event.target.closest("textarea, input, button, a");
      activeId = thread.id;
      renderThreads();
      if (!control && !isDocument && anchored[String(thread.id)]) {
        if (isMobile()) {
          setMView("reading");
          backThreadId = thread.id;
          updateBar();
        }
        revealInFrame(thread.id);
      }
    });
    return item;
  }

  function threadActions(thread) {
    var wrap = el("div", null);
    var errBox = el("p", "err");
    errBox.id = "rv-thread-err-" + thread.id;
    errBox.hidden = true;
    if (busy[thread.id] === "waiting") {
      setWaiting(errBox);
    } else if (failures[thread.id]) {
      setError(errBox, failures[thread.id]);
    }

    var box = el("textarea", "rv-field");
    var draft = drafts[thread.id] || "";
    box.value = draft;
    /* An unfinished reply keeps the box open across re-renders; an empty one
       folds away again. Drafts live OUTSIDE the DOM so a live refresh cannot
       eat what somebody is typing. */
    box.hidden = !draft;
    box.placeholder = "Reply…";
    box.addEventListener("input", function () {
      if (box.value) { drafts[thread.id] = box.value; } else { delete drafts[thread.id]; }
    });

    function run(button, handler) {
      busy[thread.id] = "sending";
      delete failures[thread.id];
      button.disabled = true;
      setError(errBox, "");
      handler().then(function () {
        delete busy[thread.id];
        renderThreads();
      }, function (err) {
        delete busy[thread.id];
        failures[thread.id] = err.message;
        renderThreads();
      });
    }

    var threadHooks = {
      onWait: function () {
        busy[thread.id] = "waiting";
        setWaiting($("rv-thread-err-" + thread.id));
      }
    };

    var actions = el("div", "rv-actions");
    var base = "/comments/" + encodeURIComponent(thread.id);
    var replyMentions = canComment ? attachMentions(box, "reply:" + thread.id, thread.id) : null;
    var replyAttach = null;
    if (canComment && canAttachImages) {
      box.setAttribute("data-rv-reply", thread.id);
      replyAttach = attachImages(box, errBox, function () {
        return document.querySelector('textarea[data-rv-reply="' + thread.id + '"]') || box;
      }, function () { return !!busy[thread.id]; });
      replyAttach.hidden = box.hidden;
    }

    function button(label, cls, onClick) {
      var node = el("button", "btn btn-sm" + (cls ? " " + cls : ""), label);
      node.type = "button";
      node.disabled = !!busy[thread.id];
      node.addEventListener("click", function (event) {
        event.stopPropagation();
        onClick(node);
      });
      actions.appendChild(node);
      return node;
    }

    function setStatus(node, body) {
      run(node, function () {
        return send(base + "/status", { method: "POST", body: withPage(body) }, threadHooks).then(loadThreads);
      });
    }

    if (canComment) {
      var postButton = button(box.hidden ? "Reply" : "Post", "", function (node) {
        if (box.hidden) {
          box.hidden = false;
          if (replyAttach) { replyAttach.hidden = false; }
          node.textContent = "Post";
          box.focus();
          return;
        }
        var text = box.value.trim();
        if (!text) {
          box.hidden = true;
          if (replyAttach) { replyAttach.hidden = true; }
          node.textContent = "Reply";
          delete drafts[thread.id];
          return;
        }
        if (uploadsRunning) { setError(errBox, UPLOAD_WAIT); return; }
        var replyBody = text.slice(0, MAX_BODY);
        var repliesBefore = countReplies(threads, thread.id, replyBody);
        run(node, function () {
          return send(base + "/replies", {
            method: "POST",
            body: withPage({ body: replyBody, mentions: replyMentions.collect() })
          }, {
            onWait: threadHooks.onWait,
            landed: function (list) { return countReplies(list, thread.id, replyBody) > repliesBefore; }
          }).then(function () {
            box.value = "";
            delete drafts[thread.id];
            replyMentions.reset();
            return loadThreads();
          });
        });
      });
      if (FLOW) { bindSend(box, postButton); }
      if (replyAttach) { actions.appendChild(replyAttach); }
    }
    actions.appendChild(copyButton(function () { return threadLink(thread.id); }));
    if (canModerate) {
      if (thread.status === "open") {
        var addressVersion = headVersion;
        if (addressVersion) {
          button("Addressed in v" + addressVersion, "", function (node) {
            setStatus(node, { status: "addressed", addressed_in_version: addressVersion });
          });
        }
        button("Dismiss", "", function (node) { setStatus(node, { status: "dismissed" }); });
      } else {
        button("Reopen", "", function (node) { setStatus(node, { status: "open" }); });
      }
    } else if (thread.mine && thread.status === "open") {
      button("Withdraw", "", function (node) { setStatus(node, { status: "dismissed" }); });
    }
    if (canModerate || thread.mine) {
      button("Delete", "btn-danger", function (node) {
        if (!window.confirm("Delete this comment? This is permanent.")) { return; }
        run(node, function () {
          return send(base, { method: "DELETE" }, {
            onWait: threadHooks.onWait,
            landed: function (list) { return !list.some(function (t) { return t.id === thread.id; }); }
          }).then(loadThreads);
        });
      });
    }

    wrap.appendChild(box);
    wrap.appendChild(actions);
    wrap.appendChild(errBox);
    return wrap;
  }

  function focusThread(tid, opener) {
    activeId = tid;
    renderThreads();
    if (isMobile()) { setMView("comments", opener); } else { show($("rv-side"), true); }
    var node = $("rv-thread-" + tid);
    if (node && node.scrollIntoView) { node.scrollIntoView({ block: "center" }); }
  }

  function revealInFrame(tid) {
    var frame = $("rv-frame");
    if (!frame || !frame.contentWindow) { return; }
    frame.contentWindow.postMessage({ type: "pub-reveal", tid: String(tid) }, "*");
  }

  /* --------------------------------------------------------- composer */

  function releaseComposer() {
    composerSend = null;
    $("rv-post").disabled = false;
  }

  function hideRetarget() {
    retarget = null;
    show($("rv-retarget"), false);
  }

  function fillComposer(data) {
    setNote("");
    releaseComposer();
    hideRetarget();
    selection = data;
    $("rv-quote").textContent = data.exact;
    setError($("rv-composer-error"), "");
    show($("rv-composer"), true);
    updateBar();
  }

  function openComposer(data) {
    fillComposer(data);
    show($("rv-side"), true);
    $("rv-comment").focus();
  }

  $("rv-comment").addEventListener("focus", function () {
    setNote("");
  });

  function startMobileComment() {
    if (!canComment) { return; }
    setNote("");
    var action = $("rv-maction");
    if (pendingSelection || selection) {
      if (pendingSelection) { fillComposer(pendingSelection); }
      pendingSelection = null;
      setMView("composing-passage", action);
      $("rv-comment").focus();
      return;
    }
    setMView("composing-document", action);
    $("rv-doc-comment").focus();
  }

  function closeComposer() {
    releaseComposer();
    hideRetarget();
    copyable = "";
    selection = null;
    passageMentions.reset();
    $("rv-comment").value = "";
    show($("rv-composer"), false);
    leaveComposing();
    updateBar();
  }

  function submitComment() {
    if (!selection) { return; }
    if (!canComment) {
      setError($("rv-composer-error"), "Commenting is not open to you on this artifact.");
      return;
    }
    var text = $("rv-comment").value.trim();
    if (!text) { setError($("rv-composer-error"), "Write something first."); return; }
    if (uploadsRunning) { setError($("rv-composer-error"), UPLOAD_WAIT); return; }
    var token = {};
    function current() { return composerSend === token; }
    var body = text.slice(0, MAX_BODY);
    var before = countMyThreads(threads, body);
    composerSend = token;
    $("rv-post").disabled = true;
    setError($("rv-composer-error"), "");
    send("/comments", {
      method: "POST",
      body: withPage({
        version: headVersion,
        exact: selection.exact,
        prefix: selection.prefix,
        suffix: selection.suffix,
        body: body,
        mentions: passageMentions.collect()
      })
    }, {
      onWait: function () { if (current()) { setWaiting($("rv-composer-error")); } },
      cancelled: function () { return !current(); },
      landed: function (list) { return countMyThreads(list, body) > before; }
    }).then(function (result) {
      if (current()) { closeComposer(); }
      return loadThreads().then(function () { showPostedThread(result, body); });
    }).catch(function (err) {
      if (err.cancelled || !current()) { return; }
      /* The quote and the typed text stay in the composer, so a refused
         write can be corrected and re-sent rather than retyped. */
      setError($("rv-composer-error"), err.message);
    }).then(function () {
      if (current()) { releaseComposer(); }
    });
  }

  function submitDocumentComment() {
    var box = $("rv-doc-comment");
    var errBox = $("rv-doc-error");
    var text = box.value.trim();
    if (!text) { setError(errBox, "Write something first."); return; }
    if (uploadsRunning) { setError(errBox, UPLOAD_WAIT); return; }
    if (text.length > MAX_DOCUMENT_BODY) { setError(errBox, "That is over 200 KB."); return; }
    var button = $("rv-doc-post");
    button.disabled = true;
    setError(errBox, "");
    var before = countMyThreads(threads, text);
    send("/comments", {
      method: "POST",
      body: withPage({ version: headVersion, body: text, mentions: documentMentions.collect() })
    }, {
      onWait: function () { setWaiting(errBox); },
      landed: function (list) { return countMyThreads(list, text) > before; }
    }).then(function (result) {
      setError(errBox, "");
      box.value = "";
      documentMentions.reset();
      leaveComposing();
      return loadThreads().then(function () { showPostedThread(result, text); });
    }).catch(function (err) {
      setError(errBox, err.message);
    }).then(function () { button.disabled = false; });
  }

  /* ------------------------------------------------------------ loads */

  function loadThreads() {
    return call(commentsPath()).then(function (data) {
      threads = (data && data.threads) || [];
      canComment = !!(data && data.may_comment);
      canModerate = !!(data && data.may_moderate);
      canAttachImages = canComment && !!(data && data.may_attach_images);
      if (canAttachImages) { setupStaticAttach(); }
      staticAttach.forEach(function (pick) { pick.hidden = !canAttachImages; });
      show($("rv-doc-composer"), canComment);
      show($("rv-hint"), canComment);
      if (!canComment) { closeComposer(); }
      renderThreads();
      sendAnchors();
      threadsLoaded = true;
      sendPreselect();
    }, function (err) {
      setError($("rv-error"), err.message);
    });
  }

  function viewedVersionNumber() {
    var match = /[?&]v=(\d+)/.exec(location.search);
    return match ? parseInt(match[1], 10) : null;
  }

  function loadVersions() {
    if (PAGE_MODE) {
      headVersion = REVISION;
      $("rv-head").textContent = REVISION < PAGE_HEAD
        ? "commenting on page v" + REVISION + " (latest is v" + PAGE_HEAD + ")"
        : "commenting on page v" + REVISION;
      return Promise.resolve();
    }
    return call("/versions").then(function (data) {
      headVersion = data ? data.head_version : null;
      $("rv-head").textContent = headVersion ? "commenting on v" + headVersion : "no live version";
    }, function (err) {
      setError($("rv-error"), err.message);
    });
  }

  function sendAnchors() {
    var frame = $("rv-frame");
    if (!frame || !frame.contentWindow) { return; }
    /* Only passage comments have a quote to highlight. */
    var list = visibleThreads().filter(function (thread) {
      if (thread.kind === "document") { return false; }
      return !(PAGE_MODE && thread.resolution && thread.resolution.state !== "found");
    }).map(function (thread) {
      var selector = thread.selector || {};
      return {
        tid: thread.id,
        exact: selector.exact || "",
        prefix: selector.prefix || "",
        suffix: selector.suffix || ""
      };
    });
    /* "*" is unavoidable in this direction: the frame's origin is opaque, so
       there is no origin string to name. It is also harmless — the payload is
       quotes from the frame's own document, which it already has. */
    frame.contentWindow.postMessage({ type: "pub-anchors", anchors: list }, "*");
  }

  function sendPreselect() {
    if (!preselect || !frameReady || !threadsLoaded) { return; }
    var spec = preselect;
    preselect = null;
    var frame = $("rv-frame");
    if (!canComment || !frame || !frame.contentWindow) { return; }
    frame.contentWindow.postMessage(
      { type: "pub-preselect", exact: spec.exact, prefix: spec.prefix, suffix: spec.suffix },
      "*"
    );
  }

  /* ------------------------------------------------------------- live */

  var frameDirty = false;

  function atTop() {
    if (docScrollY === null) { return (Date.now() - docLoadedAt) < SCROLL_GRACE_MS; }
    return docScrollY === 0;
  }

  /* True only when swapping the document destroys nothing and yanks nothing. */
  function safeToSwap() {
    if (!atTop()) { return false; }
    var comment = $("rv-comment");
    if (comment && comment.value.trim()) { return false; }
    var docComment = $("rv-doc-comment");
    if (docComment && docComment.value.trim()) { return false; }
    for (var tid in drafts) {
      if (Object.prototype.hasOwnProperty.call(drafts, tid) && String(drafts[tid]).trim()) { return false; }
    }
    var composer = $("rv-composer");
    if (composer && !composer.hidden) { return false; }
    if (pendingSelection) { return false; }
    if (frameDirty) { return false; }
    return true;
  }

  function frameLanguage(src) {
    var query = String(src || "").split("#")[0].split("?")[1] || "";
    var found = query.split("&").filter(function (part) { return part.split("=")[0] === "lang"; });
    var value = found.length === 1 ? found[0].slice(5) : "";
    return /^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}$/.test(value) ? value : "";
  }

  function reloadFrame() {
    var frame = $("rv-frame");
    frameDirty = false;
    if (frame) {
      var lang = frameLanguage(frame.src);
      var query = [];
      if (headVersion) { query.push("v=" + headVersion); }
      if (lang) { query.push("lang=" + encodeURIComponent(lang)); }
      frame.src = REVIEW_PATH + "/review/frame" + (query.length ? "?" + query.join("&") : "");
      docScrollY = null;
      docLoadedAt = Date.now();
    }
    pendingSelection = null;
    copyable = "";
    hideRetarget();
    updateBar();
    show($("rv-live"), false);
  }

  function pollLive() {
    call("/live").then(function (data) {
      var next = data
        ? String(data.head_version) + "/" + String(data.comment_threads) + "/" + String(data.comment_replies)
        : "";
      if (liveSnapshot === null) { liveSnapshot = next; return; }
      if (next === liveSnapshot) { return; }
      if (selectionWithin($("rv-threads"))) { return; }
      var headMoved = !PAGE_MODE && (!data || String(data.head_version) !== String(headVersion));
      liveSnapshot = next;
      loadThreads();
      if (!headMoved) { return; }
      loadVersions().then(function () {
        if (safeToSwap()) { reloadFrame(); return; }
        $("rv-live-text").textContent =
          "v" + (data ? data.head_version : "?") + " of this artifact has been published.";
        show($("rv-live"), true);
      });
    }, function () { /* a poll failure is not news; the next one will tell */ });
  }

  /* ---------------------------------------------------------- messages */

  window.addEventListener("message", function (event) {
    var frame = $("rv-frame");
    /* Source identity, not `event.origin`: a sandboxed frame's origin is the
       literal string "null", which every other opaque origin also reports. */
    if (!frame || event.source !== frame.contentWindow) { return; }
    var data = event.data;
    if (!data || typeof data !== "object") { return; }
    if (data.type === "pub-ready") { frameReady = true; sendAnchors(); sendPreselect(); return; }
    if (data.type === "pub-preselect-missing") {
      setNote("That passage was not found in this version of the document.");
      return;
    }
    if (data.type === "pub-preselect-ambiguous") {
      setNote("This passage appears more than once. Select a longer passage.");
      return;
    }
    if (data.type === "pub-scroll") {
      var y = Number(data.y);
      docScrollY = isFinite(y) && y > 0 ? y : 0;
      return;
    }
    if (data.type === "pub-dirty") { frameDirty = data.dirty === true; return; }
    if (data.type === "pub-anchored") {
      var next = readAnchored(data);
      var key = Object.keys(next).sort().join(",") + "|" + headVersion;
      anchored = next;
      if (key !== anchoredKey) {
        anchoredKey = key;
        renderThreads();
      }
      return;
    }
    if (data.type === "pub-select-clear") {
      if (Date.now() - actionPressedAt < ACTION_PRESS_GRACE_MS) { return; }
      copyable = "";
      hideRetarget();
      if (isMobile() && mview !== "composing-passage") { pendingSelection = null; updateBar(); }
      return;
    }
    if (data.type === "pub-select") {
      var picked = readSelection(data);
      if (picked) { copyable = picked.text; setNote(""); }
      if (picked && picked.requested) {
        if (!canComment) { return; }
        if (isMobile()) {
          if (mview !== "composing-passage") { pendingSelection = picked; startMobileComment(); }
        } else {
          openComposer(picked);
        }
        return;
      }
      if (isMobile()) {
        if (picked && canComment && mview !== "composing-passage") { pendingSelection = picked; updateBar(); }
        return;
      }
      if (picked && picked.pending) { return; }
      /* A reader who may not comment gets no composer at all: opening one
         and refusing only on "Comment" asked for text that could never be
         sent. The "closed" note in its place says why. */
      if (picked && canComment) {
        if (FLOW && selection && $("rv-comment").value.trim()) {
          retarget = picked;
          show($("rv-retarget"), true);
          $("rv-comment").focus();
          return;
        }
        openComposer(picked);
      }
      return;
    }
    if (data.type === "pub-open" && typeof data.tid === "string") { focusThread(data.tid); }
  });

  /* ----------------------------------------------------------- wiring */

  var passageMentions = attachMentions($("rv-comment"), "passage", null);
  var documentMentions = attachMentions($("rv-doc-comment"), "document", null);

  $("rv-post").addEventListener("click", submitComment);
  $("rv-doc-post").addEventListener("click", submitDocumentComment);
  if (FLOW) {
    bindSend($("rv-comment"), $("rv-post"));
    bindSend($("rv-doc-comment"), $("rv-doc-post"));
    showKeyHints();
  }
  $("rv-cancel").addEventListener("click", closeComposer);
  $("rv-toggle").addEventListener("click", function () {
    if (isMobile()) {
      if (mview === "comments") { dismissView(); } else { setMView("comments", $("rv-toggle")); }
      return;
    }
    var side = $("rv-side");
    show(side, side.hidden);
  });
  $("rv-mcount").addEventListener("click", function () { setMView("comments", $("rv-mcount")); });
  $("rv-maction").addEventListener("pointerdown", function () { actionPressedAt = Date.now(); });
  $("rv-maction").addEventListener("touchstart", function () { actionPressedAt = Date.now(); });
  $("rv-maction").addEventListener("click", startMobileComment);
  $("rv-mback").addEventListener("click", function () {
    var tid = backThreadId;
    if (tid === null) { return; }
    focusThread(tid, $("rv-mback"));
  });
  $("rv-mclose").addEventListener("click", dismissView);
  $("rv-backdrop").addEventListener("click", dismissView);
  window.addEventListener("keydown", function (event) {
    if (event && event.key === "Escape") {
      if (FLOW && event.defaultPrevented) { return; }
      if (FLOW && !isMobile() && !$("rv-composer").hidden && !$("rv-comment").value.trim()) {
        closeComposer();
        return;
      }
      dismissView();
    }
    if (FLOW && event && copyKeyWanted(event)) {
      event.preventDefault();
      copyPassage(copyable);
    }
  });
  if ($("rv-copy-quote")) {
    $("rv-copy-quote").addEventListener("click", function () {
      copyPassage(selection && selection.text);
      if (!$("rv-composer").hidden) { $("rv-comment").focus(); }
    });
  }
  $("rv-retarget-go").addEventListener("click", function () {
    if (!retarget || composerSend) { return; }
    fillComposer(retarget);
    $("rv-comment").focus();
  });
  if (window.visualViewport && window.visualViewport.addEventListener) {
    window.visualViewport.addEventListener("resize", scheduleViewport);
    window.visualViewport.addEventListener("scroll", scheduleViewport);
  }
  var mobileQuery = window.matchMedia ? window.matchMedia(MOBILE_QUERY) : null;
  if (mobileQuery && mobileQuery.addEventListener) {
    mobileQuery.addEventListener("change", function () {
      if (!mobileQuery.matches) { setMView("reading"); }
    });
  }
  setMView("reading");
  $("rv-live-go").addEventListener("click", reloadFrame);
  $("rv-filter-btn").addEventListener("click", function () { setFilterMenu(!filterMenuOpen, false); });
  $("rv-fmenu").addEventListener("keydown", function (event) {
    if (event.key === "Escape" && filterMenuOpen) {
      event.preventDefault();
      event.stopPropagation();
      setFilterMenu(false, true);
    }
  });
  document.addEventListener("click", function (event) {
    if (!filterMenuOpen) { return; }
    if (!$("rv-fmenu").contains(event.target)) { setFilterMenu(false, false); return; }
    if (!$("rv-people-field").contains(event.target)) { setPeopleList(false); }
  }, true);
  $("rv-fmenu").addEventListener("focusin", function (event) {
    if (!$("rv-people-field").contains(event.target)) { setPeopleList(false); }
  });
  $("rv-sort").value = threadOrder;
  $("rv-sort").addEventListener("change", function () {
    setThreadOrder($("rv-sort").value);
    renderThreads();
  });
  $("rv-status-filter").value = statusFilter;
  $("rv-status-filter").addEventListener("change", function () {
    setStatusFilter($("rv-status-filter").value, true);
    applyFilters();
  });
  $("rv-clear-filters").addEventListener("click", clearFilters);
  $("rv-people-search").addEventListener("focus", function () { setPeopleList(true); });
  $("rv-people-search").addEventListener("click", function () { setPeopleList(true); });
  $("rv-people-search").addEventListener("input", function () {
    peopleSearch = $("rv-people-search").value;
    if (peopleListOpen) { renderPeople(); } else { setPeopleList(true); }
  });

  /* ------------------------------------------------------------ start */

  /* A link straight to one thread: `/review#rv-thread-<id>` (the head's
     page — the composer posts to the head, so the link must not open an
     older version) is what a comment's creation result (`url`) and the chat
     agent's confirmation hand a reader. The threads load after the page, so
     the browser's own fragment jump finds nothing — focus it here, once,
     when they are in. */
  function focusThreadFromHash() {
    var hash = location.hash || "";
    var reply = /^#rv-reply-([A-Za-z0-9_-]+)$/.exec(hash);
    if (reply) {
      var owner = threads.filter(function (t) {
        return (t.replies || []).some(function (r) { return String(r.id) === reply[1]; });
      })[0];
      if (!owner) { return; }
      targetReplyId = reply[1];
      revealThread(owner);
      focusThread(owner.id);
      var row = $("rv-reply-" + reply[1]);
      if (row && row.scrollIntoView) { row.scrollIntoView({ block: "center" }); }
      return;
    }
    var match = /^#rv-thread-([A-Za-z0-9_-]+)$/.exec(hash);
    if (!match) { return; }
    var wanted = match[1];
    targetReplyId = null;
    var target = threads.filter(function (t) { return String(t.id) === wanted; })[0];
    if (!target) { return; }
    revealThread(target);
    focusThread(wanted);
  }

  window.addEventListener("hashchange", focusThreadFromHash);
  loadVersions().then(loadThreads).then(focusThreadFromHash);
  window.setInterval(pollLive, LIVE_INTERVAL_MS);
})();
