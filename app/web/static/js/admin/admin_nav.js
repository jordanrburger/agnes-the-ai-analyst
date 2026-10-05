// admin_nav.js — per-section disclosure for the /admin sidebar
// (`_admin_nav.html`), persisted per browser in localStorage.
//
// Server-side rendering already gets FIRST PAINT right — see the comment
// block at the top of `_admin_nav.html`: the active section's body has no
// `hidden` attribute and its header's `aria-expanded` is already "true";
// every other section is already collapsed.
//
// This file's job is the one thing that HTML response could not have known: a
// caller's own manually-opened/closed sections, which may disagree with the
// server's "just the active one" default.
(function () {
  "use strict";

  const nav = document.querySelector("[data-admin-nav]");
  if (!nav) return;

  const ACTIVE_KEY = nav.dataset.activeSection || "";
  const SEC_STORAGE_KEY = "agnes.adminNav.sections";
  const SCROLL_STORAGE_KEY = "agnes.adminNav.scrollTop";

  function readSectionState() {
    try {
      const raw = localStorage.getItem(SEC_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function writeSectionState(state) {
    try {
      localStorage.setItem(SEC_STORAGE_KEY, JSON.stringify(state));
    } catch (_) {
      /* private mode / quota — toggling still works for this page load */
    }
  }

  function setGroupOpen(group, open) {
    const toggle = group.querySelector("[data-admin-nav-toggle]");
    const body = group.querySelector("[data-admin-nav-body]");
    if (!toggle || !body) return;
    body.hidden = !open;
    group.classList.toggle("is-open", open);
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  const groups = nav.querySelectorAll("[data-admin-nav-group]");
  const storedSections = readSectionState();
  const rail = nav.closest(".rail");
  const wide = window.matchMedia("(min-width: 1025px)");

  function stripMode() {
    return !!rail && rail.classList.contains("rail-icon-mode") && wide.matches;
  }

  function syncExpanded(group) {
    const toggle = group.querySelector("[data-admin-nav-toggle]");
    const body = group.querySelector("[data-admin-nav-body]");
    if (!toggle || !body) return;
    const flyout = group.classList.contains("is-flyout");
    body.hidden = !(flyout || group.classList.contains("is-open"));
    const open = stripMode() ? flyout : group.classList.contains("is-open");
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function closeFlyouts(except) {
    groups.forEach((g) => {
      if (g === except || !g.classList.contains("is-flyout")) return;
      g.classList.remove("is-flyout");
      syncExpanded(g);
    });
  }

  function revealBody(group) {
    const area = nav.querySelector("[data-admin-nav-scroll]");
    const toggle = group.querySelector("[data-admin-nav-toggle]");
    const body = group.querySelector("[data-admin-nav-body]");
    if (!area || !toggle || !body || body.hidden) return;
    const box = area.getBoundingClientRect();
    const overflow = body.getBoundingClientRect().bottom - box.bottom + 8;
    if (overflow <= 0) return;
    const room = toggle.getBoundingClientRect().top - box.top;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    area.scrollBy({ top: Math.max(0, Math.min(overflow, room)), behavior: still ? "auto" : "smooth" });
  }

  function placeFlyout(group) {
    const toggle = group.querySelector("[data-admin-nav-toggle]");
    const body = group.querySelector("[data-admin-nav-body]");
    if (!toggle || !body) return;
    const top = toggle.getBoundingClientRect().top - 6;
    const lowest = window.innerHeight - 16 - body.offsetHeight;
    body.style.setProperty("--rail-flyout-top", Math.max(16, Math.min(top, lowest)) + "px");
  }

  function setFlyout(group, open) {
    closeFlyouts(group);
    group.classList.toggle("is-flyout", open);
    syncExpanded(group);
    if (open) placeFlyout(group);
  }

  let oneOpen = Array.prototype.some.call(groups, (g) => g.dataset.adminNavGroup === ACTIVE_KEY);

  groups.forEach((group) => {
    const key = group.dataset.adminNavGroup;

    if (key !== ACTIVE_KEY && Object.prototype.hasOwnProperty.call(storedSections, key)) {
      const reopen = !oneOpen && !!storedSections[key];
      if (reopen) oneOpen = true;
      setGroupOpen(group, reopen);
    }

    const toggle = group.querySelector("[data-admin-nav-toggle]");
    if (!toggle) return;
    toggle.addEventListener("click", () => {
      if (stripMode()) {
        setFlyout(group, !group.classList.contains("is-flyout"));
        return;
      }
      const body = group.querySelector("[data-admin-nav-body]");
      const willOpen = !!(body && body.hidden);
      if (willOpen) {
        groups.forEach((other) => {
          if (other !== group) setGroupOpen(other, false);
        });
      }
      setGroupOpen(group, willOpen);
      if (willOpen) revealBody(group);
      writeSectionState({ [key]: willOpen });
    });
    group.addEventListener("focusout", (e) => {
      if (group.classList.contains("is-flyout") && e.relatedTarget && !group.contains(e.relatedTarget)) {
        setFlyout(group, false);
      }
    });
  });

  let wasStrip = stripMode();
  function resync() {
    wasStrip = stripMode();
    closeFlyouts(null);
    groups.forEach(syncExpanded);
  }
  resync();
  document.addEventListener("click", (e) => {
    const inside = e.target && e.target.closest && e.target.closest(".is-flyout");
    if (!inside) closeFlyouts(null);
  }, true);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const open = nav.querySelector(".is-flyout");
    if (!open) return;
    e.stopPropagation();
    setFlyout(open, false);
    const toggle = open.querySelector("[data-admin-nav-toggle]");
    if (toggle) toggle.focus();
  });
  window.addEventListener("resize", () => closeFlyouts(null));
  if (rail) {
    new MutationObserver(() => {
      if (stripMode() !== wasStrip) resync();
    }).observe(rail, { attributes: true, attributeFilter: ["class"] });
  }
  wide.addEventListener("change", resync);

  // ── The column keeps its scroll position across a navigation ──────────
  // `.admin-nav__sections` is its own scroll container (admin-nav.css: it
  // takes the column's free space and scrolls inside it), and every click in
  // it is a full page load — so the new document's fresh element started at
  // scrollTop 0. Clicking Adoption, at the bottom of the last section, landed
  // you on the page with the column scrolled back to the top and the row you
  // just used off-screen: the sidebar appeared to jump away from where you
  // were working, on every single click.
  //
  // sessionStorage, not localStorage: this is where you are in a column right
  // now, not a preference. It should not survive a new tab or come back a week
  // later, and it is per-tab, so two admin tabs scrolled differently do not
  // fight over one number (the section disclosures above are genuine
  // preferences and stay in localStorage).
  //
  // Restored on `DOMContentLoaded` at the latest — this script is `defer`red,
  // so it runs after the document is parsed and the assignment lands in the
  // same frame the column first paints in, before the browser has shown it.
  const scroller = nav.querySelector("[data-admin-nav-scroll]");
  function syncFade() {
    if (!scroller) return;
    const top = scroller.scrollTop;
    scroller.classList.toggle("is-fade-top", top > 2);
    scroller.classList.toggle("is-fade-bottom", top + scroller.clientHeight < scroller.scrollHeight - 2);
  }
  if (scroller) {
    scroller.addEventListener("scroll", syncFade, { passive: true });
    scroller.addEventListener("scroll", () => {
      const open = nav.querySelector(".is-flyout");
      if (open) placeFlyout(open);
    }, { passive: true });
    window.addEventListener("resize", syncFade);
    nav.addEventListener("click", () => requestAnimationFrame(syncFade));
    try {
      const saved = parseInt(sessionStorage.getItem(SCROLL_STORAGE_KEY) || "0", 10);
      // Only when it is a real offset AND the column can actually scroll that
      // far: a short viewport, a different set of open sections, or a page
      // whose column is shorter would otherwise clamp silently and store the
      // clamped value back, walking the position toward 0 over a few clicks.
      if (saved > 0 && scroller.scrollHeight > scroller.clientHeight) {
        scroller.scrollTop = saved;
      }
    } catch (_) {
      /* private mode — the column just starts at the top, as it always did */
    }

    // Written on `pagehide`, which unlike `beforeunload` also fires when the
    // page goes into the back/forward cache, so a Back into this page restores
    // the position it left with rather than the one before that.
    const persist = () => {
      try {
        sessionStorage.setItem(SCROLL_STORAGE_KEY, String(scroller.scrollTop));
      } catch (_) {
        /* quota / private mode — nothing to do, the position is cosmetic */
      }
    };
    window.addEventListener("pagehide", persist);
    // `pagehide` is not guaranteed on every platform (notably older mobile
    // Safari kills a backgrounded tab outright), so a click inside the column
    // — the navigation this exists for — persists eagerly too.
    scroller.addEventListener("click", persist);
  }
  syncFade();
})();
