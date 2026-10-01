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

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  function say(message) {
    statusEl.textContent = message || "";
  }

  function row(item, groupKey) {
    var li = el("li", "pd-links-item");
    var a = el("a", "pd-links-item__title", item.title);
    a.href = "/artifacts/" + encodeURIComponent(item.id);
    li.appendChild(a);
    var meta = item.status === "final" ? "final" : item.status === "draft" ? "draft" : "";
    if (groupKey !== "related" && item.source_version) {
      meta = (meta ? meta + " · " : "") + "v" + item.source_version;
    }
    if (meta) li.appendChild(el("span", "pd-links-item__meta", meta));
    if (canManage && groupKey === "related") {
      var remove = el("button", "btn btn-secondary btn-sm", "Remove");
      remove.type = "button";
      remove.addEventListener("click", function () {
        unlink(item.id);
      });
      li.appendChild(remove);
    }
    return li;
  }

  function render(data) {
    listEl.textContent = "";
    groups.forEach(function (group) {
      var items = data[group.key] || [];
      var section = el("div", "pd-links-group");
      section.appendChild(el("h4", "pd-links-group__title", group.label));
      if (!items.length) {
        section.appendChild(el("p", "pd-note", group.empty));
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

  function link(targetId) {
    say("");
    return fetch(base + "/related", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target: targetId }),
    }).then(function (res) {
      if (!res.ok) return errorText(res).then(say);
      return load().then(function () {
        document.dispatchEvent(new CustomEvent("artifact-links-changed"));
      });
    });
  }

  function unlink(targetId) {
    say("");
    return fetch(base + "/related/" + encodeURIComponent(targetId), {
      method: "DELETE",
      credentials: "same-origin",
    }).then(function (res) {
      if (!res.ok) return errorText(res).then(say);
      return load().then(function () {
        document.dispatchEvent(new CustomEvent("artifact-links-changed"));
      });
    });
  }

  var input = document.getElementById("pd-links-search");
  var results = document.getElementById("pd-links-results");
  var timer = null;

  function showResults(rows) {
    results.textContent = "";
    rows
      .filter(function (r) {
        return r.id !== id;
      })
      .forEach(function (r) {
        var li = el("li", "pd-links-result");
        var pick = el("button", "btn btn-secondary btn-sm", r.title);
        pick.type = "button";
        pick.addEventListener("click", function () {
          results.textContent = "";
          input.value = "";
          link(r.id);
        });
        li.appendChild(pick);
        results.appendChild(li);
      });
  }

  if (canManage && input) {
    input.addEventListener("input", function () {
      clearTimeout(timer);
      var q = input.value.trim();
      if (q.length < 2) {
        results.textContent = "";
        return;
      }
      timer = setTimeout(function () {
        fetch("/api/artifacts?limit=8&q=" + encodeURIComponent(q), { credentials: "same-origin" })
          .then(function (res) {
            return res.ok ? res.json() : { data: [] };
          })
          .then(function (body) {
            showResults(body.data || []);
          });
      }, 250);
    });
  }

  load();
})();
