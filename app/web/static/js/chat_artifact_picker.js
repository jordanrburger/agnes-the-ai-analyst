/* =====================================================================
 * chat_artifact_picker.js — attach an artifact to the CURRENT conversation
 * from the composer's "+" menu (Ask Agnes in Artifacts, #2983 PR D).
 *
 * The "+ → Artifact" item opens a searchable picker over the artifacts the
 * reader can read (`GET /api/artifacts?view=all&q=…`, the same list as
 * /artifacts); the search box also takes a pasted link — a reader-host URL
 * (`https://<artifacts host>/p/<share id>…`), a main-origin one
 * (`/artifacts/<id>`, `/artifacts/<id>/ask`), or `/chat?artifact=<ref>` —
 * from which only the REFERENCE is taken client-side. What is picked is
 * staged as a text-only chip above the composer and sent with the reader's
 * NEXT message as `artifacts: [{ref}]` on the `user_msg` frame; the server
 * resolves every ref as the sender and refuses the whole message when one
 * is not readable (`app/chat/artifact_attachments.py`). Nothing is fetched,
 * run or charged before Send.
 *
 * This file holds the pure parts (ref extraction, filtering, the chip
 * label, the staged list with its cap and de-duplication) and the chip
 * strip's rendering; the dialog's fetch and DOM wiring live in chat.js
 * next to the other "+" dialogs. Classic script (no module syntax) so
 * `tests/test_chat_artifact_picker_js.py` can run the pure parts under
 * node; chat.js (a module) reads `window.ChatArtifactPicker`.
 * ===================================================================== */

