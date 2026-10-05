// rail_toggle.js — the ONE control that collapses/expands the global rail
// (rail ui_layout), on every rail page, admin included.
//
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
  if (rail.classList.contains("rail-topbar")) return;

  const KEY = "agnes.rail.collapsed." + (rail.getAttribute("data-rail-context") || "app");
  const toggle = document.getElementById("rail-toggle");

  function isCollapsed() {
    return rail.classList.contains("rail-icon-mode");
  }

  function syncLabel() {
    if (!toggle) return;
    if (isCollapsed()) {
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-label", "Expand navigation");
    } else {
      toggle.setAttribute("aria-expanded", "true");
      toggle.setAttribute("aria-label", "Collapse navigation");
    }
  }

  function setCollapsed(collapsed) {
    rail.classList.toggle("rail-icon-mode", collapsed);
    try {
      localStorage.setItem(KEY, collapsed ? "1" : "0");
    } catch (e) {
      /* private mode / quota — the toggle still works for this page load */
    }
    syncLabel();
  }

  // The server-rendered aria attributes reflect the DEFAULT (path-based)
  // class; a stored preference may have overridden that class before this
  // ever painted (see the inline bootstrap script). Re-sync once on load so
  // the button's accessible name always matches reality.
  syncLabel();

  if (toggle) {
    toggle.addEventListener("click", (e) => {
      setCollapsed(!isCollapsed());
      if (e.detail !== 0) toggle.blur();
    });
  }

  // Cmd (Mac) / Ctrl (everywhere else) + \ — the VS Code / Slack sidebar
  // convention. Never hijacked while the caller is typing.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "\\") return;
    if (!(e.metaKey || e.ctrlKey)) return;
    const t = e.target;
    const tag = t && t.tagName;
    if (t && (t.isContentEditable || tag === "INPUT" || tag === "TEXTAREA")) return;
    e.preventDefault();
    setCollapsed(!isCollapsed());
  });
})();
