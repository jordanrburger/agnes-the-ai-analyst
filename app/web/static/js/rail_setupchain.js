/* The admin "Finish setup" card in the rail: popover wiring, and the Help
 * menu's door to it.
 *
 * The card (`#railSetupChain`, _app_rail.html) reuses the Getting started
 * card's anatomy — a `.rail-i` launcher and a `.rail-getstarted-panel` beside
 * the column — and so needs the same click / outside-click / Escape handling.
 * That lives once, in rail_popover.js; this module only asks for it, because
 * the card carries its own ids (so chat_onboarding.js, which owns the analyst
 * card by id, never writes analyst numbers over the admin chain) and the shared
 * helper is wired per pair of elements.
 *
 * The Help menu's "Show setup steps" (`#rail-show-setup`) is the same panel
 * opened from a menu — the onboarding entry's admin-mid-setup form (see the
 * note at the entry in _app_rail.html). Closing the menu first is the part that
 * matters: a panel pinned open under a still-open menu is two cards over each
 * other. `stopPropagation` keeps the document-level outside-click handler in
 * rail_popover.js from shutting the panel it just opened — the click lands in
 * the menu, not in the card.
 *
 * No dismissal. The card leaves on its own when the chain completes, so the
 * "Skip setup" flag, the pre-paint script and the "Show setup checklist" restore
 * entry this file used to wire are gone with the design that needed them.
 */
(function () {
  "use strict";
  var card = document.getElementById("railSetupChain");
  var toggle = document.getElementById("rail-setupchain-toggle");
  if (!card || !toggle || !window.railPopover) return;
  var setOpen = window.railPopover.wire(card, toggle, null);

  var showSetup = document.getElementById("rail-show-setup");
  if (showSetup && typeof setOpen === "function") {
    showSetup.addEventListener("click", function (e) {
      e.stopPropagation();
      if (window.railMenu) window.railMenu.closeAll();
      setOpen(true);
      toggle.focus();
    });
  }
})();
