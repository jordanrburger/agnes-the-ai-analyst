/* =====================================================================
 * artifacts_list.js — the /artifacts list page (views, groups, my tags).
 *
 * The page is a server render (`app.web.router.artifacts_list_page`);
 * views, search, filters, sorting and paging are plain links / a GET form,
 * so everything here is an enhancement:
 *
 *   - remember the view and the "Shared with me" grouping in localStorage
 *     (the head snippet in artifacts.html restores them on the next
 *     visit, before first paint);
 *   - submit the sort select on change;
 *   - collapse/expand a group band;
 *   - edit the caller's private tags in place against
 *     `PUT /api/artifacts/{id}/tags`, then redraw that artifact's chips
 *     (it can appear under several groups) and the "My tags" folder list
 *     from `GET /api/artifacts/tags`.
 *
 * Every string that reaches the DOM goes through `textContent` or an
 * attribute setter — never innerHTML — because tags are user input.
 * The "New artifact" dialog lives in artifacts.js, untouched.
 * ===================================================================== */
(function () {
  "use strict";

  const page = document.querySelector(".art-list");
  if (!page) return;

  const VIEW_KEY = "agnes.artifacts.view";
  const GROUP_KEY = "agnes.artifacts.group";

  function store(key, value) {
    try { window.localStorage.setItem(key, value); } catch (_) { /* storage unavailable */ }
  }

  // ── Remember where the author is ────────────────────────────────────
  store(VIEW_KEY, page.dataset.artView || "all");
  if (page.dataset.artView === "shared") store(GROUP_KEY, page.dataset.artGroup || "group");
  // A click on a view/group link records the choice even if the page that
  // follows is served from cache.
  page.querySelectorAll("[data-view-link]").forEach(function (a) {
    a.addEventListener("click", function () { store(VIEW_KEY, a.dataset.viewLink); });
  });
  page.querySelectorAll("[data-group-link]").forEach(function (a) {
    a.addEventListener("click", function () { store(GROUP_KEY, a.dataset.groupLink); });
  });

  const LAYOUT_KEY = "agnes.artifacts.layout";
  const layoutButtons = page.querySelectorAll("[data-art-layout-btn]");
  function applyLayout(layout) {
    if (layout === "tiles") document.documentElement.setAttribute("data-art-layout", "tiles");
    else document.documentElement.removeAttribute("data-art-layout");
    layoutButtons.forEach(function (btn) {
      const on = btn.dataset.artLayoutBtn === layout;
      btn.classList.toggle("is-active", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }
  applyLayout(document.documentElement.getAttribute("data-art-layout") === "tiles" ? "tiles" : "list");
  layoutButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      applyLayout(btn.dataset.artLayoutBtn);
      store(LAYOUT_KEY, btn.dataset.artLayoutBtn);
    });
  });

  // ── Sort ─────────────────────────────────────────────────────────────
  page.querySelectorAll("select[data-autosubmit]").forEach(function (sel) {
    sel.addEventListener("change", function () { if (sel.form) sel.form.submit(); });
  });

  page.querySelectorAll("form.art-bar").forEach(function (form) {
    form.addEventListener("submit", function () {
      const search = form.querySelector("input[name=q]");
      const sort = form.querySelector("select[name=sort]");
      if (search && sort && search.value.trim() !== search.defaultValue.trim()) sort.disabled = true;
    });
  });

  // ── Group bands ──────────────────────────────────────────────────────
  page.querySelectorAll("[data-art-group-toggle]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      const group = btn.closest(".art-group");
      const collapsed = group.classList.toggle("is-collapsed");
      btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
    });
  });

  // ── Tags ─────────────────────────────────────────────────────────────
  function toast(kind, msg) {
    if (window.appToast) window.appToast({ kind: kind, msg: msg });
  }

  // ── Trash: Restore ───────────────────────────────────────────────────
  // Each trashed row an Editor may restore carries a Restore button
  // (`POST /api/artifacts/{id}/restore`, the same call as the detail
  // page's). On success every row for that artifact leaves the Trash view
  // (it can sit under several groups) and a toast confirms it; the restored
  // artifact comes back as a draft.
  page.addEventListener("click", async function (e) {
    const btn = e.target.closest("[data-restore-artifact]");
    if (!btn) return;
    const id = btn.dataset.restoreArtifact;
    const title = btn.dataset.restoreTitle || "the artifact";
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Restoring…";
    try {
      const res = await fetch("/api/artifacts/" + encodeURIComponent(id) + "/restore", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      if (!res.ok) {
        let msg = "Could not restore it (HTTP " + res.status + ")";
        try {
          const body = await res.json();
          const d = body && body.detail;
          if (d && typeof d === "object") msg = d.message || d.error || msg;
          else if (typeof d === "string" && d) msg = d;
        } catch (_) { /* non-JSON body */ }
        toast("error", msg);
        btn.disabled = false;
        btn.textContent = label;
        return;
      }
      page.querySelectorAll("tr[data-artifact-id]").forEach(function (tr) {
        if (tr.dataset.artifactId === id) tr.remove();
      });
      toast("success", "Restored “" + title + "” as a draft");
    } catch (err) {
      toast("error", "Could not restore it: " + (err && err.message ? err.message : err));
      btn.disabled = false;
      btn.textContent = label;
    }
  });

  /** This page's URL filtered to one tag (or to none), from page one. */
  function tagUrl(tag) {
    const url = new URL(window.location.href);
    url.searchParams.delete("offset");
    if (tag) url.searchParams.set("tag", tag); else url.searchParams.delete("tag");
    return url.pathname + "?" + url.searchParams.toString();
  }

  async function errorMessage(res) {
    try {
      const body = await res.json();
      const d = body && body.detail;
      if (d && typeof d === "object") return d.message || d.error || "Could not save the tags";
      if (typeof d === "string" && d) return d;
    } catch (_) { /* non-JSON body */ }
    return "Could not save the tags (HTTP " + res.status + ")";
  }

  async function saveTags(id, payload) {
    const res = await fetch("/api/artifacts/" + encodeURIComponent(id) + "/tags", {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      toast("error", await errorMessage(res));
      return null;
    }
    const body = await res.json();
    return body.tags || [];
  }

  function chip(tag) {
    const wrap = document.createElement("span");
    wrap.className = "art-tag";
    wrap.dataset.tag = tag;
    const link = document.createElement("a");
    link.className = "art-tag__link";
    link.href = tagUrl(tag);
    link.textContent = tag;
    const x = document.createElement("button");
    x.type = "button";
    x.className = "art-tag__x";
    x.dataset.tagRemove = tag;
    x.setAttribute("aria-label", "Remove tag " + tag);
    x.textContent = "×";
    wrap.append(link, x);
    return wrap;
  }

  /** Redraw every chip set of one artifact (it may be listed several times). */
  function drawChips(id, tags) {
    page.querySelectorAll('[data-tags-for="' + CSS.escape(id) + '"]').forEach(function (holder) {
      const add = holder.querySelector("[data-tag-edit]");
      holder.querySelectorAll(".art-tag, .art-tag-input").forEach(function (el) { el.remove(); });
      tags.forEach(function (t) { holder.insertBefore(chip(t), add); });
      if (add) add.hidden = false;
    });
  }

  async function refreshTagNav() {
    const list = document.getElementById("art-tagnav-list");
    const datalist = document.getElementById("art-my-tags");
    if (!list) return;
    let rows;
    try {
      const res = await fetch("/api/artifacts/tags", { credentials: "same-origin" });
      if (!res.ok) return;
      rows = (await res.json()).data || [];
    } catch (_) { return; }
    const active = new URL(window.location.href).searchParams.get("tag");
    list.querySelectorAll("li:not(:first-child)").forEach(function (li) { li.remove(); });
    if (datalist) datalist.replaceChildren();
    rows.forEach(function (r) {
      const li = document.createElement("li");
      const a = document.createElement("a");
      a.className = "art-tagnav__item" + (r.tag === active ? " is-active" : "");
      a.href = tagUrl(r.tag);
      const name = document.createElement("span");
      name.textContent = r.tag;
      const n = document.createElement("span");
      n.className = "art-tagnav__n";
      n.textContent = String(r.count);
      a.append(name, n);
      li.append(a);
      list.append(li);
      if (datalist) {
        const opt = document.createElement("option");
        opt.value = r.tag;
        datalist.append(opt);
      }
    });
    const hint = document.getElementById("art-tagnav-hint");
    if (hint) hint.hidden = rows.length > 0;
  }

  async function apply(id, payload) {
    const tags = await saveTags(id, payload);
    if (tags === null) return;
    drawChips(id, tags);
    refreshTagNav();
  }

  function openEditor(btn) {
    const id = btn.dataset.tagEdit;
    const input = document.createElement("input");
    input.type = "text";
    input.className = "art-tag-input";
    input.setAttribute("list", "art-my-tags");
    input.setAttribute("maxlength", "40");
    input.setAttribute("aria-label", "New tag");
    input.placeholder = "tag, Enter to add";
    btn.hidden = true;
    btn.parentNode.insertBefore(input, btn);
    input.focus();

    let done = false;
    function close() {
      if (done) return;
      done = true;
      input.remove();
      btn.hidden = false;
    }
    input.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") { ev.preventDefault(); close(); btn.focus(); }
      if (ev.key === "Enter") {
        ev.preventDefault();
        const value = input.value.trim();
        if (!value) { close(); return; }
        done = true;
        input.disabled = true;
        apply(id, { add: [value] }).finally(function () {
          input.remove();
          btn.hidden = false;
          btn.focus();
        });
      }
    });
    input.addEventListener("blur", function () { setTimeout(close, 150); });
  }

  page.addEventListener("click", function (ev) {
    const edit = ev.target.closest("[data-tag-edit]");
    if (edit) { openEditor(edit); return; }
    const remove = ev.target.closest("[data-tag-remove]");
    if (remove) {
      const holder = remove.closest("[data-tags-for]");
      if (holder) apply(holder.dataset.tagsFor, { remove: [remove.dataset.tagRemove] });
    }
  });
})();

(function previewBanner() {
  const banner = document.getElementById("preview-banner");
  if (!banner) return;
  const key = "agnes.preview_banner." + banner.dataset.previewKey + ".v1";
  try {
    if (window.localStorage.getItem(key)) { banner.hidden = true; return; }
  } catch (e) {}
  const btn = document.getElementById("preview-banner-dismiss");
  if (!btn) return;
  btn.addEventListener("click", function () {
    try { window.localStorage.setItem(key, "1"); } catch (e) {}
    banner.hidden = true;
  });
})();
