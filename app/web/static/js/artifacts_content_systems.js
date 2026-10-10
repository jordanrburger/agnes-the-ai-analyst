(function () {
  "use strict";

  function $(id) { return document.getElementById(id); }
  function openModal(el) { if (el) el.classList.add("is-open"); }
  function closeModal(el) { if (el) el.classList.remove("is-open"); }

  function toast(kind, msg) {
    if (window.appToast) window.appToast({ kind: kind, msg: msg });
  }

  document.querySelectorAll("[data-copy-target]").forEach(function (btn) {
    btn.addEventListener("click", async function () {
      const source = $(btn.getAttribute("data-copy-target"));
      if (!source) return;
      const text = "value" in source ? source.value : source.textContent;
      try {
        await navigator.clipboard.writeText(text);
        toast("success", "Copied");
      } catch (_) {
        toast("error", "Could not copy, select and copy manually");
      }
    });
  });

  (function addDialog() {
    const modal = $("cs-add-modal");
    if (!modal) return;
    const openBtn = $("cs-add-btn");
    const closeBtn = $("cs-add-close");
    if (openBtn) openBtn.addEventListener("click", function () { openModal(modal); });
    if (closeBtn) closeBtn.addEventListener("click", function () { closeModal(modal); });
    modal.addEventListener("click", function (e) { if (e.target === modal) closeModal(modal); });
  })();

  (function renderExample() {
    const src = $("cs-example-src");
    const doc = $("cs-example-doc");
    if (!src || !doc || !window.AgnesMarkdown) return;
    let sections = [];
    try { sections = JSON.parse(doc.getAttribute("data-sections") || "[]"); } catch (_) { sections = []; }
    const byId = new Map();
    sections.forEach(function (s) { byId.set(s.id, s); });
    const prefix = "CSMARK" + "XQ";
    const text = src.textContent.replace(/^[ \t]*<!--\s*cs:([a-z0-9-]+)\s*-->[ \t]*$/gm, function (_, id) {
      return "\n" + prefix + id + "\n";
    });
    doc.innerHTML = window.AgnesMarkdown.render(text);
    doc.querySelectorAll("p").forEach(function (p) {
      const t = p.textContent.trim();
      if (t.indexOf(prefix) !== 0) return;
      const sec = byId.get(t.slice(prefix.length));
      const label = document.createElement("div");
      label.className = "csg-mark";
      if (sec) {
        const parts = ["Section: " + sec.title, sec.presence];
        if (sec.max_words) parts.push("\u2264" + sec.max_words + " words");
        label.textContent = parts.join(" \u00b7 ");
      }
      p.replaceWith(label);
    });
    const toggle = $("cs-struct-toggle");
    if (toggle) {
      toggle.addEventListener("change", function () { doc.classList.toggle("is-plain", !toggle.checked); });
    }
  })();

  (function renderShowcase() {
    const src = $("cs-showcase-src");
    const doc = $("cs-showcase-doc");
    if (!src || !doc || !window.AgnesMarkdown) return;
    doc.innerHTML = window.AgnesMarkdown.render(src.textContent);
  })();

  (function tabs() {
    const strip = document.querySelector('.tab-strip[aria-label="Content system views"]');
    if (!strip) return;
    const panels = { example: $("cs-example-section"), guide: $("cs-guide") };
    strip.querySelectorAll("[data-tab]").forEach(function (tab) {
      tab.addEventListener("click", function () {
        strip.querySelectorAll("[data-tab]").forEach(function (t) {
          t.classList.toggle("is-active", t === tab);
          t.setAttribute("aria-selected", t === tab ? "true" : "false");
        });
        Object.keys(panels).forEach(function (k) {
          if (panels[k]) panels[k].hidden = k !== tab.getAttribute("data-tab");
        });
      });
    });
  })();
})();
