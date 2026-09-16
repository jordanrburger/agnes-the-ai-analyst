// rail_topbar_overflow.js — tucks the three rows the pre-redesign topnav
// never carried (Chats, Agents, "Take <brand> to your tools") behind a "…"
// trigger, so the topbar's main row is left at the set people knew:
// Dashboard · Marketplace · Data Packages · Library · Memory · Studio.
//
// The rows are MOVED into `#rail-overflow-panel`, not cloned. There is still
// exactly one `#nav-chats` in the document, so anything else holding a
// reference to it keeps working and no link is duplicated. Moving once on
// init rather than on every open also means the panel is a plain box in
// normal flow — the first draft floated each row separately with a position
// recomputed from the trigger's rectangle per open, which worked but read as
// three loose cards instead of one menu.
//
// Open/close/Escape/outside-click all come from window.railPopover
// (rail_popover.js), the same implementation the rest of the rail reuses.
//
// Self-guards on `.rail.rail-topbar`, so loading it unconditionally is a
// no-op under the column layout, where every row stays in the rail itself.
(function () {
  "use strict";

  const rail = document.querySelector(".rail.rail-topbar");
  if (!rail) return;

  const wrap = document.getElementById("rail-overflow");
  const toggle = document.getElementById("rail-overflow-toggle");
  if (!wrap || !toggle || !window.railPopover) return;

  // Either row can be absent on its own gate (`can_chat` /
  // `can_agent_profiles` are independent) — `#rail-overflow` itself only
  // renders when at least one of them is true, but that does not guarantee
  // BOTH are.
  const panel = document.getElementById("rail-overflow-panel");
  if (!panel) return;

  const rows = ["nav-chats", "nav-agents", "nav-connect"]
    .map(function (id) { return document.getElementById(id); })
    .filter(Boolean);

  // No rows at all: hide the trigger rather than leave a control that opens
  // onto nothing. `#nav-connect` is unconditional today so this is defensive,
  // but a dead control is exactly the defect this menu was asked to fix.
  if (!rows.length) {
    wrap.hidden = true;
    return;
  }

  // The move. Order follows the array above, not the rail's own order, so the
  // menu reads the same regardless of which zones each row came from.
  rows.forEach(function (el) {
    el.setAttribute("role", "menuitem");
    panel.appendChild(el);
  });

  // Set here rather than hardcoded in _app_rail.html — the same division
  // rail_topbar_history.js already uses for `#nav-chats`'s own
  // `aria-haspopup`/`aria-controls`: both only mean something once this
  // module has actually wired the popover, so a static template attribute
  // would claim a relationship that isn't live yet on a JS-disabled page
  // (where the trigger, being hidden outside topbar mode by CSS alone,
  // wouldn't even matter).
  toggle.setAttribute("aria-haspopup", "true");
  toggle.setAttribute("aria-controls", panel.id);

  // The bar is `overflow: hidden`, so the panel is `position: fixed` and its
  // corner is measured from the trigger every time it opens — the trigger's
  // own x shifts with which rows are gated in (Admin, can_agent_profiles…),
  // so a coordinate guessed once would drift.
  function place() {
    const r = toggle.getBoundingClientRect();
    // Vertically off the BAR, not off the trigger: the trigger is centred in
    // the 56px bar, so anchoring to its own bottom edge tucked the panel's
    // first few pixels up behind the bar's bottom border.
    panel.style.top = Math.round(rail.getBoundingClientRect().bottom + 6) + "px";
    panel.style.right = Math.round(Math.max(12, window.innerWidth - r.right)) + "px";
  }

  window.railPopover.wire(wrap, toggle, place);
})();
