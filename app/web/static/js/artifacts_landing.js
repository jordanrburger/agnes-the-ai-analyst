/*
 * /artifacts — "What can artifacts do?" (templates/_artifacts_landing.html).
 *
 *   - "Try it" on a situation card opens #art-try-modal filled from the
 *     button's data-try-* attributes: a ready-to-copy prompt for the user's
 *     assistant, the docs link and, where there is one, a walkthrough.
 *   - The compact strip's open/collapsed state is remembered per browser
 *     (localStorage "agnes.artifacts.landing"); the template restores it
 *     before first paint, this file records the change.
 *   - "New artifact" in the full landing reuses the toolbar's dialog.
 *
 * Every value is set through textContent / setAttribute, never innerHTML.
 */
(function () {
  "use strict";

  var STORAGE_KEY = "agnes.artifacts.landing";

  function $(id) { return document.getElementById(id); }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }
    // Fallback for a plain-http dev host: a hidden textarea + execCommand.
    return new Promise(function (resolve, reject) {
      var area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy") ? resolve() : reject(new Error("copy failed")); }
      catch (err) { reject(err); }
      finally { document.body.removeChild(area); }
    });
  }

  function initTryDialog() {
    var modal = $("art-try-modal");
    if (!modal) return;
    var copyBtn = $("art-try-copy");
    var lastTrigger = null;

    function close() {
      modal.classList.remove("is-open");
      if (lastTrigger) lastTrigger.focus();
    }

    function open(btn) {
      lastTrigger = btn;
      var d = btn.dataset;
      $("art-try-title").textContent = d.tryTitle || "";
      $("art-try-story").textContent = d.tryStory || "";
      $("art-try-prompt").textContent = d.tryPrompt || "";
      var docs = $("art-try-docs");
      docs.setAttribute("href", d.tryDocs || "#");
      docs.textContent = "Guide: " + (d.tryDocsLabel || "Artifacts");
      var guideWrap = $("art-try-guide-wrap");
      if (d.tryGuide) {
        var guide = $("art-try-guide");
        guide.setAttribute("href", d.tryGuide);
        guide.textContent = "Walkthrough: " + (d.tryGuideLabel || "guide");
        guideWrap.hidden = false;
      } else {
        guideWrap.hidden = true;
      }
      copyBtn.textContent = "Copy prompt";
      modal.classList.add("is-open");
      copyBtn.focus();
    }

    document.addEventListener("click", function (e) {
      var btn = e.target.closest(".al-try");
      if (btn) { e.preventDefault(); open(btn); }
    });
    $("art-try-close").addEventListener("click", close);
    modal.addEventListener("click", function (e) { if (e.target === modal) close(); });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && modal.classList.contains("is-open")) close();
    });
    copyBtn.addEventListener("click", function () {
      copyText($("art-try-prompt").textContent).then(
        function () { copyBtn.textContent = "Copied"; },
        function () { copyBtn.textContent = "Select and copy the text"; }
      );
    });
  }

  function initStrip() {
    var strip = $("art-landing-strip");
    if (!strip) return;
    strip.addEventListener("toggle", function () {
      try {
        if (strip.open) window.localStorage.removeItem(STORAGE_KEY);
        else window.localStorage.setItem(STORAGE_KEY, "collapsed");
      } catch (_) { /* no storage — the state is simply not remembered */ }
    });
  }

  function initNew() {
    document.querySelectorAll("[data-al-new]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var toolbarBtn = $("pub-new-btn");
        if (toolbarBtn) toolbarBtn.click();
      });
    });
  }

  function init() { initTryDialog(); initStrip(); initNew(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
