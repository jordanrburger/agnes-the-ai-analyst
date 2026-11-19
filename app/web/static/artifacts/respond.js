(function () {
  "use strict";

  function base64UrlToText(value) {
    var padded = String(value).replace(/-/g, "+").replace(/_/g, "/");
    while (padded.length % 4) { padded += "="; }
    var binary = window.atob(padded);
    var percent = "";
    for (var i = 0; i < binary.length; i++) {
      percent += "%" + ("0" + binary.charCodeAt(i).toString(16)).slice(-2);
    }
    return decodeURIComponent(percent);
  }

  var HEX32 = /^[0-9a-f]{32}$/;
  var PAGE = /^[A-Za-z0-9_-]{1,128}$/;

  function validFields(fields) {
    if (!fields || typeof fields !== "object" || Array.isArray(fields)) { return false; }
    var keys = Object.keys(fields);
    return keys.length <= 200 && keys.every(function (key) {
      return key.length > 0 && key.length <= 256 && typeof fields[key] === "string" && HEX32.test(fields[key]);
    });
  }

  function decodePayload(fragment) {
    var raw = String(fragment || "").replace(/^#/, "");
    if (!raw) { return null; }
    try {
      var data = JSON.parse(base64UrlToText(raw));
      if (!data || typeof data !== "object" || data.v !== 1) { return null; }
      if (typeof data.body !== "string" || !data.body.trim()) { return null; }
      if (data.title !== null && data.title !== undefined && typeof data.title !== "string") { return null; }
      if (data.version !== null && data.version !== undefined && (typeof data.version !== "number" || data.version % 1 !== 0)) {
        return null;
      }
      var answer = {
        title: data.title || null,
        body: data.body,
        version: typeof data.version === "number" ? data.version : null
      };
      if (data.ref !== undefined) {
        if (typeof data.ref !== "string" || !HEX32.test(data.ref) || answer.version === null) { return null; }
        if (data.page !== undefined && data.page !== "" && (typeof data.page !== "string" || !PAGE.test(data.page))) { return null; }
        if (data.fields !== undefined && !validFields(data.fields)) { return null; }
        answer.ref = data.ref;
        answer.page = data.page || "";
        if (data.fields !== undefined) { answer.fields = data.fields; }
      }
      return answer;
    } catch (err) {
      return null;
    }
  }

  function openLinksOutside(fragment) {
    fragment.querySelectorAll("a[href]").forEach(function (link) {
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener noreferrer");
    });
  }

  function renderPreview(container, answer) {
    container.textContent = "";
    if (answer.title) {
      var heading = document.createElement("p");
      heading.className = "rs-title";
      heading.textContent = answer.title;
      container.appendChild(heading);
    }
    var body = document.createElement("div");
    if (window.AgnesMarkdown) {
      body.innerHTML = window.AgnesMarkdown.render(answer.body, openLinksOutside, { breaks: true });
    } else {
      body.textContent = answer.body;
    }
    container.appendChild(body);
  }

  function request(answer, reader) {
    var body = { title: answer.title, body: answer.body, version: answer.version };
    var headers = { "content-type": "application/json", "accept": "application/json" };
    if (answer.ref) {
      body.ref = answer.ref;
      body.page = answer.page;
      if (answer.fields) { body.fields = answer.fields; }
      headers["x-agnes-draft-reader"] = reader;
    }
    return { method: "POST", credentials: "same-origin", headers: headers, body: JSON.stringify(body) };
  }

  var REFUSALS = {
    version_unavailable: "This version of the document no longer takes answers. Your answers are still kept on the page.",
    ref_conflict: "This answer was already sent with different content. Send it again from the page.",
    reader_mismatch: "You signed in as someone else since the page was opened. Reload the page and send again.",
    sign_in_required: "You are no longer signed in here. Sign in again on the page and send from there."
  };

  window.AgnesRespondCore = { decodePayload: decodePayload, renderPreview: renderPreview, request: request };

  var root = document.getElementById("rs-root");
  if (!root) { return; }

  var share = root.getAttribute("data-share") || "";
  var maxBytes = parseInt(root.getAttribute("data-max-bytes") || "0", 10);
  var ready = root.getAttribute("data-state") === "ready";
  var reader = root.getAttribute("data-reader") || "";
  var fragment = window.location.hash;
  if (fragment) {
    window.history.replaceState(null, "", window.location.pathname);
  }

  function byId(id) { return document.getElementById(id); }
  function show(id, text) {
    var node = byId(id);
    if (!node) { return; }
    if (text !== undefined) { node.textContent = text; }
    node.hidden = false;
  }

  byId("rs-cancel").addEventListener("click", function () { window.close(); });

  if (!ready) { return; }

  var answer = decodePayload(fragment);
  if (!answer) {
    show("rs-error");
    return;
  }
  if (maxBytes && new Blob([answer.body]).size > maxBytes) {
    show("rs-error", "This answer is too long to send.");
    return;
  }
  renderPreview(byId("rs-preview"), answer);
  byId("rs-preview").hidden = false;
  if (answer.ref && !reader) {
    show("rs-status", REFUSALS.sign_in_required);
    return;
  }

  var send = byId("rs-send");
  send.hidden = false;
  send.addEventListener("click", function () {
    send.disabled = true;
    byId("rs-status").hidden = true;
    fetch("/p/" + encodeURIComponent(share) + "/responses", request(answer, reader)).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) {
          var code = data && typeof data.error === "string" ? data.error : "";
          throw new Error(REFUSALS[code] || (data && data.message) || "The answer could not be saved (" + response.status + ").");
        }
        byId("rs-lead").hidden = true;
        send.hidden = true;
        show("rs-done");
        window.setTimeout(function () { window.close(); }, 2500);
      });
    }).catch(function (error) {
      send.disabled = false;
      show("rs-status", error.message);
    });
  });
})();
