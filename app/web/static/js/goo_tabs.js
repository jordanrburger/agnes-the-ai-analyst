(function () {
  "use strict";

  const STRIPS = ".tab-strip, [role='tablist'], [role='radiogroup'].tab-strip";
  const ACTIVE = ".is-active, [aria-selected='true'], [aria-checked='true'], [data-state='active'], [aria-current='page']";
  const SVG = "http://www.w3.org/2000/svg";
  const attached = new Map();
  let seq = 0;

  const isNext = () => document.documentElement.dataset.look === "next";

  function skip(strip) {
    return (
      strip.dataset.gooTabs !== undefined ||
      strip.closest(".segmented") ||
      strip.querySelector(":scope > .segmented__layer, .view-slices") ||
      strip.closest("[data-goo-tabs-off]")
    );
  }

  function activeChild(strip) {
    for (const child of strip.children) {
      if (child.matches(ACTIVE)) return child;
      const inner = child.querySelector(":scope > " + ACTIVE.split(", ").join(", :scope > "));
      if (inner) return inner;
    }
    return null;
  }

  function build(strip) {
    seq += 1;
    const id = "goo-tabs-" + seq;
    const layer = document.createElement("span");
    layer.className = "goo-tabs__layer";
    layer.setAttribute("aria-hidden", "true");
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("width", "0");
    svg.setAttribute("height", "0");
    svg.setAttribute("class", "goo-tabs__defs");
    const filter = document.createElementNS(SVG, "filter");
    filter.setAttribute("id", id);
    const blur = document.createElementNS(SVG, "feGaussianBlur");
    blur.setAttribute("in", "SourceGraphic");
    blur.setAttribute("stdDeviation", "3.5");
    blur.setAttribute("result", "blur");
    const matrix = document.createElementNS(SVG, "feColorMatrix");
    matrix.setAttribute("in", "blur");
    matrix.setAttribute("mode", "matrix");
    matrix.setAttribute("values", "1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 22 -9");
    matrix.setAttribute("result", "goo");
    const comp = document.createElementNS(SVG, "feComposite");
    comp.setAttribute("in", "SourceGraphic");
    comp.setAttribute("in2", "goo");
    comp.setAttribute("operator", "atop");
    filter.append(blur, matrix, comp);
    svg.append(filter);
    const goo = document.createElement("span");
    goo.className = "goo-tabs__goo";
    goo.style.filter = "url(#" + id + ")";
    const pill = document.createElement("span");
    pill.className = "goo-tabs__pill";
    goo.append(pill);
    layer.append(svg, goo);
    strip.prepend(layer);
    return { layer, goo, pill };
  }

  function detach(strip) {
    const entry = attached.get(strip);
    if (!entry) return;
    entry.observers.forEach((observer) => observer.disconnect());
    entry.layer.remove();
    delete strip.dataset.gooTabs;
    attached.delete(strip);
  }

  function teardown() {
    Array.from(attached.keys()).forEach(detach);
  }

  function attach(strip) {
    if (skip(strip)) return;
    if (!activeChild(strip)) return;
    strip.dataset.gooTabs = "";
    const { layer, goo, pill } = build(strip);
    const observers = [];
    attached.set(strip, { layer, observers });
    let last = null;
    const place = (moved) => {
      const on = activeChild(strip);
      if (!on) {
        pill.style.opacity = "0";
        return;
      }
      const outer = strip.getBoundingClientRect();
      const inner = on.getBoundingClientRect();
      const box = {
        x: inner.left - outer.left - strip.clientLeft + strip.scrollLeft,
        y: inner.top - outer.top - strip.clientTop,
        w: inner.width,
        h: inner.height,
      };
      if (moved && last && Math.abs(last.x - box.x) > 1) {
        pill.dataset.direction = box.x > last.x ? "right" : "left";
        const drop = document.createElement("span");
        drop.className = "goo-tabs__drop";
        drop.style.setProperty("--from", last.x + last.w / 2 + "px");
        drop.style.setProperty("--to", box.x + box.w / 2 + "px");
        drop.style.setProperty("--size", Math.round(box.h * 0.78) + "px");
        drop.style.top = box.y + box.h / 2 + "px";
        drop.addEventListener("animationend", () => drop.remove());
        goo.append(drop);
      }
      last = box;
      pill.style.opacity = "1";
      pill.style.left = box.x + "px";
      pill.style.right = Math.max(0, strip.clientWidth - box.x - box.w) + "px";
      pill.style.top = box.y + "px";
      pill.style.height = box.h + "px";
    };
    place(false);
    if (typeof MutationObserver !== "undefined") {
      const states = new MutationObserver(() => place(true));
      states.observe(strip, {
        attributes: true,
        subtree: true,
        attributeFilter: ["class", "aria-selected", "aria-checked", "data-state", "aria-current"],
      });
      observers.push(states);
    }
    if (typeof ResizeObserver !== "undefined") {
      const size = new ResizeObserver(() => place(false));
      size.observe(strip);
      observers.push(size);
    }
  }

  function scan() {
    if (!isNext()) return;
    attached.forEach((_, strip) => {
      if (!strip.isConnected) detach(strip);
    });
    document.querySelectorAll(STRIPS).forEach(attach);
  }

  function touchesStrip(node) {
    if (node.nodeType !== 1) return false;
    return node.matches(STRIPS) || node.closest(STRIPS) !== null || node.querySelector(STRIPS) !== null;
  }

  function relevant(mutations) {
    for (const mutation of mutations) {
      for (const node of mutation.addedNodes) if (touchesStrip(node)) return true;
    }
    return false;
  }

  let pending = false;
  function schedule() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => {
      pending = false;
      scan();
    });
  }

  let body = null;

  function follow() {
    if (!isNext()) {
      if (body) body.disconnect();
      body = null;
      teardown();
      return;
    }
    if (!body) {
      body = new MutationObserver((mutations) => {
        if (relevant(mutations)) schedule();
      });
      body.observe(document.body, { childList: true, subtree: true });
    }
    schedule();
  }

  function start() {
    scan();
    if (typeof MutationObserver === "undefined") return;
    follow();
    new MutationObserver(follow).observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-look"],
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
