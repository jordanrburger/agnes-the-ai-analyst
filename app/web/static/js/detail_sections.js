/* detail_sections.js — collapsible detail sections + the "show more" list pager.
 *
 * Companion to two macros in templates/macros/_detail.html:
 *
 *   section_open(…, collapse='key', status='…', collapsed=bool)
 *     The whole title row is a <button aria-expanded>. Clicking it toggles
 *     `.is-collapsed` on the section (CSS hides everything but the title) and
 *     remembers the choice per viewer in localStorage under ONE key per panel
 *     ("agnes.section.<key>") — not per entity: a reader who folds Versions
 *     away wants it folded on every artifact. A stored choice overrides the
 *     server default; an unreadable storage (private mode, quota) just means
 *     the default applies. Navigating to an anchor inside a collapsed
 *     section (a "Change data" link, `#pd-access`) opens it first.
 *
 *   more_pager(list_id, total, shown)
 *     One pattern for every long list on a page: the first rows show, the
 *     rest render `hidden data-paged-out`, and a pager offers "Show N more ·
 *     Show all (N)". A server-rendered list ships the markup; a list a script
 *     fills calls `AgnesDetailSections.paginate(parent)` after rendering,
 *     which produces the identical markup.
 *
 *   [data-sections-all="open"|"closed"]
 *     A button that opens or folds every collapsible section at once
 *     (`setAll`), storing each section's choice as a manual click does.
 *
 * Exposes window.AgnesDetailSections = { paginate, setStatus, expand, setAll }.
 */
