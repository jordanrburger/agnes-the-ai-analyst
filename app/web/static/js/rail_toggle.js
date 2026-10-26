// Self-guards on the rail being present, so loading it on every rail page
// (not just /admin, unlike its retired predecessor rail_icon_mode.js) is a
// belt-and-braces no-op on a page with no session.user (no rail rendered).
(function () {
  "use strict";

  const rail = document.querySelector(".rail");
  if (!rail) return;

  function syncBackLink() {
    const key = "agnes.rail.lastAppUrl";
    const back = rail.querySelector("[data-rail-back]");
    try {
      if (back) {
        const last = sessionStorage.getItem(key);
        if (last && last.charAt(0) === "/" && last.charAt(1) !== "/") back.setAttribute("href", last);
      } else if (rail.getAttribute("data-rail-context") === "app") {
        const remember = () => sessionStorage.setItem(key, location.pathname + location.search);
        remember();
        window.addEventListener("pagehide", () => {
          try {
            remember();
          } catch (e) {
            return;
          }
        });
      }
    } catch (e) {
      return;
    }
  }
  syncBackLink();

  // Nothing to collapse in the topbar presentation — the toggle is hidden
  // there and Cmd/Ctrl+\ must not add `rail-icon-mode` to a 56px bar (the
  // inline bootstrap in _app_rail.html strips a stored one for the same
  // reason). Bail before wiring anything.
  if (rail.classList.contains("rail-topbar") || rail.classList.contains("rail-admin-mode")) return;

  const KEY = "agnes.rail.collapsed";
  const toggle = document.getElementById("rail-toggle");

  function isCollapsed() {
    return rail.classList.contains("rail-icon-mode");
  }

  function syncLabel() {
    if (!toggle) return;
    const label = isCollapsed() ? "Expand navigation" : "Collapse navigation";
    toggle.setAttribute("aria-expanded", isCollapsed() ? "false" : "true");
    toggle.setAttribute("aria-label", label);
    toggle.removeAttribute("title");
  }

  const HOLD_ATTR = "data-rail-hold";
  const desktop = window.matchMedia("(min-width: 1025px)");
  let heldFrom = null;

  function applyHold() {
    const held = document.documentElement.getAttribute(HOLD_ATTR) === "collapsed" && desktop.matches;
    if (held && heldFrom === null) {
      heldFrom = isCollapsed();
      rail.classList.add("rail-icon-mode");
    } else if (!held && heldFrom !== null) {
      rail.classList.toggle("rail-icon-mode", heldFrom);
      heldFrom = null;
    } else {
      return;
    }
    syncLabel();
    rail.dispatchEvent(new CustomEvent("agnes:rail-collapse"));
  }

  function setCollapsed(collapsed) {
    heldFrom = null;
    rail.classList.toggle("rail-icon-mode", collapsed);
    try {
      localStorage.setItem(KEY, collapsed ? "1" : "0");
    } catch (e) {
      /* private mode / quota — the toggle still works for this page load */
    }
    syncLabel();
    rail.dispatchEvent(new CustomEvent("agnes:rail-collapse"));
  }

  // The server-rendered aria attributes reflect the DEFAULT (path-based)
  // class; a stored preference may have overridden that class before this
  // ever painted (see the inline bootstrap script). Re-sync once on load so
  // the button's accessible name always matches reality.
  syncLabel();

  new MutationObserver(applyHold).observe(document.documentElement, {
    attributes: true,
    attributeFilter: [HOLD_ATTR],
  });
  desktop.addEventListener("change", applyHold);
  applyHold();

  if (toggle) {
    toggle.addEventListener("click", (e) => {
      setCollapsed(!isCollapsed());
      if (e.detail !== 0) toggle.blur();
    });
  }

  document.addEventListener("keydown", (e) => {
    if (e.key !== "\\") return;
    if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
    e.preventDefault();
    setCollapsed(!isCollapsed());
  });
})();
