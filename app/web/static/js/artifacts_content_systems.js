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
    doc.innerHTML = window.AgnesMarkdown.render(src.textContent);
  })();
})();