(function () {
  "use strict";

  const STORE_PREFIX = "agnes.section.";
  const PAGE_SIZE = 10;

  function readPref(key) {
    try { return window.localStorage.getItem(STORE_PREFIX + key); } catch (e) { return null; }
  }
  function writePref(key, value) {
    try { window.localStorage.setItem(STORE_PREFIX + key, value); } catch (e) { /* default applies */ }
  }

  function setCollapsed(section, collapsed) {
    section.classList.toggle("is-collapsed", collapsed);
    const btn = section.querySelector("[data-section-toggle]");
    if (btn) btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
  }

  function sectionOf(node) {
    return node && node.closest ? node.closest("[data-collapse-key]") : null;
  }

  function expand(node) {
    const section = sectionOf(node);
    if (section && section.classList.contains("is-collapsed")) setCollapsed(section, false);
  }

  function setStatus(target, text) {
    const section = typeof target === "string" ? document.getElementById(target) : target;
    const slot = section && section.querySelector("[data-section-status]");
    if (slot) slot.textContent = text || "";
  }

  /** Open (`collapsed=false`) or fold every collapsible section on the
   *  page at once, remembering each one exactly as a manual click would. */
  function setAll(collapsed) {
    document.querySelectorAll("[data-collapse-key]").forEach(function (section) {
      setCollapsed(section, collapsed);
      writePref(section.dataset.collapseKey, collapsed ? "closed" : "open");
    });
  }

  function initSections() {
    document.querySelectorAll("[data-collapse-key]").forEach(function (section) {
      const key = section.dataset.collapseKey;
      const pref = readPref(key);
      if (pref === "open" || pref === "closed") setCollapsed(section, pref === "closed");
      const btn = section.querySelector("[data-section-toggle]");
      if (!btn) return;
      btn.addEventListener("click", function (e) {
        const collapse = !section.classList.contains("is-collapsed");
        setCollapsed(section, collapse);
        writePref(key, collapse ? "closed" : "open");
        // A mouse/touch click (`detail` > 0) leaves no focus behind, so no
        // browser draws a ring round the whole title row; a keyboard
        // activation (`detail` 0) keeps focus and its :focus-visible ring.
        if (e.detail > 0) btn.blur();
      });
    });
  }

  function openHashTarget() {
    const id = window.location.hash ? decodeURIComponent(window.location.hash.slice(1)) : "";
    const target = id ? document.getElementById(id) : null;
    if (target) expand(target);
  }

  // ── Pager ────────────────────────────────────────────────────────────
  function rowsOf(parent) {
    return Array.prototype.filter.call(parent.children, function (r) {
      // A detail row (`data-pager-skip`, e.g. an expanded SQL row) belongs to
      // the row above it and is never counted or unhidden by the pager.
      return (r.tagName === "TR" || r.tagName === "LI") && !r.hasAttribute("data-pager-skip");
    });
  }

  function pagerFor(listId) {
    return document.querySelector('[data-pager-for="' + listId + '"]');
  }

  function refreshPager(pager) {
    const list = document.getElementById(pager.dataset.pagerFor);
    if (!list) return;
    const rows = rowsOf(list);
    const out = rows.filter(function (r) { return r.hasAttribute("data-paged-out"); });
    if (!out.length) { pager.remove(); return; }
    const size = parseInt(pager.dataset.pageSize, 10) || PAGE_SIZE;
    const status = pager.querySelector("[data-pager-status]");
    const more = pager.querySelector("[data-pager-more]");
    const all = pager.querySelector("[data-pager-all]");
    if (status) status.textContent = "Showing " + (rows.length - out.length) + " of " + rows.length;
    if (more) more.textContent = "Show " + Math.min(size, out.length) + " more";
    if (all) all.textContent = "Show all (" + rows.length + ")";
  }

  function reveal(pager, count) {
    const list = document.getElementById(pager.dataset.pagerFor);
    if (!list) return;
    const out = rowsOf(list).filter(function (r) { return r.hasAttribute("data-paged-out"); });
    out.slice(0, count == null ? out.length : count).forEach(function (r) {
      r.removeAttribute("data-paged-out");
      r.hidden = false;
    });
    refreshPager(pager);
  }

  function buildPager(listId, size) {
    const nav = document.createElement("div");
    nav.className = "detail-pager detail-pager--more";
    nav.setAttribute("role", "group");
    nav.setAttribute("aria-label", "More rows");
    nav.dataset.pagerFor = listId;
    nav.dataset.pageSize = String(size);
    const status = document.createElement("span");
    status.className = "detail-pager__status";
    status.setAttribute("data-pager-status", "");
    const more = document.createElement("button");
    more.type = "button";
    more.className = "detail-pager__btn";
    more.setAttribute("data-pager-more", "");
    const all = document.createElement("button");
    all.type = "button";
    all.className = "detail-pager__btn";
    all.setAttribute("data-pager-all", "");
    nav.append(status, more, all);
    return nav;
  }

  /** Hide every row of `parent` (a tbody or ul with an id) past the first
   *  `size` and put a pager after its table wrap / list. `keep(row)` marks a
   *  row that always shows and does not count toward the page (the head
   *  version). Idempotent: re-running after a re-render replaces the pager. */
  function paginate(parent, opts) {
    if (!parent || !parent.id) return;
    const size = (opts && opts.size) || PAGE_SIZE;
    const keep = (opts && opts.keep) || function () { return false; };
    const old = pagerFor(parent.id);
    if (old) old.remove();
    let shown = 0;
    let hiddenCount = 0;
    rowsOf(parent).forEach(function (row) {
      const visible = keep(row) || shown < size;
      if (!keep(row) && visible) shown += 1;
      if (visible) {
        row.removeAttribute("data-paged-out");
      } else {
        row.setAttribute("data-paged-out", "");
        row.hidden = true;
        hiddenCount += 1;
      }
    });
    if (!hiddenCount) return;
    const pager = buildPager(parent.id, size);
    const anchor = parent.closest(".data-table-wrap") || parent;
    anchor.insertAdjacentElement("afterend", pager);
    refreshPager(pager);
  }

  // "Expand all" / "Collapse all" (`[data-sections-all="open"|"closed"]`).
  document.addEventListener("click", function (e) {
    const btn = e.target.closest && e.target.closest("[data-sections-all]");
    if (btn) setAll(btn.dataset.sectionsAll === "closed");
  });

  document.addEventListener("click", function (e) {
    const btn = e.target.closest && e.target.closest("[data-pager-more], [data-pager-all]");
    if (!btn) return;
    const pager = btn.closest("[data-pager-for]");
    if (!pager) return;
    const size = parseInt(pager.dataset.pageSize, 10) || PAGE_SIZE;
    reveal(pager, btn.hasAttribute("data-pager-all") ? null : size);
  });

  // An in-page link into a collapsed section opens it before the jump.
  document.addEventListener("click", function (e) {
    const link = e.target.closest && e.target.closest('a[href^="#"]');
    if (!link) return;
    const id = decodeURIComponent(link.getAttribute("href").slice(1));
    const target = id ? document.getElementById(id) : null;
    if (target) expand(target);
  }, true);
  window.addEventListener("hashchange", openHashTarget);

  function init() {
    initSections();
    openHashTarget();
    document.querySelectorAll("[data-pager-for]").forEach(refreshPager);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();

  window.AgnesDetailSections = { paginate: paginate, setStatus: setStatus, expand: expand, setAll: setAll };
})();
