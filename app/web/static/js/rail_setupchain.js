/* The admin "Finish setup" card in the rail: popover wiring only.
 *
 * The card (`#railSetupChain`, _app_rail.html) reuses the Getting started
 * card's anatomy — a `.rail-i` launcher and a `.rail-getstarted-panel` beside
 * the column — and so needs the same click / outside-click / Escape handling.
 * That lives once, in rail_popover.js; this module only asks for it, because
 * the card carries its own ids (so chat_onboarding.js, which owns the analyst
 * card by id, never writes analyst numbers over the admin chain) and the shared
 * helper is wired per pair of elements.
 *
 * Nothing else. The card has no dismissal — it leaves on its own when the
 * chain completes — so the "Skip setup" flag, the pre-paint script and the
 * "Show setup checklist" restore entry this file used to wire are gone with
 * the design that needed them.
 */
(function () {
  "use strict";
  var card = document.getElementById("railSetupChain");
  var toggle = document.getElementById("rail-setupchain-toggle");
  if (!card || !toggle || !window.railPopover) return;
  window.railPopover.wire(card, toggle, null);
})();
