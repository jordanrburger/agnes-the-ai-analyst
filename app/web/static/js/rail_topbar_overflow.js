// rail_topbar_overflow.js — tucks two of the topbar's rows, Chats and
// Agents, behind a "…" trigger instead of leaving them in the main row.
//
// The pre-redesign topnav's set (Dashboard · Marketplace · Data Packages ·
// Library · Memory · Studio) never carried a Chats or Agents row, and this
// mirrors that: `#nav-chats` and `#nav-agents` (the SAME elements the
// column rail renders in `.rail-nav-top` / `.rail-nav-bottom` — see the
// long comment on `#rail-overflow` in _app_rail.html) are hidden from the
// topbar's main row by rail.css and float near this trigger instead. A
// STATIC pair, not a measured one: these two always live behind the
// trigger in topbar mode, regardless of how much room the bar has.
//
// This wires the click and positions the two rows — nothing here
// duplicates window.railPopover's open/close/Escape/outside-click behaviour
// (rail_popover.js), the same implementation js/rail_topbar_history.js
// already reuses for the Chats/#rail-history pair. `aria-expanded` and
// returning focus to the trigger on Escape both come from there, for free.
//
// Positioning is the one thing this module owns beyond wiring: `#nav-chats`
// and `#nav-agents` are not inside the trigger's own box (they render in
// their usual zones, hidden from the row only by CSS), so a fixed offset
// guessed once — the way `#rail-history` anchors off the always-first "New
// chat" row — would drift the moment Admin renders or doesn't, or the
// brand name changes the logo row's width. Recomputed from the trigger's
// real position every time the popover opens instead, via the `onOpen`
// hook window.railPopover.wire already exposes for exactly this.
//
// Self-guards on `.rail.rail-topbar` being present, so loading it
// unconditionally alongside rail_popover.js is a no-op under the column
// layout.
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
  const chats = document.getElementById("nav-chats");
  const agents = document.getElementById("nav-agents");
  const connect = document.getElementById("nav-connect");
  const rows = [chats, agents, connect].filter(Boolean);
  // No rows at all: hide the trigger rather than leave a control that opens
  // onto nothing. `#nav-connect` is unconditional today so this is defensive,
  // but a dead control is exactly the defect this menu was asked to fix.
  if (!rows.length) {
    wrap.hidden = true;
    return;
  }

  // Set here rather than hardcoded in _app_rail.html — the same division
  // rail_topbar_history.js already uses for `#nav-chats`'s own
  // `aria-haspopup`/`aria-controls`: both only mean something once this
  // module has actually wired the popover, so a static template attribute
  // would claim a relationship that isn't live yet on a JS-disabled page
  // (where the trigger, being hidden outside topbar mode by CSS alone,
  // wouldn't even matter).
  toggle.setAttribute("aria-haspopup", "true");
  toggle.setAttribute(
    "aria-controls",
    rows.map(function (el) { return el.id; }).join(" ")
  );

  const ROW_GAP = 42; // row height + gap, matched to the floated rows' own padding in rail.css

  function place() {
    const r = toggle.getBoundingClientRect();
    const right = Math.max(12, window.innerWidth - r.right);
    const top = r.bottom + 8;
    rows.forEach(function (el, i) {
      el.style.right = right + "px";
      el.style.top = top + i * ROW_GAP + "px";
    });
  }

  window.railPopover.wire(wrap, toggle, place);
})();
