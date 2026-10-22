/* Rail tab — the new look's active rail item as one surface with the page.
 *
 * A single tab sits under the current destination and reaches into the
 * content panel, so the item and the page read as one piece. Moving to
 * another item slides the tab there; across a full page load it starts from
 * where it was and glides to the new item. Static under reduced motion,
 * off in today's look and below the rail breakpoint.
 */
(function () {
  "use strict";
  var KEY = "agnes.rail.tab.top";
  var root = document.documentElement;
  var rail = document.querySelector(".rail");
  if (!rail) return;

  var tab = document.createElement("span");
  tab.className = "rail-tab";
  tab.setAttribute("aria-hidden", "true");
  rail.appendChild(tab);

  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)");
  var wide = window.matchMedia && window.matchMedia("(min-width: 1025px)");

  function nextFrame(fn) {
    var done = false;
    function run() { if (!done) { done = true; fn(); } }
    requestAnimationFrame(run);
    setTimeout(run, 50);
  }

  function enabled() {
    return root.dataset.look === "next" && root.dataset.uiLayout === "rail" && (!wide || wide.matches);
  }

  function shown(el) {
    var box = el.getBoundingClientRect();
    return box.height > 0 && box.width > 0;
  }

  function current() {
    var picks = rail.querySelectorAll(".rail-history li.is-active > a, a.rail-i.on");
    for (var i = 0; i < picks.length; i++) {
      if (shown(picks[i])) return picks[i];
    }
    return null;
  }

  function place(animate) {
    var item = current();
    if (!enabled() || !item || item.offsetParent === null) {
      tab.hidden = true;
      rail.classList.remove("has-rail-tab");
      return;
    }
    var railBox = rail.getBoundingClientRect();
    var box = item.getBoundingClientRect();
    var panel = document.querySelector(".shell-frame--panel");
    var edge = panel ? panel.getBoundingClientRect().left : railBox.right;
    var top = box.top - railBox.top;
    tab.hidden = false;
    rail.classList.add("has-rail-tab");
    tab.classList.toggle("is-gliding", !!animate && !(reduced && reduced.matches));
    tab.style.left = box.left - railBox.left + "px";
    tab.style.width = edge - box.left + 1 + "px";
    tab.style.height = box.height + "px";
    tab.style.transform = "translateY(" + top + "px)";
    try { sessionStorage.setItem(KEY, String(top)); } catch (e) {}
  }

  var pendingGlide = false;
  function schedule(animate) {
    pendingGlide = pendingGlide || !!animate;
    nextFrame(function () {
      var glide = pendingGlide;
      pendingGlide = false;
      place(glide);
    });
  }

  var previous = null;
  try { previous = sessionStorage.getItem(KEY); } catch (e) {}
  if (previous !== null && enabled() && !(reduced && reduced.matches)) {
    tab.style.transform = "translateY(" + previous + "px)";
    var first = current();
    if (first) {
      var railBox = rail.getBoundingClientRect();
      var box = first.getBoundingClientRect();
      var panel = document.querySelector(".shell-frame--panel");
      tab.style.left = box.left - railBox.left + "px";
      tab.style.width = (panel ? panel.getBoundingClientRect().left : railBox.right) - box.left + 1 + "px";
      tab.style.height = box.height + "px";
    }
    nextFrame(function () { schedule(true); });
  } else {
    place(false);
  }

  new MutationObserver(function (records) {
    for (var i = 0; i < records.length; i++) {
      var t = records[i].target;
      if (t !== tab && t !== rail) { schedule(true); return; }
    }
  }).observe(rail, {
    subtree: true,
    attributes: true,
    attributeFilter: ["class", "aria-current"],
  });
  new MutationObserver(function () { schedule(false); }).observe(root, {
    attributes: true,
    attributeFilter: ["data-look", "data-theme"],
  });
  window.addEventListener("resize", function () { schedule(false); });
  if (window.ResizeObserver) new ResizeObserver(function () { schedule(false); }).observe(rail);
  rail.addEventListener("scroll", function () { schedule(false); }, true);
})();
