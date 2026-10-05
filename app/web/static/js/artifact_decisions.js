(function () {
  "use strict";

  var root = document.getElementById("pd-decisions-root");
  if (!root) return;

  var base = root.dataset.base;
  var canWrite = root.dataset.canWrite === "true";
  var decisionsUrl = base + "/decisions";

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function toast(kind, msg) {
    if (window.appToast) window.appToast({ kind: kind, msg: msg });
  }

  async function api(method, url, payload) {
    var opts = { method: method, credentials: "same-origin", headers: {} };
    if (payload !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(payload);
    }
    return fetch(url, opts);
  }

  async function errorOf(res, fallback) {
    var body = null;
    try {
      body = await res.json();
    } catch (_) {
      body = null;
    }
    var detail = body && body.detail;
    if (detail && typeof detail === "object") {
      return (detail.message || detail.error || fallback) + (detail.hint ? " (" + detail.hint + ")" : "");
    }
    if (typeof detail === "string" && detail) return detail;
    return fallback + " (HTTP " + res.status + ")";
  }

  function renderMarkdown(node, text) {
    var md = window.AgnesIssueMarkdown;
    if (!md || !md.render) return;
    node.replaceChildren(md.render(text || ""));
    node.classList.add("is-rendered");
  }

  function renderMarkdownIn(scope) {
    scope.querySelectorAll("[data-md]").forEach(function (node) {
      renderMarkdown(node, node.textContent);
    });
  }

  renderMarkdownIn(root);

  async function refreshDecisions() {
    var res = await fetch(window.location.pathname + window.location.search, {
      credentials: "same-origin",
      headers: { Accept: "text/html" },
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    var doc = new DOMParser().parseFromString(await res.text(), "text/html");
    var freshBody = doc.getElementById("pd-decisions-body");
    var body = document.getElementById("pd-decisions-body");
    if (!freshBody || !body) throw new Error("decisions card missing");
    body.replaceChildren.apply(body, Array.prototype.slice.call(document.importNode(freshBody, true).childNodes));
    renderMarkdownIn(body);
    var freshStatus = doc.querySelector("#pd-decisions [data-section-status]");
    var status = document.querySelector("#pd-decisions [data-section-status]");
    if (freshStatus && status) status.textContent = freshStatus.textContent;
    document.dispatchEvent(new CustomEvent("artifact-links-changed"));
  }

  function keepCardInView() {
    var card = document.getElementById("pd-decisions");
    if (!card) return;
    var bar = document.querySelector(".pd-stickybar__inner");
    var offset = bar ? bar.offsetHeight + 8 : 0;
    var rect = card.getBoundingClientRect();
    var fullyVisible = rect.top >= offset && rect.bottom <= window.innerHeight;
    var topInView = rect.top >= offset && rect.top < window.innerHeight / 2;
    if (fullyVisible || (rect.height > window.innerHeight - offset && topInView)) return;
    card.style.scrollMarginTop = offset + "px";
    card.scrollIntoView({ block: "start", behavior: "smooth" });
  }

  async function refreshAfterChange(message) {
    toast("success", message);
    try {
      await refreshDecisions();
      keepCardInView();
    } catch (_) {
      window.location.reload();
    }
  }

  root.addEventListener("click", function (event) {
    var link = event.target.closest("[data-jump-decision]");
    if (!link) return;
    event.preventDefault();
    var row = root.querySelector('.pd-decision[data-decision-id="' + link.dataset.jumpDecision + '"]');
    if (!row) return;
    var details = row.querySelector("details");
    if (details) details.open = true;
    row.classList.add("is-focus");
    row.scrollIntoView({ block: "center", behavior: "smooth" });
    setTimeout(function () {
      row.classList.remove("is-focus");
    }, 2000);
  });

  if (!canWrite) return;

  var errBox = document.getElementById("pd-decision-err");
  var form = document.getElementById("pd-decision-form");
  var formTitle = document.getElementById("pd-decision-form-title");
  var fields = {
    title: document.getElementById("pd-decision-title"),
    outcome: document.getElementById("pd-decision-outcome"),
    by: document.getElementById("pd-decision-by"),
    at: document.getElementById("pd-decision-at"),
    version: document.getElementById("pd-decision-version"),
    statement: document.getElementById("pd-decision-statement"),
    rationale: document.getElementById("pd-decision-rationale"),
    supersedes: document.getElementById("pd-decision-supersedes"),
    sourcesField: document.getElementById("pd-decision-sources-field"),
    sources: document.getElementById("pd-decision-sources"),
  };
  var saveBtn = document.getElementById("pd-decision-save");
  var draftsBox = document.getElementById("pd-decision-drafts");
  var draftsList = document.getElementById("pd-decision-drafts-list");
  var suggestBtn = document.getElementById("pd-decision-suggest");
  var suggestVersion = document.getElementById("pd-decision-suggest-version");
  var editing = null;
  var initialDate = "";
  var presetSources = [];
  var shownSources = [];

  function showErr(message) {
    errBox.textContent = message || "";
    errBox.hidden = !message;
  }

  function supersedeCandidates(ownId, currentId) {
    var out = [];
    root.querySelectorAll(".pd-decision").forEach(function (row) {
      var id = row.dataset.decisionId;
      var selectable = row.dataset.outcome === "accepted" && row.dataset.superseded !== "true" && id !== ownId;
      if (selectable || id === currentId) {
        out.push({ id: id, title: row.querySelector(".pd-decision__title").textContent });
      }
    });
    return out;
  }

  function fillSupersedes(ownId, currentId) {
    fields.supersedes.replaceChildren();
    var none = el("option", null, "Nothing");
    none.value = "";
    fields.supersedes.appendChild(none);
    supersedeCandidates(ownId, currentId).forEach(function (candidate) {
      var option = el("option", null, candidate.title);
      option.value = candidate.id;
      fields.supersedes.appendChild(option);
    });
    fields.supersedes.value = currentId || "";
  }

  function clip(text, max) {
    var value = String(text || "").trim();
    return value.length > max ? value.slice(0, max).trimEnd() + "…" : value;
  }

  function threadStatus(thread) {
    if (thread.status === "addressed") {
      return thread.addressed_in_version ? "addressed in v" + thread.addressed_in_version : "addressed";
    }
    return thread.status || "";
  }

  function renderThreadDetail(thread) {
    var box = el("div", "pd-thread");
    var meta = [thread.author_name, thread.version_number ? "v" + thread.version_number : "", threadStatus(thread)];
    box.appendChild(
      el(
        "div",
        "pd-decision__srcmeta",
        meta
          .filter(function (part) {
            return part;
          })
          .join(" · "),
      ),
    );
    var quote = thread.selector && thread.selector.exact;
    if (quote) box.appendChild(el("blockquote", "pd-thread__quote", clip(quote, 300)));
    if (thread.body) box.appendChild(el("div", "pd-thread__body", clip(thread.body, 300)));
    if (thread.status_note) box.appendChild(el("div", "pd-decision__srcmeta", "Editor's note: " + clip(thread.status_note, 300)));
    if (thread.url) {
      var link = el("a", "pd-thread__link", "Open the thread");
      link.href = thread.url;
      box.appendChild(link);
    }
    return box;
  }

  async function loadThreads() {
    try {
      var res = await api("GET", base + "/comments");
      if (!res.ok) return [];
      var body = await res.json();
      return body.data || [];
    } catch (_) {
      return [];
    }
  }

  function commentLabel(thread) {
    var label = thread.title || (thread.selector && thread.selector.exact) || thread.body || "comment";
    label = String(label).replace(/\s+/g, " ").slice(0, 80);
    return label + " — v" + thread.version_number + ", " + thread.status;
  }

  async function fillSources(selected) {
    fields.sources.replaceChildren();
    fields.sourcesField.hidden = true;
    shownSources = [];
    var all = await loadThreads();
    var threads = all.filter(function (thread, index) {
      return index < 50 || selected.indexOf(thread.id) !== -1;
    });
    if (!threads.length) return;
    threads.forEach(function (thread) {
      var row = el("div", "pd-decision-form__sourcerow");
      var label = el("label", "pd-decision-form__source");
      var box = document.createElement("input");
      box.type = "checkbox";
      box.value = thread.id;
      shownSources.push(thread.id);
      box.checked = selected.indexOf(thread.id) !== -1;
      label.appendChild(box);
      label.appendChild(el("span", null, commentLabel(thread)));
      var toggle = el("button", "btn btn-link btn-sm pd-decision-form__srctoggle", "Show");
      toggle.type = "button";
      var detail = null;
      toggle.addEventListener("click", function () {
        if (!detail) {
          detail = renderThreadDetail(thread);
          row.appendChild(detail);
          toggle.textContent = "Hide";
          return;
        }
        detail.hidden = !detail.hidden;
        toggle.textContent = detail.hidden ? "Show" : "Hide";
      });
      row.appendChild(label);
      row.appendChild(toggle);
      fields.sources.appendChild(row);
    });
    fields.sourcesField.hidden = false;
  }

  function checkedSources() {
    var checked = Array.prototype.map.call(fields.sources.querySelectorAll("input:checked"), function (box) {
      return box.value;
    });
    var kept = presetSources.filter(function (id) {
      return shownSources.indexOf(id) === -1;
    });
    return checked.concat(kept);
  }

  function openForm(decision) {
    showErr("");
    editing = decision && decision.id ? decision.id : null;
    var values = decision || {};
    formTitle.textContent = editing ? "Edit decision" : "Record a decision";
    fields.title.value = values.title || "";
    fields.outcome.value = values.outcome || "accepted";
    fields.by.value = values.decided_by_name || "";
    initialDate = values.decided_at ? String(values.decided_at).slice(0, 10) : "";
    fields.at.value = initialDate;
    fields.version.value = values.version_number ? String(values.version_number) : "";
    fields.statement.value = values.statement || "";
    fields.rationale.value = values.rationale || "";
    fillSupersedes(editing, values.supersedes_id || "");
    presetSources = (values.source_thread_ids || []).slice();
    fillSources(presetSources);
    form.hidden = false;
    fields.title.focus();
  }

  function closeForm() {
    form.hidden = true;
    editing = null;
    showErr("");
  }

  function payload() {
    var data = {
      title: fields.title.value.trim(),
      statement: fields.statement.value,
      rationale: fields.rationale.value,
      outcome: fields.outcome.value,
      version_number: fields.version.value ? parseInt(fields.version.value, 10) : null,
      supersedes_id: fields.supersedes.value || null,
      source_thread_ids: checkedSources(),
      decided_by_name: fields.by.value.trim() || null,
    };
    if (fields.at.value && (!editing || fields.at.value !== initialDate)) data.decided_at = fields.at.value;
    if (!editing) {
      Object.keys(data).forEach(function (key) {
        if (data[key] === null) delete data[key];
      });
    }
    return data;
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    showErr("");
    if (!fields.title.value.trim()) {
      showErr("Give the decision a title.");
      return;
    }
    saveBtn.disabled = true;
    try {
      var res = editing
        ? await api("PATCH", decisionsUrl + "/" + encodeURIComponent(editing), payload())
        : await api("POST", decisionsUrl, payload());
      if (!res.ok) {
        showErr(await errorOf(res, "Could not save the decision"));
        return;
      }
      closeForm();
      await refreshAfterChange("Decision saved");
      document.getElementById("pd-decision-new").focus({ preventScroll: true });
    } catch (e) {
      showErr("Request failed: " + (e && e.message ? e.message : e));
    } finally {
      saveBtn.disabled = false;
    }
  });

  document.getElementById("pd-decision-cancel").addEventListener("click", closeForm);
  document.getElementById("pd-decision-new").addEventListener("click", function () {
    openForm(null);
  });

  root.addEventListener("click", async function (event) {
    var button = event.target.closest("[data-decision-action]");
    if (!button) return;
    var id = button.dataset.decisionId;
    showErr("");
    if (button.dataset.decisionAction === "edit") {
      var res = await api("GET", decisionsUrl + "/" + encodeURIComponent(id));
      if (!res.ok) {
        showErr(await errorOf(res, "Could not load the decision"));
        return;
      }
      var row = await res.json();
      row.source_thread_ids = (row.source_threads || [])
        .filter(function (source) {
          return source.available;
        })
        .map(function (source) {
          return source.id;
        });
      openForm(row);
      form.scrollIntoView({ block: "nearest", behavior: "smooth" });
      return;
    }
    if (button.dataset.decisionAction === "delete") {
      if (!window.confirm("Delete this decision? The record of it is lost.")) return;
      var del = await api("DELETE", decisionsUrl + "/" + encodeURIComponent(id));
      if (!del.ok) {
        showErr(await errorOf(del, "Could not delete the decision"));
        return;
      }
      await refreshAfterChange("Decision deleted");
    }
  });

  function renderDraft(draft, version, threadsById) {
    var item = el("li", "pd-decision pd-decision-draft");
    var head = el("div", "pd-decision__summary");
    head.appendChild(el("span", "pd-decision__title", draft.title));
    var badges = el("span", "pd-decision__badges");
    var tone = { accepted: "badge--success", rejected: "badge--danger", deferred: "badge--warn" }[draft.outcome] || "";
    badges.appendChild(el("span", "badge " + tone, draft.outcome));
    head.appendChild(badges);
    item.appendChild(head);
    if (draft.statement) item.appendChild(el("div", "pd-decision__md", draft.statement));
    if (draft.rationale) item.appendChild(el("div", "pd-decision__note", draft.rationale));
    if (draft.source_thread_ids && draft.source_thread_ids.length) {
      var count = draft.source_thread_ids.length;
      var sources = el("details", "pd-draft-sources");
      sources.appendChild(el("summary", "pd-decision__srcmeta", "Based on " + count + (count === 1 ? " comment" : " comments")));
      draft.source_thread_ids.forEach(function (id) {
        var thread = threadsById[id];
        sources.appendChild(thread ? renderThreadDetail(thread) : el("div", "pd-decision__srcmeta", "Source details unavailable"));
      });
      item.appendChild(sources);
    }
    var actions = el("div", "pd-form-row");
    var use = el("button", "btn btn-primary btn-sm", "Review and accept");
    use.type = "button";
    use.addEventListener("click", function () {
      openForm(Object.assign({}, draft, { version_number: version }));
      item.remove();
      draftsBox.hidden = !draftsList.children.length;
      form.scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
    var discard = el("button", "btn btn-secondary btn-sm", "Discard");
    discard.type = "button";
    discard.addEventListener("click", function () {
      item.remove();
      draftsBox.hidden = !draftsList.children.length;
    });
    actions.appendChild(use);
    actions.appendChild(discard);
    item.appendChild(actions);
    return item;
  }

  if (suggestBtn) {
    suggestBtn.addEventListener("click", async function () {
      showErr("");
      var number = suggestVersion.value;
      var label = suggestBtn.textContent;
      suggestBtn.disabled = true;
      suggestBtn.textContent = "Reading v" + number + "...";
      try {
        var res = await api("POST", base + "/versions/" + encodeURIComponent(number) + "/decision-suggestions", {});
        if (!res.ok) {
          showErr(await errorOf(res, "Could not get suggestions"));
          return;
        }
        var body = await res.json();
        var threadsById = {};
        if ((body.drafts || []).some(function (draft) { return (draft.source_thread_ids || []).length; })) {
          (await loadThreads()).forEach(function (thread) {
            threadsById[thread.id] = thread;
          });
        }
        draftsList.replaceChildren();
        (body.drafts || []).forEach(function (draft) {
          draftsList.appendChild(renderDraft(draft, body.version, threadsById));
        });
        if (!(body.drafts || []).length) {
          showErr("The model found no decision to propose for v" + number + ".");
        }
        draftsBox.hidden = !draftsList.children.length;
      } catch (e) {
        showErr("Request failed: " + (e && e.message ? e.message : e));
      } finally {
        suggestBtn.disabled = false;
        suggestBtn.textContent = label;
      }
    });
  }
})();
