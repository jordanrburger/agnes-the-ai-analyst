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
      return {
        title: data.title || null,
        body: data.body,
        version: typeof data.version === "number" ? data.version : null
      };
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

  window.AgnesRespondCore = { decodePayload: decodePayload, renderPreview: renderPreview };

  var root = document.getElementById("rs-root");
  if (!root) { return; }

  var share = root.getAttribute("data-share") || "";
  var maxBytes = parseInt(root.getAttribute("data-max-bytes") || "0", 10);
  var ready = root.getAttribute("data-state") === "ready";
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

  var send = byId("rs-send");
  send.hidden = false;
  send.addEventListener("click", function () {
    send.disabled = true;
    byId("rs-status").hidden = true;
    fetch("/p/" + encodeURIComponent(share) + "/responses", {
      method: "POST",
      credentials: "same-origin",
      headers: { "content-type": "application/json", "accept": "application/json" },
      body: JSON.stringify({ title: answer.title, body: answer.body, version: answer.version })
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) {
          throw new Error((data && data.message) || "The answer could not be saved (" + response.status + ").");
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
