// rail_topbar_history.js — makes the conversation history reachable when
// the rail renders as a horizontal topbar (.rail-topbar, rail.css).
//
// In the column layout, `#nav-chats` ("Chats") is the COLLAPSED-only
// stand-in for the conversation region: a plain `<a href="/chats">` that
// navigates straight to the full list, folded away the instant the real
// lists (`#rail-history`) are on screen, because a 56px vertical strip has
// no room to preview them (see the long comment on both in
// _app_rail.html). A 56px horizontal bar has exactly the same "no room to
// preview inline" problem, but unlike the vertical strip it has room for a
// POPOVER — so here the same row opens one instead of leaving the page.
//
// This wires the click, nothing else: window.railPopover (rail_popover.js)
// owns open/close, outside-click, Escape and `.is-open`/`.is-closed` —
// exactly the mechanism both onboarding cards already share. Reusing it
// means the history popover gets that behaviour for free and cannot drift
// from it by growing a second copy.
//
// The empty and failed states inside `#rail-history` are the SAME ones
// rail_history.js already fills on every rail page (`#cloud-chat-empty-
// state`, the `state.panel('failed', ...)` block) — that script fetches the
// caller's sessions unconditionally on load, regardless of whether this
// region is visible, so by the time a caller opens the popover the content
// (or the empty/error state) is already there. Nothing here duplicates that
// fetch.
//
// Self-guards on `.rail.rail-topbar` being present, so loading it
// unconditionally alongside rail_popover.js and rail_history.js is a
// no-op under the column layout and under topnav instances.
(function () {
  "use strict";

  const rail = document.querySelector(".rail.rail-topbar");
  if (!rail) return;

  const toggle = document.getElementById("nav-chats");
  // In the topbar the row has moved into the "…" menu
  // (js/rail_topbar_overflow.js). Wiring it there would open the history
  // popover from inside another popover; "Chats" simply navigates to the
  // full conversation list instead, which is the surface that answers the
  // same question without nesting one menu inside another.
  if (toggle && toggle.closest("#rail-overflow")) return;
  const wrap = document.getElementById("rail-history");
  if (!toggle || !wrap || !window.railPopover) return;

  toggle.setAttribute("aria-haspopup", "true");
  toggle.setAttribute("aria-controls", "rail-history");

  // `#nav-chats` is a real link everywhere else (a no-JS visitor here still
  // lands on /chats, which is the honest fallback) — only the topbar
  // intercepts the click to open the popover instead of navigating away.
  toggle.addEventListener("click", function (e) {
    e.preventDefault();
  });

  window.railPopover.wire(wrap, toggle);
})();
