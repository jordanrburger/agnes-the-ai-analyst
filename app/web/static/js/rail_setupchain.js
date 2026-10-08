/* The admin "Finish setup" card in the rail: popover wiring, hiding the card,
 * and the Help menu's door to it.
 *
 * The card (`#railSetupChain`, _app_rail.html) reuses the Getting started
 * card's anatomy — a `.rail-i` launcher and a `.rail-getstarted-panel` beside
 * the column — and so needs the same click / outside-click / Escape handling.
 * That lives once, in rail_popover.js; this module only asks for it, because
 * the card carries its own ids (so chat_onboarding.js, which owns the analyst
 * card by id, never writes analyst numbers over the admin chain) and the shared
 * helper is wired per pair of elements.
 *
 * Hiding. "Hide setup steps" in the panel puts the card away for this browser.
 * It is not chat_onboarding.js's job and it writes nothing to the server: the
 * chain's steps are readings of the INSTANCE, recomputed on every render
 * (`resolve_setup_rail`), so there is no flag whose flip would make them read
 * done, and inventing one would be a checklist lying about the instance. What
 * is remembered is "I have read this list" — a display preference, kept in
 * localStorage like the analyst card's. It does not follow the admin to
 * another browser, and storage that throws fails toward SHOWING the card: a
 * setup list that reappears is a small annoyance, one that vanishes because a
 * write failed silently is a half-configured instance nobody is told about.
 * The no-flash half is the inline script beside the card in _app_rail.html,
 * which reads the same key before the card paints.
 *
 * The Help menu's "Show setup steps" (`#rail-show-setup`) is the same panel
 * opened from a menu — the onboarding entry's admin-mid-setup form (see the
 * note at the entry in _app_rail.html) — and the way back from a hidden card,
 * so it clears the flag before it opens anything. Closing the menu first is the
 * part that matters: a panel pinned open under a still-open menu is two cards
 * over each other. `stopPropagation` keeps the document-level outside-click
 * handler in rail_popover.js from shutting the panel it just opened — the click
 * lands in the menu, not in the card.
 */
(function () {
  "use strict";
  var KEY = "agnes.setupchain.skipped";
  var ATTR = "data-setupchain-skipped";

  var card = document.getElementById("railSetupChain");
  var toggle = document.getElementById("rail-setupchain-toggle");
  var pageChecklist = document.getElementById("admin-setup");
  var showSetupOnPage = document.getElementById("rail-show-setup");
  if (!card && pageChecklist && showSetupOnPage) {
    showSetupOnPage.addEventListener("click", function (e) {
      e.stopPropagation();
      if (window.railMenu) window.railMenu.closeAll();
      pageChecklist.open = true;
      pageChecklist.scrollIntoView({ block: "start" });
      var summary = pageChecklist.querySelector("summary");
      if (summary) summary.focus();
    });
    return;
  }
  if (!card && showSetupOnPage) {
    showSetupOnPage.remove();
    return;
  }
  if (!card || !toggle || !window.railPopover) return;
  var setOpen = window.railPopover.wire(card, toggle, null);
  if (typeof setOpen !== "function") return;

  // Every storage touch is wrapped: `localStorage` THROWS on access (not just
  // returns null) in a private window and under a "block all site data" policy,
  // and an exception here would take the click with it. The attribute still
  // applies for THIS page either way.
  function setHidden(hidden) {
    try {
      if (hidden) localStorage.setItem(KEY, "1");
      else localStorage.removeItem(KEY);
    } catch (e) {
      /* unwritable storage — the card simply returns on the next load */
    }
    if (hidden) document.documentElement.setAttribute(ATTR, "1");
    else document.documentElement.removeAttribute(ATTR);
  }

  // Says where it went: the click removes the card, and the route back is a
  // Help-menu entry the reader has had no reason to notice.
  var hide = card.querySelector("[data-setupchain-skip]");
  if (hide) {
    hide.addEventListener("click", function () {
      setOpen(false);
      setHidden(true);
      if (window.appToast) {
        window.appToast({ msg: "Setup steps hidden — bring them back from the Help menu", kind: "ok" });
      }
    });
  }

  var showSetup = document.getElementById("rail-show-setup");
  if (showSetup) {
    showSetup.addEventListener("click", function (e) {
      e.stopPropagation();
      if (window.railMenu) window.railMenu.closeAll();
      setHidden(false);
      setOpen(true);
      toggle.focus();
    });
  }
})();
