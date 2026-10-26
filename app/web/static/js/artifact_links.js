(function () {
  "use strict";

  var root = document.getElementById("pd-links-panel");
  if (!root) return;
  var id = root.getAttribute("data-artifact-id");
  var canManage = root.getAttribute("data-can-manage") === "true";
  var base = "/api/artifacts/" + encodeURIComponent(id);
  var groups = [
    { key: "related", label: "Related", empty: "Nothing linked yet." },
    { key: "references", label: "References", empty: "This document links to no other artifact." },
    { key: "referenced_by", label: "Referenced by", empty: "No other artifact links here." },
  ];
  var listEl = document.getElementById("pd-links-list");
  var statusEl = document.getElementById("pd-links-status");
  var relatedIds = [];

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function say(message) {
    statusEl.textContent = message || "";
  }

  function chip(status) {
    if (status !== "final" && status !== "draft") return null;
    return el("span", "pd-chip pd-chip--" + status, status === "final" ? "Final" : "Draft");
  }

  function row(item, groupKey) {
    var li = el("li", "pd-links-item");
    var dot = el("span", "pd-links-item__dot" + (item.status === "draft" ? " is-draft" : ""));
    dot.setAttribute("aria-hidden", "true");
    li.appendChild(dot);
    var a = el("a", "pd-links-item__title", item.title);
    a.href = "/artifacts/" + encodeURIComponent(item.id);
    li.appendChild(a);
    var meta = el("span", "pd-links-item__meta");
    var c = chip(item.status);
    if (c) meta.appendChild(c);
    var showVersion = groupKey !== "related" && item.source_version;
    meta.appendChild(el("span", "pd-links-item__version", showVersion ? "v" + item.source_version : ""));
    li.appendChild(meta);
    if (canManage && groupKey === "related") {
      var remove = el("button", "pd-links-item__remove", "×");
      remove.type = "button";
      remove.setAttribute("aria-label", "Remove link to " + item.title);
      remove.title = "Remove link";
      remove.addEventListener("click", function () {
        unlink(item.id);
      });
      li.appendChild(remove);
    } else {
      li.appendChild(el("span", "pd-links-item__slot"));
    }
    return li;
  }

  function render(data) {
    relatedIds = (data.related || []).map(function (r) {
      return r.id;
    });
    listEl.textContent = "";
    groups.forEach(function (group) {
      var items = data[group.key] || [];
      var section = el("div", "pd-links-group");
      var head = el("h4", "pd-links-group__title", group.label + " · " + items.length);
      section.appendChild(head);
      if (!items.length) {
        section.appendChild(el("p", "pd-links-group__empty", group.empty));
      } else {
        var ul = el("ul", "pd-links-items");
        items.forEach(function (item) {
          ul.appendChild(row(item, group.key));
        });
        section.appendChild(ul);
      }
      listEl.appendChild(section);
    });
  }

  function load() {
    return fetch(base + "/links", { credentials: "same-origin" })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(render)
      .catch(function () {
        say("Could not load the links.");
      });
  }

  function errorText(res) {
    return res
      .json()
      .then(function (body) {
        var d = body && body.detail;
        return (d && (d.message || d.error)) || "HTTP " + res.status;
      })
      .catch(function () {
        return "HTTP " + res.status;
      });
  }

  function changed() {
    return load().then(function () {
      document.dispatchEvent(new CustomEvent("artifact-links-changed"));
    });
  }

  function link(targetId) {
    say("");
    return fetch(base + "/related", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: targetId }),
    }).then(function (res) {
      if (!res.ok) return errorText(res).then(say);
      return changed();
    });
  }

  function unlink(targetId) {
    say("");
    return fetch(base + "/related/" + encodeURIComponent(targetId), {
      method: "DELETE",
      credentials: "same-origin",
    }).then(function (res) {
      if (!res.ok) return errorText(res).then(say);
      return changed();
    });
  }

  var input = document.getElementById("pd-links-search");
  var results = document.getElementById("pd-links-results");
  var timer = null;

  function closeResults() {
    results.textContent = "";
    results.hidden = true;
    input.setAttribute("aria-expanded", "false");
  }

  function showResults(rows) {
    results.textContent = "";
    var shown = rows.filter(function (r) {
      return r.id !== id && relatedIds.indexOf(r.id) < 0;
    }).slice(0, 8);
    if (!shown.length) {
      var none = el("li", "pd-links-result pd-links-result--none", "No matching artifact");
      none.setAttribute("role", "presentation");
      results.appendChild(none);
    }
    shown.forEach(function (r) {
      var li = el("li", "pd-links-result");
      li.setAttribute("role", "presentation");
      var pick = el("button", "pd-links-result__pick");
      pick.type = "button";
      pick.setAttribute("role", "option");
      pick.appendChild(el("span", "pd-links-result__title", r.title));
      var c = chip(r.status);
      if (c) pick.appendChild(c);
      pick.appendChild(el("span", "pd-links-result__add", "Add"));
      pick.addEventListener("click", function () {
        input.value = "";
        closeResults();
        link(r.id);
      });
      li.appendChild(pick);
      results.appendChild(li);
    });
    results.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  function options() {
    return Array.prototype.slice.call(results.querySelectorAll(".pd-links-result__pick"));
  }

  if (canManage && input) {
    input.addEventListener("input", function () {
      clearTimeout(timer);
      var q = input.value.trim();
      if (q.length < 2) {
        closeResults();
        return;
      }
      timer = setTimeout(function () {
        fetch("/api/artifacts?include_trashed=false&limit=25&q=" + encodeURIComponent(q), { credentials: "same-origin" })
          .then(function (res) {
            return res.ok ? res.json() : { data: [] };
          })
          .then(function (body) {
            showResults(body.data || []);
          });
      }, 250);
    });

    input.addEventListener("keydown", function (evt) {
      var list = options();
      if (evt.key === "ArrowDown" && list.length) {
        evt.preventDefault();
        list[0].focus();
      } else if (evt.key === "Escape") {
        closeResults();
      }
    });

    results.addEventListener("keydown", function (evt) {
      var list = options();
      var at = list.indexOf(document.activeElement);
      if (evt.key === "ArrowDown") {
        evt.preventDefault();
        if (at < list.length - 1) list[at + 1].focus();
      } else if (evt.key === "ArrowUp") {
        evt.preventDefault();
        if (at > 0) list[at - 1].focus();
        else input.focus();
      } else if (evt.key === "Escape") {
        evt.preventDefault();
        closeResults();
        input.focus();
      }
    });

    document.addEventListener("click", function (evt) {
      if (results.hidden) return;
      if (evt.target === input || results.contains(evt.target)) return;
      closeResults();
    });
  }

  load();
})();
