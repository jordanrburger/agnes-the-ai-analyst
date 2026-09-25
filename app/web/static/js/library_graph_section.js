// Fetches the collection detail page's Facts section after paint — and, on a
// file's detail page, its "What the knowledge graph learned" card (TEAG-237).
//
// The section used to render inline, which put `collection_graph_summary`
// (4.9s of a 6.2s render on a 292k-file / 805k-fact collection) between the
// reader and a page whose other content was already resolved — and, because
// the route ran on the single event loop, between every OTHER request and the
// server too. Same shape as the Library index's folder peek
// (`GET /library/{slug}/peek`): render the page, then fill this in.
//
// An empty body means "no facts this caller can read". The container is then
// REMOVED rather than left showing a heading with nothing under it — the
// inline version rendered no section at all in that case, and the lazy one
// must end up at the same DOM.
(function () {
  "use strict";

  function load() {
    var box = document.getElementById("facts-lazy");
    if (!box) return;
    var url = box.getAttribute("data-facts-url");
    if (!url) {
      box.remove();
      return;
    }

    fetch(url, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (resp) {
        if (!resp.ok) throw new Error("facts fragment: HTTP " + resp.status);
        return resp.text();
      })
      .then(function (html) {
        if (!html.trim()) {
          box.remove();
          return;
        }
        // Swap the placeholder for the fragment rather than filling it: the
        // detail pages' panel styles select `.detail-main > .detail-section`,
        // so a section left nested inside this wrapper rendered unboxed while
        // every card around it had a panel.
        var tpl = document.createElement("template");
        tpl.innerHTML = html;
        box.replaceWith(tpl.content);
        // Only now is #facts-section in the DOM, so a link that arrived
        // pointing at it (the Files pager carries `facts_page`, and the
        // section's own pager anchors there) could not scroll to it during
        // load. Honour that intent once the content exists.
        if (window.location.hash === "#facts-section") {
          var target = document.getElementById("facts-section");
          if (target) target.scrollIntoView();
        }
      })
      .catch(function (err) {
        // A failed fetch must not leave "Loading facts…" on screen for good:
        // say what happened and offer the page back, the way the section's
        // own absence is never silent about being deliberate.
        console.error(err);
        var note = box.querySelector(".facts-loading");
        if (note) note.textContent = "Facts could not be loaded. Reload the page to try again.";
      });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", load);
  } else {
    load();
  }
})();