(function (window) {
  "use strict";

  /* The cap the server re-applies (`ATTACH_MAX`): a sixth chip is refused
     here so the reader is told at the click, not at Send. */
  var MAX = 5;
  /* An artifact id or share id is url-safe token output; a ref shaped
     otherwise can only be a typo or a URL, and the server refuses it. */
  var REF_RE = /^[A-Za-z0-9_-]{1,64}$/;

  /* The reference in a pasted value, or null: a bare id/share id, a
     reader-host link (`/p/<share id>`, optionally `/v/<n>`, `/embed`, a
     query), a main-origin artifact page (`/artifacts/<id>`, `/ask`,
     `?v=`), or a Discuss link (`/chat?artifact=<ref>`). Only the path is
     read — never a hostname the reader could not have typed anyway. */
  function parseRef(input) {
    var value = String(input == null ? "" : input).trim();
    if (!value) return null;
    if (REF_RE.test(value)) return value;
    var url;
    try {
      url = new URL(value, "https://placeholder.invalid/");
    } catch (_) {
      return null;
    }
    var fromQuery = url.searchParams.get("artifact");
    if (fromQuery && REF_RE.test(fromQuery)) return fromQuery;
    var parts = url.pathname.split("/").filter(Boolean);
    for (var i = 0; i + 1 < parts.length; i++) {
      if ((parts[i] === "p" || parts[i] === "artifacts") && REF_RE.test(parts[i + 1])) return parts[i + 1];
    }
    return null;
  }

  /* Rows whose title, owner name or owner email contain `query`
     (case-insensitive); every row for an empty query. Pure. */
  function filterRows(rows, query) {
    var q = String(query == null ? "" : query).trim().toLowerCase();
    if (!Array.isArray(rows)) return [];
    if (!q) return rows.slice();
    return rows.filter(function (row) {
      var hay = [row && row.title, row && row.owner_name, row && row.owner_email]
        .map(function (v) { return typeof v === "string" ? v.toLowerCase() : ""; })
        .join("\n");
      return hay.indexOf(q) >= 0;
    });
  }

  /* The rows the dialog shows: rows the server answered FOR the query in the
     box (`loadedQuery`, trim and case aside) are the answer as-is — it
     searches summary, keywords and tags too, and a title/owner re-filter
     here hid those hits. For any OTHER input — the unqueried initial page,
     or a query typed since the last answer came back — they are narrowed
     client-side while the server's answer to it is on its way: an old
     answer left as-is kept stale rows clickable (Devin on #3021). Pure. */
  function rowsToShow(rows, loadedQuery, query) {
    var loaded = String(loadedQuery == null ? "" : loadedQuery).trim().toLowerCase();
    var typed = String(query == null ? "" : query).trim().toLowerCase();
    if (loaded && loaded === typed) return Array.isArray(rows) ? rows.slice() : [];
    return filterRows(rows, query);
  }

  /* One staged item from a list row: the internal id is the reference a
     grant opens (a row is listed only for a reader with one). */
  function isReaderUrl(url) {
    if (typeof url !== "string") return false;
    if (/^https:\/\//.test(url)) return true;
    var origin = typeof document !== "undefined" && document.body ? document.body.dataset.artifactReaderOrigin || "" : "";
    if (!origin || !/^http:\/\//.test(url)) return false;
    try { return new URL(url).origin === origin; } catch (_) { return false; }
  }

  function itemFromRow(row) {
    if (!row || typeof row.id !== "string") return null;
    var item = {
      ref: row.id,
      id: row.id,
      title: typeof row.title === "string" ? row.title : "",
      version: Number.isInteger(row.head_version) ? row.head_version : null,
    };
    if (isReaderUrl(row.url)) item.url = row.url;
    return item;
  }

  /* One staged item from a pasted reference; `rows` (the loaded list) lends
     the title and version when the ref names a listed artifact, by id or
     by CURRENT share id. A ref the list does not know is sent as it is —
     the server decides whether it opens. */
  function itemFromRef(ref, rows) {
    if (typeof ref !== "string" || !REF_RE.test(ref)) return null;
    var known = (Array.isArray(rows) ? rows : []).filter(function (row) {
      return row && (row.id === ref || row.share_id === ref);
    })[0];
    if (known) {
      var item = itemFromRow(known);
      item.ref = ref;
      return item;
    }
    return { ref: ref, id: null, title: "", version: null };
  }

  /* "<title> · vN" — the chip's text. No markup: the title is the author's. */
  function chipLabel(item) {
    var title = item && typeof item.title === "string" && item.title.trim() ? item.title.trim() : "";
    if (!title) title = item && item.ref ? "Artifact " + item.ref : "Artifact";
    if (title.length > 60) title = title.slice(0, 59) + "…";
    return item && Number.isInteger(item.version) ? title + " · v" + item.version : title;
  }

  /* ---- the staged list ---------------------------------------------- */

  var staged = [];
  var listeners = [];

  function _key(item) {
    return item.id ? "id:" + item.id : "ref:" + item.ref;
  }

  function _notify() {
    for (var i = 0; i < listeners.length; i++) {
      try { listeners[i](staged.slice()); } catch (_) { /* a listener's failure is its own */ }
    }
  }

  /* "added" | "duplicate" | "full" | "invalid". The same artifact reached
     by its id and by its share id is one chip. `ignoreCap` is for a
     restore that must not drop anything (see `restore`). */
  function _add(item, ignoreCap) {
    if (!item || typeof item.ref !== "string" || !REF_RE.test(item.ref)) return "invalid";
    var key = _key(item);
    for (var i = 0; i < staged.length; i++) {
      if (_key(staged[i]) === key || staged[i].ref === item.ref) return "duplicate";
    }
    if (!ignoreCap && staged.length >= MAX) return "full";
    var kept = { ref: item.ref, id: item.id || null, title: item.title || "", version: item.version };
    if (typeof item.url === "string" && item.url) kept.url = item.url;
    staged.push(kept);
    _notify();
    return "added";
  }

  function stage(item) {
    return _add(item, false);
  }

  function unstage(ref) {
    var before = staged.length;
    staged = staged.filter(function (item) { return item.ref !== ref; });
    if (staged.length !== before) _notify();
  }

  function list() { return staged.slice(); }
  function count() { return staged.length; }
  function isFull() { return staged.length >= MAX; }

  /* Over the cap: only a restore that must not drop anything gets the list
     there (`restore(items, { overCap: true })`). The send is refused
     client-side until the reader is back under it (chat.js
     `_refuseOverCapArtifacts`), and the strip says so with this sentence. */
  function overCap() { return staged.length > MAX; }
  function overCapLabel() {
    if (!overCap()) return "";
    var extra = staged.length - MAX;
    var words = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];
    var n = extra <= words.length ? words[extra - 1] : String(extra);
    return staged.length + " of " + MAX + " — remove " + n + " to send";
  }

  /* The chips leave with the message — taken synchronously so the strip
     clears with the composer, in the same tick. */
  function take() {
    var out = staged;
    staged = [];
    if (out.length) _notify();
    return out;
  }

  /* Whether `items` fit beside what is staged, under the cap — the same
     de-duplication as `stage`, so an item already staged (by id or ref)
     costs no slot. Pure over the current list. */
  function canStage(items) {
    var seen = staged.slice();
    var extra = 0;
    for (var i = 0; i < (Array.isArray(items) ? items.length : 0); i++) {
      var item = items[i];
      if (!item || typeof item.ref !== "string" || !REF_RE.test(item.ref)) continue;
      var key = _key(item);
      var dup = false;
      for (var j = 0; j < seen.length; j++) {
        if (_key(seen[j]) === key || seen[j].ref === item.ref) { dup = true; break; }
      }
      if (dup) continue;
      seen.push(item);
      extra += 1;
    }
    return staged.length + extra <= MAX;
  }

  /* A message's chips back into the list, ahead of whatever is staged —
     whole or not at all: true when every item is now staged, false (and
     nothing changed) when they would not fit under the cap. Restoring
     under the cap by re-staging used to evict the reader's newer picks
     silently; a refused message's Restore keeps
     the message and says so instead. `{ overCap: true }` is for the chips
     of a submit whose connection failed before it left: there is no row to
     keep them on, so they are NEVER dropped — the list goes over the cap,
     the strip says "6 of 5 — remove one to send", and the send waits. */
  function restore(items, opts) {
    if (!Array.isArray(items) || !items.length) return true;
    var overCapMode = !!(opts && opts.overCap);
    if (!overCapMode && !canStage(items)) return false;
    var merged = items.concat(staged);
    staged = [];
    for (var i = 0; i < merged.length; i++) _add(merged[i], overCapMode);
    _notify();
    return true;
  }

  function clear() {
    if (!staged.length) return;
    staged = [];
    _notify();
  }

  function onChange(fn) {
    if (typeof fn === "function") listeners.push(fn);
  }

  /* The wire shape: refs only. The server learns titles on its own. */
  function toWire(items) {
    return (items || []).map(function (item) { return { ref: item.ref }; });
  }

  /* ---- the chip strip ------------------------------------------------ */

  /* Chips are built with createElement + textContent throughout — a title
     is author-written text reaching the DOM. `makeIcon` (chat.js hands in
     its inline-icon factory) may return null; the chip then carries a
     text glyph. */
  function bindStrip(strip, makeIcon, extraAction) {
    if (!strip) return;
    var doc = strip.ownerDocument || window.document;
    function render(items) {
      while (strip.firstChild) strip.removeChild(strip.firstChild);
      strip.hidden = !items.length;
      for (var i = 0; i < items.length; i++) {
        (function (item) {
          var chip = doc.createElement("span");
          chip.className = "cloud-chat-attachment cloud-chat-artifact-chip";
          chip.dataset.ref = item.ref;
          var thumb = doc.createElement("span");
          thumb.className = "cloud-chat-attachment-thumb is-generic";
          var icon = typeof makeIcon === "function" ? makeIcon("file-text") : null;
          if (icon) thumb.appendChild(icon);
          else thumb.textContent = "doc";
          chip.appendChild(thumb);
          var name = doc.createElement("span");
          name.className = "cloud-chat-attachment-name";
          name.textContent = chipLabel(item);
          name.title = chipLabel(item);
          chip.appendChild(name);
          var extra = typeof extraAction === "function" ? extraAction(item) : null;
          if (extra) chip.appendChild(extra);
          var remove = doc.createElement("button");
          remove.type = "button";
          remove.className = "cloud-chat-attachment-remove";
          remove.setAttribute("aria-label", "Remove " + chipLabel(item));
          remove.textContent = "✕";
          remove.addEventListener("click", function () { unstage(item.ref); });
          chip.appendChild(remove);
          strip.appendChild(chip);
        })(items[i]);
      }
      if (overCap()) {
        var over = doc.createElement("span");
        over.className = "cloud-chat-artifact-overcap";
        over.setAttribute("role", "status");
        over.textContent = overCapLabel();
        strip.appendChild(over);
      }
    }
    onChange(render);
    render(staged);
  }

  window.ChatArtifactPicker = {
    MAX: MAX,
    parseRef: parseRef,
    filterRows: filterRows,
    rowsToShow: rowsToShow,
    itemFromRow: itemFromRow,
    itemFromRef: itemFromRef,
    chipLabel: chipLabel,
    stage: stage,
    unstage: unstage,
    list: list,
    count: count,
    isFull: isFull,
    overCap: overCap,
    overCapLabel: overCapLabel,
    take: take,
    canStage: canStage,
    restore: restore,
    clear: clear,
    onChange: onChange,
    toWire: toWire,
    bindStrip: bindStrip,
  };
})(window);
