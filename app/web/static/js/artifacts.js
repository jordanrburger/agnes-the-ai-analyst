/* =====================================================================
 * artifacts.js — the Artifacts web section (plan Task 11).
 *
 * Every write is a `fetch` against the REST API (`credentials:
 * "same-origin"` — Origin-gated, no CSRF token needed) built in
 * `app/api/artifacts.py` / `app/api/artifact_comments.py` /
 * `app/api/design_systems.py` / `app/api/artifacts_admin.py`. The page
 * itself is a plain server render (`app/web/router.py`), so every action
 * here finishes with a full reload rather than a client-side patch — the
 * server-rendered table/section is always the truth after that reload.
 *
 * Confirmations use `window.confirmModal` (modal.js) — never `confirm()`.
 * The "New artifact"/"New design system" dialogs are static markup using
 * the same `.modal-backdrop`/`.modal-card`/`.modal-actions` building blocks
 * modal.js's own dialogs render (style-custom.css), with `.modal-overlay` so
 * the app-global Escape handler (_app_scripts.html) closes them for free.
 * ===================================================================== */
(function () {
  "use strict";

  function $(id) { return document.getElementById(id); }

  /** The message worth showing a human from an Artifacts API error body
   *  (`{"detail": {"error": "...", "message": "...", "hint": "..."}}` —
   *  see `src.artifacts.errors.ArtifactError.as_dict`). */
  async function errorMessage(res, fallback) {
    try {
      const body = await res.json();
      const detail = body && body.detail;
      if (detail && typeof detail === "object") {
        let msg = detail.message || detail.error || fallback;
        if (detail.hint) msg += " (" + detail.hint + ")";
        return msg;
      }
      if (typeof detail === "string" && detail) return detail;
    } catch (_) { /* empty or non-JSON body */ }
    return fallback + " (HTTP " + res.status + ")";
  }

  let sheetBatch = null;
  function showErr(el, msg) {
    if (!el) return;
    if (sheetBatch) sheetBatch.failed = true;
    el.textContent = msg;
    el.hidden = false;
  }
  function clearErr(el) {
    if (!el) return;
    el.hidden = true;
    el.textContent = "";
  }
  function setBusy(btn, busy, label) {
    if (!btn) return;
    btn.disabled = busy;
    if (label) btn.textContent = label;
  }

  function openModal(el) { if (el) el.classList.add("is-open"); }
  function closeModal(el) { if (el) el.classList.remove("is-open"); }

  function toast(kind, msg) {
    if (sheetBatch && kind === "success") return;
    if (window.appToast) window.appToast({ kind: kind, msg: msg });
  }

  async function postJSON(url, payload) {
    return fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  }
  async function patchJSON(url, payload) {
    return fetch(url, {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  }
  async function putJSON(url, payload) {
    return fetch(url, {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
  }
  async function del(url) {
    return fetch(url, { method: "DELETE", credentials: "same-origin" });
  }

  function readFileText(file) {
    return new Promise(function (resolve, reject) {
      const reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result || "")); };
      reader.onerror = function () { reject(reader.error || new Error("could not read file")); };
      reader.readAsText(file);
    });
  }

  // ── /artifacts — "New artifact" ──────────────────────────────────
  (function newArtifactDialog() {
    const modal = $("pub-new-modal");
    if (!modal) return;

    const openBtn = $("pub-new-btn");
    const cancelBtn = $("pub-new-cancel");
    const submitBtn = $("pub-new-submit");
    const errEl = $("pub-new-err");
    const uploadModeBtn = $("pub-new-mode-upload");
    const pasteModeBtn = $("pub-new-mode-paste");
    const dropEl = $("pub-new-drop");
    const fileNameEl = $("pub-new-file-name");
    const pasteField = $("pub-new-paste-field");
    const fileInput = $("pub-new-file");
    const markdownInput = $("pub-new-markdown");
    const titleInput = $("pub-new-title-input");
    const visibilitySelect = $("pub-new-visibility");
    const designSystemSelect = $("pub-new-design-system");
    const contentSystemSelect = $("pub-new-content-system");
    const writingStyleSelect = $("pub-new-writing-style");

    // The mode switch is `ds.tabs(kind='button')` — the design system's own
    // tab strip, so "which half of this form am I filling in" looks the same
    // as every other tab in the app. `.is-active` + aria-selected is that
    // component's state contract; nothing here invents a second one.
    function setMode(mode) {
      const upload = mode === "upload";
      [[uploadModeBtn, upload], [pasteModeBtn, !upload]].forEach(function (pair) {
        if (!pair[0]) return;
        pair[0].classList.toggle("is-active", pair[1]);
        pair[0].setAttribute("aria-selected", String(pair[1]));
      });
      if (dropEl) dropEl.hidden = !upload;
      pasteField.hidden = upload;
    }

    function showChosenFile() {
      const file = fileInput.files && fileInput.files[0];
      if (fileNameEl) fileNameEl.textContent = file ? file.name : "";
    }

    function reset() {
      clearErr(errEl);
      fileInput.value = "";
      markdownInput.value = "";
      titleInput.value = "";
      showChosenFile();
      setMode("upload");
      setBusy(submitBtn, false, "Publish");
    }

    if (openBtn) openBtn.addEventListener("click", function () { reset(); openModal(modal); fileInput.focus(); });
    if (new URLSearchParams(window.location.search).get("new") === "1") {
      reset();
      openModal(modal);
      fileInput.focus();
    }
    if (cancelBtn) cancelBtn.addEventListener("click", function () { closeModal(modal); });
    modal.addEventListener("click", function (e) { if (e.target === modal) closeModal(modal); });
    if (uploadModeBtn) uploadModeBtn.addEventListener("click", function () { setMode("upload"); });
    if (pasteModeBtn) pasteModeBtn.addEventListener("click", function () { setMode("paste"); });
    fileInput.addEventListener("change", showChosenFile);

    // Drag-and-drop onto the zone, the same affordance the Library's upload
    // zone offers — the <label> already forwards a click to the input.
    if (dropEl) {
      ["dragenter", "dragover"].forEach(function (evt) {
        dropEl.addEventListener(evt, function (e) { e.preventDefault(); dropEl.classList.add("is-drag"); });
      });
      ["dragleave", "drop"].forEach(function (evt) {
        dropEl.addEventListener(evt, function () { dropEl.classList.remove("is-drag"); });
      });
      dropEl.addEventListener("drop", function (e) {
        e.preventDefault();
        const files = e.dataTransfer && e.dataTransfer.files;
        if (files && files.length) { fileInput.files = files; showChosenFile(); }
      });
    }

    if (submitBtn) submitBtn.addEventListener("click", async function () {
      clearErr(errEl);
      const payload = {
        title: titleInput.value.trim() || null,
        visibility: visibilitySelect.value,
        design_system: designSystemSelect.value || null,
      };
      if (contentSystemSelect && contentSystemSelect.value) payload.content_system = contentSystemSelect.value;
      if (writingStyleSelect && writingStyleSelect.value) payload.writing_style = writingStyleSelect.value;
      try {
        const uploading = uploadModeBtn.getAttribute("aria-selected") === "true";
        if (uploading) {
          const file = fileInput.files && fileInput.files[0];
          if (!file) { showErr(errEl, "Choose a file to upload."); return; }
          const name = file.name.toLowerCase();
          const text = await readFileText(file);
          if (name.endsWith(".html") || name.endsWith(".htm")) payload.html = text;
          else if (name.endsWith(".md") || name.endsWith(".markdown")) payload.markdown = text;
          else { showErr(errEl, "Only .html/.htm or .md/.markdown files can be published."); return; }
        } else {
          const md = markdownInput.value;
          if (!md.trim()) { showErr(errEl, "Paste some Markdown, or switch to Upload file."); return; }
          payload.markdown = md;
        }
      } catch (e) {
        showErr(errEl, "Could not read the file: " + (e && e.message ? e.message : e));
        return;
      }

      setBusy(submitBtn, true, "Publishing…");
      try {
        const res = await postJSON("/api/artifacts", payload);
        if (!res.ok) { showErr(errEl, await errorMessage(res, "Could not create the Artifact")); return; }
        const pub = await res.json();
        window.location.assign("/artifacts/" + encodeURIComponent(pub.id));
      } catch (e) {
        showErr(errEl, "Could not create the Artifact: " + (e && e.message ? e.message : e));
      } finally {
        setBusy(submitBtn, false, "Publish");
      }
    });
  })();

  // ── Readable times ─────────────────────────────────────────────────────
  // "5 min ago" / "in 2 h" with the full local time as the tooltip — for
  // every `<time data-rel>` the server renders and every time this file
  // builds itself. Handles the future too (next refresh), which the global
  // datetime.js `formatRelative` does not.
  function parseTime(iso) {
    if (!iso) return null;
    if (window.AgnesTime && window.AgnesTime.parse) return window.AgnesTime.parse(String(iso));
    const d = new Date(iso);
    return isNaN(d.getTime()) ? null : d;
  }
  function relText(iso) {
    const d = parseTime(iso);
    if (!d) return "";
    const diff = Math.round((d.getTime() - Date.now()) / 1000);
    const future = diff > 0;
    const sec = Math.abs(diff);
    let span;
    if (sec < 45) return future ? "in a moment" : "just now";
    if (sec < 3600) span = Math.round(sec / 60) + " min";
    else if (sec < 86400) span = Math.round(sec / 3600) + " h";
    else if (sec < 86400 * 30) {
      const days = Math.round(sec / 86400);
      span = days + (days === 1 ? " day" : " days");
    } else {
      return d.toLocaleDateString();
    }
    return future ? "in " + span : span + " ago";
  }
  function fullTime(iso) {
    const d = parseTime(iso);
    return d ? d.toLocaleString() : "";
  }
  /** A `<time>` element reading "5 min ago", tooltip = local date + time. */
  function timeEl(iso) {
    const el = document.createElement("time");
    if (!iso) { el.textContent = "—"; return el; }
    el.setAttribute("datetime", String(iso));
    el.setAttribute("data-hydrated", "1");
    el.textContent = relText(iso) || String(iso);
    el.title = fullTime(iso);
    return el;
  }
  function hydrateRelTimes(root) {
    (root || document).querySelectorAll("time[data-rel]").forEach(function (el) {
      const iso = el.getAttribute("datetime");
      const text = relText(iso);
      if (!text) return;
      el.textContent = text;
      el.title = fullTime(iso);
    });
  }

  /** Build an element with a class and plain-text content — this page's
   *  one way of putting server or author text into the DOM. */
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = String(text);
    return node;
  }
  function cell(content, className) {
    const td = document.createElement("td");
    if (className) td.className = className;
    if (content instanceof Node) td.appendChild(content);
    else td.textContent = content == null ? "" : String(content);
    return td;
  }
  function messageRow(tbody, cols, text) {
    tbody.replaceChildren();
    const tr = document.createElement("tr");
    const td = cell(text);
    td.colSpan = cols;
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  // ── /artifacts/{id} — the detail page ──────────────────────────────────
  (function detailPage() {
    const page = document.querySelector(".artifact-detail-page");
    if (!page) return;
    const pubId = page.dataset.pubId;
    const base = "/api/artifacts/" + encodeURIComponent(pubId);
    const readerUrl = page.dataset.readerUrl || "";

    hydrateRelTimes(document);

    // Collapsible sections + "Show more" pagers live in js/detail_sections.js;
    // these two wrappers keep this file working if it is ever loaded alone.
    function sectionStatus(id, text) {
      if (window.AgnesDetailSections) window.AgnesDetailSections.setStatus(id, text);
    }
    function paginate(parent, opts) {
      if (window.AgnesDetailSections) window.AgnesDetailSections.paginate(parent, opts);
    }
    function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }

    // Choice cards (Data mode, who can open the link): the WHOLE card picks
    // its radio, not only the label text inside it. The label keeps working
    // natively; a click anywhere else on the card — except on a control of
    // its own (the technical-account select, a link) — clicks the radio,
    // which fires the same `change` the page already listens to.
    page.querySelectorAll(".pd-mode").forEach(function (card) {
      const radio = card.querySelector('input[type="radio"]');
      if (!radio) return;
      card.addEventListener("click", function (e) {
        if (e.target.closest("label, a, button, input, select, textarea, .pd-mode__extra")) return;
        if (!radio.checked) radio.click();
        radio.focus({ preventScroll: true });
      });
    });

    // Row menus (the version table's "⋯"): a <details>, so it opens from the
    // keyboard with no script. While open, its panel moves to <body> and is
    // placed next to the button (`position: fixed`): inside the table it
    // would be clipped by the scrolling wrap, offset by the animated section
    // (a transform makes that section the containing block) and painted
    // under the next section. One open at a time; Escape, an outside click
    // or picking an item closes it and puts the panel back.
    const rowMenus = Array.prototype.slice.call(page.querySelectorAll("details.pd-rowmenu")).map(function (menu) {
      return { menu: menu, btn: menu.querySelector("summary"), panel: menu.querySelector(".pd-rowmenu__panel") };
    }).filter(function (m) { return m.btn && m.panel; });
    function placeRowMenu(m) {
      const r = m.btn.getBoundingClientRect();
      const w = m.panel.offsetWidth;
      const h = m.panel.offsetHeight;
      const below = r.bottom + 6 + h <= window.innerHeight;
      m.panel.style.top = (below ? r.bottom + 6 : Math.max(8, r.top - 6 - h)) + "px";
      m.panel.style.left = Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8)) + "px";
    }
    function closeRowMenu(m, refocus) {
      if (!m.menu.open && m.panel.parentNode === m.menu) return;
      m.menu.open = false;
      if (m.panel.parentNode !== m.menu) m.menu.appendChild(m.panel);
      if (refocus) m.btn.focus();
    }
    rowMenus.forEach(function (m) {
      m.menu.addEventListener("toggle", function () {
        if (!m.menu.open) { closeRowMenu(m, false); return; }
        rowMenus.forEach(function (o) { if (o !== m) closeRowMenu(o, false); });
        document.body.appendChild(m.panel);
        placeRowMenu(m);
        const first = m.panel.querySelector(".pd-rowmenu__item");
        if (first) first.focus({ preventScroll: true });
      });
      m.panel.querySelectorAll(".pd-rowmenu__item").forEach(function (item) {
        item.addEventListener("click", function () { closeRowMenu(m, false); });
      });
      [m.menu, m.panel].forEach(function (node) {
        node.addEventListener("keydown", function (e) {
          if (e.key === "Escape" && m.menu.open) closeRowMenu(m, true);
        });
      });
    });
    if (rowMenus.length) {
      document.addEventListener("click", function (e) {
        rowMenus.forEach(function (m) {
          if (m.menu.open && !m.menu.contains(e.target) && !m.panel.contains(e.target)) closeRowMenu(m, false);
        });
      });
      // Follow the button while the page or the table wrap scrolls.
      function placeOpen() { rowMenus.forEach(function (m) { if (m.menu.open) placeRowMenu(m); }); }
      window.addEventListener("scroll", placeOpen, true);
      window.addEventListener("resize", placeOpen);
    }

    async function reload() {
      if (sheetBatch) { sheetBatch.reload = true; return; }
      window.location.reload();
    }
    const sheetSaves = new Map();
    function onSave(btn, run) {
      if (!btn) return;
      sheetSaves.set(btn, run);
      btn.addEventListener("click", run);
    }

    async function withConfirmedAction(opts, run) {
      const ok = await window.confirmModal(opts);
      if (!ok) return;
      try {
        const res = await run();
        if (!res.ok) {
          const msg = await errorMessage(res, "That did not work");
          if (window.alertModal) await window.alertModal(msg); else toast("error", msg);
          return;
        }
        toast("success", opts.successMsg || "Done");
        await reload();
      } catch (e) {
        const msg = "Request failed: " + (e && e.message ? e.message : e);
        if (window.alertModal) await window.alertModal(msg); else toast("error", msg);
      }
    }

    // Copy-link buttons (`.pd-copy[data-copy]`) — the header's "Copy link"
    // and the Other links rows.
    document.querySelectorAll(".pd-copy").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const text = btn.dataset.copy || "";
        try {
          await navigator.clipboard.writeText(text);
          toast("success", "Link copied");
        } catch (_) {
          toast("error", "Could not copy — select and copy manually");
        }
      });
    });

    // Sticky title bar: visible (and focusable) only while the header's
    // name/actions row is scrolled out of view.
    (function stickyBar() {
      const bar = $("pd-stickybar");
      const heroBar = document.querySelector(".detail-hero__title-row");
      if (!bar || !heroBar || !("IntersectionObserver" in window)) return;
      new IntersectionObserver(function (entries) {
        const hidden = !entries[0].isIntersecting;
        bar.classList.toggle("is-visible", hidden);
        bar.inert = !hidden;
      }).observe(heroBar);
    })();

    // ── Compare versions modal ───────────────────────────────────────────
    const compare = (function comparePanel() {
      const modal = $("pd-compare-modal");
      if (!modal) return null;
      const fromSel = $("pd-compare-from");
      const toSel = $("pd-compare-to");
      const stats = $("pd-compare-stats");
      const kindEl = $("pd-compare-kind");
      const diffEl = $("pd-compare-diff");
      const queriesWrap = $("pd-compare-queries");
      const queriesDiff = $("pd-compare-queries-diff");
      const tabs = { side: $("pd-compare-tab-side"), changes: $("pd-compare-tab-changes") };
      const panes = { side: $("pd-compare-side"), changes: $("pd-compare-changes") };
      let loadSeq = 0;

      function setTab(name) {
        Object.keys(tabs).forEach(function (key) {
          const on = key === name;
          if (tabs[key]) { tabs[key].classList.toggle("is-active", on); tabs[key].setAttribute("aria-selected", String(on)); }
          if (panes[key]) panes[key].hidden = !on;
        });
        if (name === "side") loadFrames();
      }
      Object.keys(tabs).forEach(function (key) {
        if (tabs[key]) tabs[key].addEventListener("click", function () { setTab(key); });
      });

      /** Render a unified diff as rows: +/− lines tinted, each hunk's
       *  unchanged gap folded into one "⋯ N unchanged lines" marker. The
       *  unified form carries three context lines around every change, so
       *  the fold is the gap BETWEEN hunks, computed from their headers. */
      function renderUnified(target, unified) {
        target.replaceChildren();
        const lines = String(unified || "").split("\n");
        let oldNo = 0, newNo = 0, lastOldEnd = 0, rows = 0;
        const hunkRe = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;
        lines.forEach(function (line) {
          if (line.startsWith("--- ") || line.startsWith("+++ ")) return;
          const m = hunkRe.exec(line);
          if (m) {
            oldNo = Number(m[1]);
            newNo = Number(m[3]);
            // A zero-length side's start is the line BEFORE the change.
            if (m[2] === "0") oldNo += 1;
            if (m[4] === "0") newNo += 1;
            const gap = oldNo - 1 - lastOldEnd;
            if (gap > 0) {
              target.appendChild(el("div", "pd-diff__fold", "⋯ " + gap + " unchanged line" + (gap === 1 ? "" : "s")));
            }
            return;
          }
          if (line === "") return;
          let kind = "ctx", sign = " ", text = line;
          if (line.startsWith("+")) { kind = "add"; sign = "+"; text = line.slice(1); }
          else if (line.startsWith("-")) { kind = "del"; sign = "−"; text = line.slice(1); }
          else if (line.startsWith(" ")) { text = line.slice(1); }
          else if (line.startsWith("\\")) { return; } // "\ No newline at end of file"
          const row = el("div", "pd-diff__row" + (kind === "ctx" ? "" : " is-" + kind));
          row.appendChild(el("span", "pd-diff__num", kind === "add" ? "" : oldNo));
          row.appendChild(el("span", "pd-diff__num", kind === "del" ? "" : newNo));
          row.appendChild(el("span", "pd-diff__sign", sign));
          row.appendChild(el("span", "pd-diff__text", text || " "));
          target.appendChild(row);
          rows += 1;
          if (kind !== "add") { lastOldEnd = oldNo; oldNo += 1; }
          if (kind !== "del") newNo += 1;
        });
        if (!rows) target.appendChild(el("div", "pd-diff__empty", "No differences."));
      }

      // Side by side: two sandboxed frames of the reader host's
      // `/v/{n}/embed` (the one reader route that names this origin in its
      // `frame-ancestors`). Loaded only while that tab is showing, so the
      // Changes tab never pays for two document renders.
      //
      // The reader host's session cookie does not ride into a frame whose
      // top-level page is another site, so each load first asks THIS origin
      // for single-use, two-minute codes (`POST .../embed-codes`) and puts
      // them in `?c=`. A code is spent by the frame's one request, so every
      // (re)load mints fresh ones; `loadedPair` stops a tab switch from
      // re-framing what is already showing.
      const frames = { from: $("pd-compare-frame-from"), to: $("pd-compare-frame-to") };
      const gate = $("pd-compare-gate");
      const gateText = $("pd-compare-gate-text");
      let sidePair = null;
      let loadedPair = null;
      let frameSeq = 0;

      function showGate(reason) {
        if (!gate) return;
        if (gateText) {
          gateText.textContent = reason === "password"
            ? "This artifact is password-protected. Open it once to unlock it on the reader host, then reopen this comparison."
            : "Open the artifact once to sign in on the reader host, then reopen this comparison.";
        }
        gate.hidden = false;
      }

      async function loadFrames() {
        if (!sidePair || !readerUrl || !panes.side || panes.side.hidden) return;
        const pair = sidePair.slice();
        const key = pair.join("..");
        if (loadedPair === key) return;
        loadedPair = key;
        const seq = ++frameSeq;
        const numbers = Array.from(new Set(pair.map(Number)));
        let codes = {};
        try {
          const res = await postJSON(base + "/embed-codes", { versions: numbers });
          if (res.ok) codes = ((await res.json()) || {}).codes || {};
        } catch (_) {
          codes = {};
        }
        if (seq !== frameSeq) return;
        [["from", pair[0], pair[1]], ["to", pair[1], pair[0]]].forEach(function (p) {
          const frame = frames[p[0]];
          if (!frame) return;
          const code = codes[String(p[1])];
          // Without a code the frame falls back to the reader's own session
          // (a same-site deployment) and, failing that, the gate page.
          // `vs` names the other side: the reader host then highlights the
          // blocks of text that differ (green on the newer, red on the older).
          const params = [];
          if (code) params.push("c=" + encodeURIComponent(code));
          if (String(p[2]) !== String(p[1])) params.push("vs=" + encodeURIComponent(p[2]));
          let src = readerUrl + "/v/" + encodeURIComponent(p[1]) + "/embed";
          if (params.length) src += "?" + params.join("&");
          frame.setAttribute("src", src);
        });
      }

      // A frame without a reader-host session gets the embed gate page,
      // which posts its reason here. Only a message from one of OUR frames
      // counts (the frames are sandboxed, so their origin is "null" — the
      // source window is the identity that can be checked).
      // Scroll together: a frame reports its scroll ratio, the other one
      // follows (the "Scroll together" checkbox turns it off). The frames
      // are sandboxed, so the source window is the identity checked.
      const scrollTogether = $("pd-compare-scroll-sync");
      window.addEventListener("message", function (e) {
        if (!e.data || e.data.type !== "agnes-embed-scroll") return;
        if (scrollTogether && !scrollTogether.checked) return;
        const from = frames.from && e.source === frames.from.contentWindow ? "from"
          : frames.to && e.source === frames.to.contentWindow ? "to" : null;
        if (!from) return;
        const other = frames[from === "from" ? "to" : "from"];
        if (other && other.contentWindow) {
          other.contentWindow.postMessage({ type: "agnes-embed-scroll-to", ratio: Number(e.data.ratio) || 0 }, "*");
        }
      });

      window.addEventListener("message", function (e) {
        const fromOurFrame = Object.keys(frames).some(function (k) {
          return frames[k] && e.source === frames[k].contentWindow;
        });
        if (!fromOurFrame || !e.data || e.data.type !== "agnes-artifact-embed-gate") return;
        // A spent or refused code lands here too: let the next load retry.
        loadedPair = null;
        showGate(e.data.reason);
      });

      function setSideLinks(a, b) {
        const pairs = [["pd-compare-side-from", "pd-compare-side-from-title", a], ["pd-compare-side-to", "pd-compare-side-to-title", b]];
        pairs.forEach(function (p) {
          const link = $(p[0]);
          const title = $(p[1]);
          if (link && readerUrl) link.href = readerUrl + "/v/" + encodeURIComponent(p[2]);
          if (title) title.textContent = "v" + p[2];
        });
        sidePair = [a, b];
        if (gate) gate.hidden = true;
        loadFrames();
      }

      async function load() {
        let a = Number(fromSel.value), b = Number(toSel.value);
        if (a > b) { const t = a; a = b; b = t; }
        setSideLinks(a, b);
        const seq = ++loadSeq;
        stats.replaceChildren();
        kindEl.textContent = "Loading…";
        diffEl.replaceChildren();
        queriesWrap.hidden = true;
        if (a === b) {
          kindEl.textContent = "Pick two different versions.";
          return;
        }
        try {
          const res = await fetch(base + "/diff/" + a + ".." + b + "?fmt=json", { credentials: "same-origin" });
          if (seq !== loadSeq) return;
          if (!res.ok) { kindEl.textContent = await errorMessage(res, "Could not compare these versions"); return; }
          const body = await res.json();
          if (seq !== loadSeq) return;
          const s = body.stats || {};
          stats.appendChild(el("span", "is-add", "+" + (s.added || 0)));
          stats.appendChild(el("span", "is-del", "−" + (s.removed || 0)));
          kindEl.textContent = "v" + a + " → v" + b + " · comparing the " + (body.kind === "markdown" ? "Markdown source" : "built HTML");
          renderUnified(diffEl, body.unified);
          const q = body.queries_diff;
          if (q) {
            queriesWrap.hidden = false;
            if (!q.changed) { queriesDiff.replaceChildren(el("div", "pd-diff__empty", "The data queries did not change.")); }
            else if (typeof q.unified === "string") renderUnified(queriesDiff, q.unified);
            else {
              // Readers get which queries changed, never their SQL (Editors only).
              const names = q.queries || {};
              const parts = [["Added", names.added], ["Removed", names.removed], ["Changed", names.changed]]
                .filter(function (p) { return p[1] && p[1].length; })
                .map(function (p) { return p[0] + ": " + p[1].join(", "); });
              queriesDiff.replaceChildren(el("div", "pd-diff__empty", parts.length ? parts.join(" · ") : "The data queries changed."));
            }
          }
        } catch (e) {
          if (seq === loadSeq) kindEl.textContent = "Could not compare these versions: " + (e && e.message ? e.message : e);
        }
      }

      fromSel.addEventListener("change", load);
      toSel.addEventListener("change", load);
      $("pd-compare-close").addEventListener("click", function () { closeModal(modal); });
      modal.addEventListener("click", function (e) { if (e.target === modal) closeModal(modal); });

      return {
        open: function (from, to) {
          fromSel.value = String(from);
          toSel.value = String(to);
          setTab("changes");
          openModal(modal);
          load();
        },
      };
    })();

    (function shareDialog() {
      const buttons = document.querySelectorAll("[data-pd-share]");
      if (!buttons.length) return;
      let opener = null;
      function openShare(btn) {
        const mount = document.querySelector('[data-agnes-island="share-dialog"]');
        if (!mount || mount.dataset.ready !== "1") {
          toast("error", "Sharing is still loading. Try again in a moment.");
          return;
        }
        opener = btn;
        document.dispatchEvent(new CustomEvent("agnes:share-dialog-open", {
          detail: {
            resourceType: "artifact",
            resourceId: pubId,
            title: page.dataset.pubTitle || "",
            isAdmin: page.dataset.isAdmin === "true",
            linkUrl: page.dataset.shareLink || "",
            publicLinks: page.dataset.publicLinks === "true",
            instanceName: page.dataset.instanceName || "",
          },
        }));
      }
      buttons.forEach(function (btn) {
        btn.addEventListener("click", function () { openShare(btn); });
      });
      document.addEventListener("agnes:share-dialog-saved", function (e) {
        if ((e.detail || {}).resourceId === pubId) window.location.reload();
      });
      document.addEventListener("agnes:share-dialog-closed", function () {
        const back = opener;
        opener = null;
        if (back && back.isConnected) window.setTimeout(function () { back.focus(); }, 60);
      });
    })();

    document.addEventListener("agnes:artifact-compare", function (e) {
      const pair = e.detail || {};
      if (compare && pair.from && pair.to) compare.open(pair.from, pair.to);
    });

    // Versions table: compare / pin / delete.
    page.querySelectorAll("[data-pub-action]").forEach(function (btn) {
      const action = btn.dataset.pubAction;
      const number = btn.dataset.version;
      if (action === "compare") {
        btn.addEventListener("click", function () {
          if (compare) compare.open(btn.dataset.from, btn.dataset.to);
        });
      } else if (action === "pin") {
        btn.addEventListener("click", function () {
          withConfirmedAction(
            { title: "Pin v" + number + " as head?", message: "Readers see this version until you change it again.", confirmText: "Pin", danger: false, successMsg: "Head pinned to v" + number },
            function () { return putJSON(base + "/head", { mode: "pinned", number: Number(number) }); }
          );
        });
      } else if (action === "delete-version") {
        btn.addEventListener("click", function () {
          withConfirmedAction(
            { title: "Delete v" + number + "?", message: "This cannot be undone.", confirmText: "Delete", successMsg: "Deleted v" + number },
            function () { return del(base + "/versions/" + encodeURIComponent(number)); }
          );
        });
      }
    });

    const renameBtn = $("pd-rename");
    if (renameBtn) renameBtn.addEventListener("click", async function () {
      const current = page.dataset.pubTitle || "";
      const entered = await window.promptModal({ title: "Rename artifact", defaultValue: current, confirmText: "Rename" });
      const title = entered === null ? "" : entered.trim();
      if (!title || title === current) return;
      const res = await patchJSON(base, { title: title });
      if (!res.ok) { const msg = await errorMessage(res, "Could not rename the artifact"); await window.alertModal(msg); return; }
      page.dataset.pubTitle = title;
      const heading = document.querySelector(".detail-hero h1");
      if (heading) heading.textContent = title;
      const stickyTitle = document.querySelector(".pd-stickybar__title");
      if (stickyTitle) stickyTitle.textContent = title;
      const suffix = document.title.indexOf(" \u2014 Artifacts \u2014 ");
      if (suffix !== -1) document.title = title + document.title.slice(suffix);
      toast("success", "Renamed");
    });

    const tagsList = $("pd-tags-list");
    const tagsInput = $("pd-tags-input");
    if (tagsList && tagsInput) {
      const tagsErr = $("pd-tags-err");
      const tagsLive = $("pd-tags-live");
      const tagsOptions = $("pd-tags-options");
      let knownTags = [];
      function announce(text) { if (tagsLive) tagsLive.textContent = text; }
      function refreshTagOptions() {
        if (!tagsOptions) return;
        const on = currentTags();
        tagsOptions.replaceChildren();
        knownTags.forEach(function (tag) {
          if (on.indexOf(tag) !== -1) return;
          const opt = document.createElement("option");
          opt.value = tag;
          tagsOptions.appendChild(opt);
        });
      }
      const MAX_TAG = 40;
      function normalizeTag(value) { return value.replace(/\s+/g, " ").trim().toLowerCase(); }
      function validTag(tag) { const n = Array.from(tag).length; return n > 0 && n <= MAX_TAG && !/\p{Cc}/u.test(tag); }
      function tagHref(tag) { return "/artifacts?tags=" + encodeURIComponent(tag.replace(/\\/g, "\\\\").replace(/,/g, "\\,")); }
      function currentTags() {
        return Array.prototype.map.call(tagsList.querySelectorAll("[data-tag]"), function (li) { return li.dataset.tag; });
      }
      function renderTags(tags) {
        tagsList.replaceChildren();
        tags.forEach(function (tag) {
          const li = document.createElement("li");
          li.className = "pd-tags__item";
          li.dataset.tag = tag;
          const chip = document.createElement("a");
          chip.className = "pill";
          chip.href = tagHref(tag);
          chip.textContent = tag;
          const remove = document.createElement("button");
          remove.type = "button";
          remove.className = "pd-tags__remove";
          remove.setAttribute("data-pd-tag-remove", "");
          remove.setAttribute("aria-label", "Remove tag " + tag);
          remove.textContent = "\u00d7";
          li.appendChild(chip);
          li.appendChild(remove);
          tagsList.appendChild(li);
        });
        sectionStatus("pd-tags", tags.length + (tags.length === 1 ? " tag" : " tags"));
        refreshTagOptions();
      }
      let tagQueue = Promise.resolve();
      function changeTags(change) {
        const run = tagQueue.then(async function () {
          clearErr(tagsErr);
          const res = await putJSON(base + "/tags", change);
          if (!res.ok) { showErr(tagsErr, await errorMessage(res, "Could not save your tags")); return false; }
          const body = await res.json();
          renderTags(body.tags || []);
          return true;
        });
        tagQueue = run.catch(function () { return false; });
        return run;
      }
      fetch("/api/artifacts/tags", { credentials: "same-origin" })
        .then(function (res) { return res.ok ? res.json() : { data: [] }; })
        .then(function (body) {
          knownTags = (body.data || []).map(function (t) { return t.tag; });
          refreshTagOptions();
        })
        .catch(function () {});
      if (window.location.hash === "#pd-tags") window.setTimeout(function () { tagsInput.focus({ preventScroll: true }); }, 350);
      window.addEventListener("hashchange", function () {
        if (window.location.hash === "#pd-tags") window.setTimeout(function () { tagsInput.focus({ preventScroll: true }); }, 350);
      });
      tagsInput.addEventListener("keydown", async function (e) {
        if (e.key !== "Enter") return;
        e.preventDefault();
        const tag = normalizeTag(tagsInput.value);
        if (!tag) return;
        if (!validTag(tag)) { showErr(tagsErr, "A tag is 1 to " + MAX_TAG + " characters."); return; }
        if (currentTags().indexOf(tag) !== -1) { tagsInput.value = ""; clearErr(tagsErr); return; }
        if (await changeTags({ add: [tag] })) { tagsInput.value = ""; announce("Added tag " + tag); }
      });
      tagsList.addEventListener("click", function (e) {
        const btn = e.target.closest("[data-pd-tag-remove]");
        if (!btn) return;
        const removed = btn.closest("[data-tag]").dataset.tag;
        changeTags({ remove: [removed] }).then(function (ok) {
          if (ok) announce("Removed tag " + removed);
          tagsInput.focus();
        });
      });
    }

    // Rotate link.
    const rotateBtn = $("pd-rotate-link");
    if (rotateBtn) rotateBtn.addEventListener("click", function () {
      withConfirmedAction(
        { title: "Rotate the link?", message: "The old link stops working immediately — anyone who needs the new one has to be told.", confirmText: "Rotate", successMsg: "Link rotated" },
        function () { return postJSON(base + "/rotate-link", {}); }
      );
    });

    // Password.
    const setPwBtn = $("pd-set-password");
    if (setPwBtn) setPwBtn.addEventListener("click", async function () {
      const pw = await window.promptModal({ title: "Set a password", message: "Readers must enter this to open the link.", inputType: "password", confirmText: "Save" });
      if (pw === null || pw === "") return;
      const res = await putJSON(base + "/password", { password: pw });
      if (!res.ok) { const msg = await errorMessage(res, "Could not set the password"); await window.alertModal(msg); return; }
      toast("success", "Password set");
      await reload();
    });
    const clearPwBtn = $("pd-clear-password");
    if (clearPwBtn) clearPwBtn.addEventListener("click", function () {
      withConfirmedAction(
        { title: "Clear the password?", message: "The link becomes readable without one.", confirmText: "Clear password", successMsg: "Password cleared" },
        function () { return del(base + "/password"); }
      );
    });

    // Lifecycle — Draft / Final only, plus the status bar's expiry (spec
    // §2): "Valid until", settable only on a final artifact, so the date
    // input tracks the status select live rather than only after a save +
    // reload.
    const statusSelect = $("pd-status");
    const expiresInput = $("pd-expires");
    // The date as rendered: a timed expiry only round-trips when it is not
    // re-sent, so the save below sends `expires_at` only when this changed.
    const expiresInitial = expiresInput ? expiresInput.value : "";
    if (statusSelect && expiresInput) {
      statusSelect.addEventListener("change", function () {
        expiresInput.disabled = statusSelect.value !== "final";
      });
    }
    // The agent field shows the agent's slug while the row stores its id, so
    // it is sent only when edited — same reasoning as the date above.
    const remindAgentInput = $("pd-remind-agent");
    const remindAgentInitial = remindAgentInput ? remindAgentInput.value.trim() : "";
    const saveSettingsBtn = $("pd-save-settings");
    onSave(saveSettingsBtn, async function () {
      setBusy(saveSettingsBtn, true, "Saving…");
      try {
        const status = $("pd-status").value;
        const body = { status: status };
        if (expiresInput && status === "final" && expiresInput.value !== expiresInitial) {
          // An emptied date field is an explicit clear; an untouched one is
          // left out so a timed expiry is not rewritten to a day boundary.
          // Reopening to draft needs nothing here — the server clears
          // expires_at itself.
          body.expires_at = expiresInput.value || null;
        }
        // Expiry-reminder settings (migration 0168, spec §1 Settings): an
        // empty day-count field is an explicit "use the instance default"
        // (null), never omitted — same convention as expires_at above. The
        // field is server-disabled while enforced, so it is left out of the
        // body then rather than sent and refused.
        const remindDaysInput = $("pd-remind-days");
        if (remindDaysInput && !remindDaysInput.disabled) {
          const raw = remindDaysInput.value.trim();
          if (raw === "") {
            body.expiry_reminder_days = null;
          } else if (!/^\d+$/.test(raw) || Number(raw) > 365) {
            // A whole number 0-365, or blank for the instance default —
            // reject anything else (e.g. "1.5") here rather than truncating
            // it with parseInt, which would silently save the wrong value.
            await window.alertModal("Remind before expiry (days) must be a whole number between 0 and 365.");
            return;
          } else {
            body.expiry_reminder_days = Number(raw);
          }
        }
        const remindEditorsBox = $("pd-remind-editors");
        if (remindEditorsBox) body.expiry_remind_editors = remindEditorsBox.checked;
        if (remindAgentInput) {
          const raw = remindAgentInput.value.trim();
          if (raw !== remindAgentInitial) body.expiry_reminder_agent_id = raw === "" ? null : raw;
        }
        const res = await patchJSON(base, body);
        if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not save the status")); return; }
        toast("success", "Status saved");
        await reload();
      } finally {
        setBusy(saveSettingsBtn, false, "Save");
      }
    });
    // An in-page link to #lifecycle (the expiry-reminder review link a
    // reminder email/webhook/agent-digest sends, spec §1 Scheduling) opens
    // the Lifecycle panel (js/detail_sections.js `openHashTarget`, which
    // runs before this script since it loads first) and focuses the date
    // field — the link itself changes nothing.
    if (expiresInput && window.location.hash === "#lifecycle") {
      expiresInput.focus();
    }

    // For readers — what a reader sees on the document itself: presentation
    // mode, the document menu, and which of the menu's shortcuts show. Same
    // PATCH endpoint as Lifecycle, its own Save (fix round: moved out of
    // Lifecycle and People & access, 2026-09-26; Menu shortcuts fieldset
    // added 2026-09-28).
    const menuItemsFieldset = $("pd-menu-items");
    const readerMenuBox = $("pd-reader-menu");
    // The master checkbox toggles the fieldset's own `disabled` rather than
    // each checkbox's: the browser cascades that to every control inside it
    // and remembers each one's checked state on its own, so re-enabling
    // never needs JS to restore anything.
    if (readerMenuBox && menuItemsFieldset) {
      readerMenuBox.addEventListener("change", function () {
        menuItemsFieldset.disabled = !readerMenuBox.checked;
      });
    }
    const showAllBtn = $("pd-menu-items-show-all");
    if (showAllBtn && menuItemsFieldset) {
      // Client-side only — nothing is saved until the Save click below.
      showAllBtn.addEventListener("click", function () {
        menuItemsFieldset.querySelectorAll("[data-menu-item]").forEach(function (box) { box.checked = true; });
      });
    }
    const saveReadersBtn = $("pd-save-readers");
    onSave(saveReadersBtn, async function () {
      setBusy(saveReadersBtn, true, "Saving…");
      try {
        const body = {};
        const presentationSelect = $("pd-presentation");
        if (presentationSelect) body.presentation = presentationSelect.value;
        if (readerMenuBox) body.reader_menu = readerMenuBox.checked;
        // The deny-list (`reader_menu_hidden`): every declared shortcut
        // whose checkbox is unchecked, in the fieldset's own (canonical)
        // order — always sent alongside `reader_menu` so unchecking a
        // shortcut without touching the master still saves.
        if (menuItemsFieldset) {
          body.reader_menu_hidden = Array.from(menuItemsFieldset.querySelectorAll("[data-menu-item]"))
            .filter(function (box) { return !box.checked; })
            .map(function (box) { return box.getAttribute("data-menu-item"); });
        }
        const res = await patchJSON(base, body);
        if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not save")); return; }
        toast("success", "Saved");
        await reload();
      } finally {
        setBusy(saveReadersBtn, false, "Save");
      }
    });

    // Ask Agnes (spec §5.2) — the opt-in and the pinned agent, saved through
    // the same PATCH, each ONLY when it changed: re-sending another editor's
    // pin would be refused (403 chat_agent_not_owned), and the block is
    // rendered only while the instance switch is on, so nothing here runs
    // on a dark instance.
    const saveChatBtn = $("pd-save-chat");
    const chatEnabledBox = $("pd-chat-enabled");
    const chatAgentSelect = $("pd-chat-agent");
    const chatEnabledInitial = chatEnabledBox ? chatEnabledBox.checked : false;
    const chatAgentInitial = chatAgentSelect ? chatAgentSelect.value : "";
    // Suggested questions (issue #2983): one per line in the textarea; blank
    // lines are dropped, the server trims, dedupes and bounds the rest. Sent
    // only when the list changed (an empty list clears it).
    const chatQuestionsBox = $("pd-chat-questions");
    const readChatQuestions = () => (chatQuestionsBox ? chatQuestionsBox.value : "")
      .split(/\r?\n/).map((q) => q.trim()).filter(Boolean);
    const chatQuestionsInitial = readChatQuestions().join("\n");
    onSave(saveChatBtn, async function () {
      setBusy(saveChatBtn, true, "Saving…");
      try {
        const body = {};
        if (chatEnabledBox && chatEnabledBox.checked !== chatEnabledInitial) body.chat_enabled = chatEnabledBox.checked;
        if (chatAgentSelect && chatAgentSelect.value !== chatAgentInitial) {
          // "" is the None option: an explicit null clears the pin.
          body.chat_agent_id = chatAgentSelect.value === "" ? null : chatAgentSelect.value;
        }
        if (chatQuestionsBox) {
          const questions = readChatQuestions();
          if (questions.join("\n") !== chatQuestionsInitial) body.chat_suggested_questions = questions;
        }
        if (Object.keys(body).length === 0) { toast("success", "Nothing to save"); return; }
        const res = await patchJSON(base, body);
        if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not save")); return; }
        toast("success", "Saved");
        await reload();
      } finally {
        setBusy(saveChatBtn, false, "Save");
      }
    });

    // "Coming soon: add a Final artifact to the Library" — a teaser with no
    // backend. Its link opens "Report a problem" with a prefilled title when
    // that dialog exists on this instance; otherwise the link stays hidden.
    const teaserLink = $("pd-library-teaser-link");
    if (teaserLink && window.AgnesIssueReport && typeof window.AgnesIssueReport.open === "function") {
      teaserLink.hidden = false;
      teaserLink.addEventListener("click", function (e) {
        e.preventDefault();
        const title = document.getElementById("issue-title");
        const body = document.getElementById("issue-body");
        if (title && !title.value) title.value = "Artifacts: adding a Final artifact to the Library";
        if (body && !body.value) body.value = "What I would need to add a Final artifact to the Library as company knowledge: ";
        window.AgnesIssueReport.open();
      });
    }

    // People & access (PO, 2026-09-23) — groups + roles, who can open the
    // link and the two comment toggles, saved with one button through the
    // EXISTING APIs, each only when its part changed:
    //   rules  → PATCH /api/artifacts/{id} (comments_open, comments_visible)
    //   groups → PUT /api/sharing/artifact/{id} (group_ids + levels)
    //   link   → PATCH instance_audience, then PUT …/visibility when it moves
    //            between public and signed-in
    // The server validates all of it; this only explains a refusal in plain
    // words. Every node is built with createElement/textContent — group
    // names are other people's text.
    (function accessPanel() {
      const panel = $("pd-access-panel");
      if (!panel) return;
      const editGroups = panel.dataset.editGroups === "true";
      const tbody = $("pd-access-tbody");
      const emptyRow = $("pd-access-empty");
      const addInput = $("pd-access-add-input");
      const addBtn = $("pd-access-add");
      const options = $("pd-access-add-options");
      const commentsOpenBox = $("pd-access-comments-open");
      const commentsVisibleBox = $("pd-access-comments-visible");
      const formResponsesBox = $("pd-access-form-responses");
      const saveBtn = $("pd-access-save");
      const errEl = $("pd-access-err");
      const dirtyEl = $("pd-access-dirty");
      // People with access (Task 8) — a direct, per-person grant, owner-only
      // like the group controls. `pd-people-list`/`pd-people-add-input` are
      // absent from the DOM for anyone who is not `editGroups`.
      const peopleTbody = $("pd-people-list");
      const peopleEmptyRow = $("pd-people-empty");
      const peopleAddInput = $("pd-people-add-input");
      const peopleAddBtn = $("pd-people-add");
      const peopleOptions = $("pd-people-add-options");
      const peopleErrEl = $("pd-people-err");
      const pwBlock = $("pd-access-password");
      const pwOnBox = $("pd-access-password-on");
      const pwField = $("pd-access-password-field");
      const pwInput = $("pd-access-password-input");
      const initial = {
        reach: panel.dataset.reach,
        passwordOn: pwOnBox ? pwOnBox.checked : null,
        commentsOpen: commentsOpenBox ? commentsOpenBox.checked : null,
        commentsVisible: commentsVisibleBox ? commentsVisibleBox.checked : null,
        formResponses: formResponsesBox ? formResponsesBox.checked : null,
      };
      const LEVELS = ["read", "contribute", "manage"];
      // The same words the server-rendered rows use (artifact_detail.html
      // `_role`), so a group added in this session is not called differently.
      const LEVEL_LABELS = { read: "Reader", contribute: "Commenter", manage: "Editor" };
      let groupsDirty = false;
      let targets = [];
      // Foreign groups (outside the caller's own) the owner removed in this
      // session — sent as `remove_group_ids`, since an omitted foreign group
      // is preserved server-side.
      const removedForeign = new Set();
      let peopleDirty = false;
      let peopleResults = [];  // last `/api/artifacts/people` response

      // The header's Share and the card's "Change sharing" jump here; land
      // on the group picker so the next keystroke searches.
      function focusAccessPicker() {
        if (!addInput) return;
        window.setTimeout(function () { addInput.focus({ preventScroll: true }); }, 350);
      }
      document.querySelectorAll("[data-access-jump]").forEach(function (link) {
        link.addEventListener("click", focusAccessPicker);
      });
      if (window.location.hash === "#pd-access") focusAccessPicker();
      window.addEventListener("hashchange", function () {
        if (window.location.hash === "#pd-access") focusAccessPicker();
      });

      function markDirty() { if (dirtyEl) dirtyEl.hidden = false; }
      function groupRows() { return Array.prototype.slice.call(tbody.querySelectorAll("tr[data-access-group]")); }
      function presentIds() { return new Set(groupRows().map(function (tr) { return tr.dataset.accessGroup; })); }
      function syncEmpty() { if (emptyRow) emptyRow.hidden = groupRows().length > 0; }

      function onGroupsChanged() { groupsDirty = true; markDirty(); syncEmpty(); refreshOptions(); }
      function wireRow(tr) {
        const sel = tr.querySelector("[data-access-level]");
        if (sel) sel.addEventListener("change", onGroupsChanged);
        const rm = tr.querySelector("[data-access-remove]");
        if (rm) rm.addEventListener("click", function () {
          if (tr.dataset.accessLocked === "true") removedForeign.add(tr.dataset.accessGroup);
          tr.remove();
          onGroupsChanged();
        });
      }
      groupRows().forEach(wireRow);

      function refreshOptions() {
        if (!options) return;
        const present = presentIds();
        options.replaceChildren();
        targets.forEach(function (t) {
          if (t.is_everyone || present.has(t.id)) return;
          const opt = document.createElement("option");
          opt.value = t.name;
          options.appendChild(opt);
        });
      }

      // A group the caller cannot share into (an admin or a previous owner
      // shared it): its role is fixed — only an admin can change it — but
      // the owner may always remove it (PR #2969 decision 2), so its Remove
      // button stays live and the save sends `remove_group_ids`. The router
      // computes this server-side (`g.foreign`, templated as `data-foreign`
      // on the row) so it is known the moment the row exists — locking used
      // to wait on the `/api/sharing/groups` fetch, and a Remove click that
      // landed before that fetch resolved (or after it failed) silently
      // treated a foreign row as an ordinary one and dropped the removal.
      function lockForeignRows() {
        groupRows().forEach(function (tr) {
          if (tr.dataset.foreign !== "true") return;
          tr.dataset.accessLocked = "true";
          tr.querySelectorAll("select").forEach(function (c) { c.disabled = true; });
          tr.cells[0].appendChild(el("span", "pd-access__locked",
            "Shared by an admin or a previous owner — you can remove it; only an admin can change its role."));
        });
      }
      lockForeignRows();

      if (editGroups) {
        // Only feeds the "add a group" picker now — foreign rows are
        // already locked from server-rendered `data-foreign`, above.
        fetch("/api/sharing/groups", { credentials: "same-origin" })
          .then(function (r) { return r.ok ? r.json() : []; })
          .then(function (list) {
            targets = Array.isArray(list) ? list : [];
            refreshOptions();
          })
          .catch(function () { /* the picker stays empty; saving still works */ });
      }

      function findTarget(query) {
        const q = query.trim().toLowerCase();
        if (!q) return null;
        const present = presentIds();
        const open = targets.filter(function (t) { return !t.is_everyone && !present.has(t.id); });
        const exact = open.filter(function (t) { return String(t.name).toLowerCase() === q; });
        if (exact.length) return exact[0];
        const partial = open.filter(function (t) { return String(t.name).toLowerCase().indexOf(q) !== -1; });
        return partial.length === 1 ? partial[0] : null;
      }

      function newRow(target) {
        const tr = document.createElement("tr");
        tr.className = "is-new";
        tr.dataset.accessGroup = target.id;
        tr.dataset.accessName = target.name;
        const name = cell(String(target.name));
        name.appendChild(el("span", "pd-sub", "added — not saved yet, click Save access"));
        tr.appendChild(name);
        tr.appendChild(cell("—", "num pd-access__members"));
        const wrap = el("span", "fbar-select");
        const sel = document.createElement("select");
        sel.setAttribute("data-access-level", "");
        sel.setAttribute("aria-label", "Role for " + target.name);
        LEVELS.forEach(function (lv) {
          const opt = document.createElement("option");
          opt.value = lv;
          opt.textContent = LEVEL_LABELS[lv];
          sel.appendChild(opt);
        });
        wrap.appendChild(sel);
        tr.appendChild(cell(wrap));
        const rm = el("button", "btn btn-secondary btn-sm", "Remove");
        rm.type = "button";
        rm.setAttribute("data-access-remove", "");
        rm.setAttribute("aria-label", "Remove " + target.name);
        tr.appendChild(cell(rm, "pd-actions-cell"));
        return tr;
      }

      function addGroup() {
        if (!addInput) return;
        const typed = addInput.value.trim();
        if (!typed) { addInput.focus(); return; }
        const target = findTarget(typed);
        if (!target) {
          showErr(errEl, "No group you can share with matches “" + typed + "”. Pick one from the list.");
          return;
        }
        clearErr(errEl);
        const tr = newRow(target);
        tbody.insertBefore(tr, emptyRow);
        wireRow(tr);
        addInput.value = "";
        onGroupsChanged();
      }
      if (addBtn) addBtn.addEventListener("click", addGroup);
      if (addInput) addInput.addEventListener("keydown", function (e) {
        if (e.key === "Enter") { e.preventDefault(); addGroup(); }
      });

      panel.querySelectorAll('input[name="pd-access-reach"]').forEach(function (radio) {
        radio.addEventListener("change", function () {
          panel.querySelectorAll("[data-reach-card]").forEach(function (card) {
            card.classList.toggle("is-selected", card.dataset.reachCard === radio.value);
          });
          if (pwBlock) pwBlock.hidden = radio.value !== "public";
          markDirty();
        });
      });
      if (pwOnBox) pwOnBox.addEventListener("change", function () {
        if (pwField) pwField.hidden = !pwOnBox.checked;
        if (pwOnBox.checked && pwInput) pwInput.focus();
        markDirty();
      });
      if (pwInput) pwInput.addEventListener("input", markDirty);
      [commentsOpenBox, commentsVisibleBox, formResponsesBox].forEach(function (box) { if (box) box.addEventListener("change", markDirty); });

      // The refusal a reader of this page can act on, in words — the codes
      // the sharing/settings APIs answer with (`audience_exceeded` is a 409
      // from the audience rule, `group_not_shareable` a 403 from sharing).
      async function refusal(res, fallback) {
        let body = null;
        try { body = await res.json(); } catch (_) { /* empty body */ }
        const detail = body && body.detail;
        const code = typeof detail === "string" ? detail : (detail && detail.error) || "";
        if (code === "audience_exceeded") {
          // The server names who is not covered and the three ways out
          // (`hint`, PR #2969 decision 1) — shown as it is, not a generic
          // "Request failed".
          const d = detail && typeof detail === "object" ? detail : {};
          const lead = d.message ? d.message.charAt(0).toUpperCase() + d.message.slice(1) + "." : "";
          if (d.hint) return (lead ? lead + " " : "") + d.hint;
          const who = [];
          (Array.isArray(d.uncovered_groups) ? d.uncovered_groups : []).forEach(function (g) { if (g && g.name) who.push(g.name); });
          (Array.isArray(d.uncovered_people) ? d.uncovered_people : []).forEach(function (p) { if (p) who.push(p.name || p.user_id); });
          return (lead ? lead + " " : "") + "The technical account that fetches this artifact's live data may not serve "
            + (who.length ? who.join(", ") : "everyone it reaches") + ". Remove those grants, ask an admin to widen "
            + "that account's artifact audience, or switch live data to per-reader (viewer) mode.";
        }
        if (code === "group_not_shareable") {
          return "You can only share with groups you belong to. Remove that group, or ask an admin to share it.";
        }
        if (code === "unknown_user") {
          const email = detail && typeof detail === "object" ? detail.email : "";
          return "No Agnes account for " + (email || "that address") + ".";
        }
        if (detail && typeof detail === "object" && detail.message) {
          return detail.message + (detail.hint ? " (" + detail.hint + ")" : "");
        }
        return fallback + " (HTTP " + res.status + ")";
      }

      function sharePayload() {
        const ids = [];
        const levels = {};
        groupRows().forEach(function (tr) {
          if (tr.dataset.accessLocked === "true") return;  // preserved server-side
          const id = tr.dataset.accessGroup;
          ids.push(id);
          const sel = tr.querySelector("[data-access-level]");
          if (sel && sel.value !== "read") levels[id] = sel.value;
        });
        const payload = { group_ids: ids, levels: levels };
        if (removedForeign.size) payload.remove_group_ids = Array.from(removedForeign);
        return payload;
      }

      // -- people (Task 8: direct, per-person grants) --------------------
      function peopleRows() {
        return peopleTbody ? Array.prototype.slice.call(peopleTbody.querySelectorAll("tr[data-people-user]")) : [];
      }
      function syncPeopleEmpty() { if (peopleEmptyRow) peopleEmptyRow.hidden = peopleRows().length > 0; }
      function onPeopleChanged() { peopleDirty = true; markDirty(); syncPeopleEmpty(); refreshPeopleOptions(); }
      function wirePersonRow(tr) {
        const sel = tr.querySelector("[data-people-level]");
        if (sel) sel.addEventListener("change", onPeopleChanged);
        const rm = tr.querySelector("[data-people-remove]");
        if (rm) rm.addEventListener("click", function () { tr.remove(); onPeopleChanged(); });
      }
      // Server-rendered rows carry the name/email as `data-*` (escaped
      // server-side); hydrate them with `textContent` here, same rule as
      // every other author string on this page.
      peopleRows().forEach(function (tr) {
        const nameTd = tr.querySelector(".pd-people-name");
        if (nameTd) {
          const name = nameTd.dataset.name || "";
          const email = nameTd.dataset.email || "";
          nameTd.textContent = "";
          nameTd.appendChild(document.createTextNode(name));
          if (email && email !== name) nameTd.appendChild(el("span", "pd-sub", email));
        }
        wirePersonRow(tr);
      });

      function personLabel(p) { return p.name ? p.name + " <" + p.email + ">" : p.email; }
      function presentPeople() {
        return new Set(peopleRows().map(function (tr) { return tr.dataset.peopleUser; }));
      }
      function listedEmail(query) {
        const q = query.trim().toLowerCase();
        const match = peopleRows().map(function (tr) { return tr.dataset.peopleEmail || ""; }).filter(function (email) {
          const e = email.toLowerCase();
          return e && (q === e || q.endsWith("<" + e + ">"));
        });
        return match.length ? match[0] : null;
      }

      function refreshPeopleOptions() {
        if (!peopleOptions) return;
        peopleOptions.replaceChildren();
        const present = presentPeople();
        peopleResults.forEach(function (p) {
          if (present.has(p.user_id)) return;
          const opt = document.createElement("option");
          opt.value = personLabel(p);
          peopleOptions.appendChild(opt);
        });
      }

      let peopleDebounce = null;
      // Clearing the debounce timer only stops a query that has not left
      // yet — an already in-flight fetch for an earlier keystroke can still
      // resolve after a later one, and out of order, so every response is
      // tagged with the query it answers and dropped unless that query is
      // still the input's current value.
      if (peopleAddInput) peopleAddInput.addEventListener("input", function () {
        const q = peopleAddInput.value.trim();
        if (peopleDebounce) window.clearTimeout(peopleDebounce);
        if (q.length < 2) { peopleResults = []; refreshPeopleOptions(); clearErr(peopleErrEl); return; }
        if (findPerson(q)) { clearErr(peopleErrEl); return; }
        peopleDebounce = window.setTimeout(function () {
          fetch("/api/artifacts/people?q=" + encodeURIComponent(q) + "&limit=10", { credentials: "same-origin" })
            .then(function (r) {
              if (peopleAddInput.value.trim() !== q) return null;  // superseded by a later query
              if (r.status === 429) {
                showErr(peopleErrEl, "Too many searches, try again in a minute.");
                return [];
              }
              return r.ok ? r.json() : { data: [] };
            })
            .then(function (body) {
              if (body === null || peopleAddInput.value.trim() !== q) return;  // superseded meanwhile
              const list = body && Array.isArray(body.data) ? body.data : [];
              peopleResults = list;
              refreshPeopleOptions();
            })
            .catch(function () { /* the picker stays empty; typing again retries */ });
        }, 250);
      });

      function findPerson(query) {
        const q = query.trim();
        if (!q) return null;
        const present = presentPeople();
        const open = peopleResults.filter(function (p) { return !present.has(p.user_id); });
        const exact = open.filter(function (p) { return personLabel(p) === q || p.email.toLowerCase() === q.toLowerCase(); });
        return exact.length ? exact[0] : null;
      }

      function newPersonRow(target) {
        const tr = document.createElement("tr");
        tr.className = "is-new";
        tr.dataset.peopleUser = target.user_id;
        tr.dataset.peopleEmail = target.email;
        const name = cell(String(target.name || target.email), "pd-people-name");
        if (target.name) name.appendChild(el("span", "pd-sub", target.email + " — added, not saved yet, click Save access"));
        else name.appendChild(el("span", "pd-sub", "added — not saved yet, click Save access"));
        tr.appendChild(name);
        const wrap = el("span", "fbar-select");
        const sel = document.createElement("select");
        sel.setAttribute("data-people-level", "");
        sel.setAttribute("aria-label", "Role for " + (target.name || target.email));
        LEVELS.forEach(function (lv) {
          const opt = document.createElement("option");
          opt.value = lv;
          opt.textContent = LEVEL_LABELS[lv];
          sel.appendChild(opt);
        });
        wrap.appendChild(sel);
        tr.appendChild(cell(wrap));
        const rm = el("button", "btn btn-secondary btn-sm", "Remove");
        rm.type = "button";
        rm.setAttribute("data-people-remove", "");
        rm.setAttribute("aria-label", "Remove " + (target.name || target.email));
        tr.appendChild(cell(rm, "pd-actions-cell"));
        return tr;
      }

      function addPerson() {
        if (!peopleAddInput) return;
        const typed = peopleAddInput.value.trim();
        if (!typed) { peopleAddInput.focus(); return; }
        const target = findPerson(typed);
        const listed = target ? null : listedEmail(typed);
        if (listed) {
          showErr(peopleErrEl, listed + " already has access to this artifact.");
          return;
        }
        if (!target) {
          showErr(peopleErrEl, "No person matches “" + typed + "”. Type at least 2 characters and pick one from the list.");
          return;
        }
        clearErr(peopleErrEl);
        const tr = newPersonRow(target);
        peopleTbody.insertBefore(tr, peopleEmptyRow);
        wirePersonRow(tr);
        peopleAddInput.value = "";
        onPeopleChanged();
      }
      if (peopleAddBtn) peopleAddBtn.addEventListener("click", addPerson);
      if (peopleAddInput) peopleAddInput.addEventListener("keydown", function (e) {
        if (e.key === "Enter") { e.preventDefault(); addPerson(); }
      });

      function peoplePayload() {
        const users = [];
        peopleRows().forEach(function (tr) {
          const sel = tr.querySelector("[data-people-level]");
          users.push({ email: tr.dataset.peopleEmail, level: sel ? sel.value : "read" });
        });
        return { users: users };
      }

      function currentReach() {
        const checked = panel.querySelector('input[name="pd-access-reach"]:checked');
        return checked ? checked.value : initial.reach;
      }

      onSave(saveBtn, async function () {
        clearErr(errEl);
        const saved = [];
        const reach = currentReach();
        const pwPublic = pwOnBox && reach === "public";
        const pwOn = pwOnBox ? pwOnBox.checked : false;
        const pwNew = pwInput ? pwInput.value : "";
        if (pwPublic && pwOn && (pwNew ? !pwNew.trim() : !initial.passwordOn)) {
          showErr(errEl, "Enter a password, or untick Require a password.");
          if (pwInput) pwInput.focus();
          return;
        }
        function fail(what, msg) {
          showErr(errEl, "Could not save " + what + ": " + msg
            + (saved.length ? " Already saved: " + saved.join(", ") + "." : ""));
        }
        setBusy(saveBtn, true, "Saving…");
        const locked = Array.prototype.filter.call(
          panel.querySelectorAll("input, select, button"),
          function (el) { return el !== saveBtn && !el.disabled; }
        );
        locked.forEach(function (el) { el.disabled = true; });
        try {
          const rules = {};
          if (commentsOpenBox && commentsOpenBox.checked !== initial.commentsOpen) rules.comments_open = commentsOpenBox.checked;
          if (commentsVisibleBox && commentsVisibleBox.checked !== initial.commentsVisible) rules.comments_visible = commentsVisibleBox.checked;
          if (formResponsesBox && formResponsesBox.checked !== initial.formResponses) rules.form_responses = formResponsesBox.checked;
          if (Object.keys(rules).length) {
            const res = await patchJSON(base, rules);
            if (!res.ok) { fail("the comment settings", await refusal(res, "Request failed")); return; }
            saved.push("the comment settings");
            if ("comments_open" in rules) initial.commentsOpen = rules.comments_open;
            if ("comments_visible" in rules) initial.commentsVisible = rules.comments_visible;
            if ("form_responses" in rules) initial.formResponses = rules.form_responses;
          }
          if (editGroups && (groupsDirty || peopleDirty)) {
            // One PUT carrying only the sides that actually changed, so the
            // API writes groups and people in a single transaction — a
            // failed request never leaves one side saved and the other not.
            const payload = {};
            if (groupsDirty) Object.assign(payload, sharePayload());
            if (peopleDirty) Object.assign(payload, peoplePayload());
            const res = await putJSON("/api/sharing/artifact/" + encodeURIComponent(pubId), payload);
            if (!res.ok) {
              const what = groupsDirty && peopleDirty ? "the groups and people" : groupsDirty ? "the groups" : "the people";
              fail(what, await refusal(res, "Request failed"));
              return;
            }
            saved.push(groupsDirty && peopleDirty ? "the groups and people" : groupsDirty ? "the groups" : "the people");
            groupsDirty = false;
            peopleDirty = false;
          }
          let pwToSet = pwPublic && pwOn && pwNew ? pwNew : null;
          if (editGroups && reach !== initial.reach) {
            if (reach !== "public") {
              const aud = await patchJSON(base, { instance_audience: reach === "everyone" ? "everyone" : "shared" });
              if (!aud.ok) { fail("who can open the link", await refusal(aud, "Request failed")); return; }
            }
            if (reach === "public" || initial.reach === "public") {
              const visBody = { visibility: reach === "public" ? "public" : "instance" };
              if (pwToSet !== null) visBody.password = pwToSet;
              const vis = await putJSON(base + "/visibility", visBody);
              if (!vis.ok) { fail(pwToSet !== null ? "the link and its password" : "who can open the link", await refusal(vis, "Request failed")); return; }
              if (pwToSet !== null) {
                pwToSet = null;
                pwInput.value = "";
                initial.passwordOn = true;
                saved.push("the password");
              }
            }
            initial.reach = reach;
            saved.push("the link");
          }
          if (pwToSet !== null) {
            const pw = await putJSON(base + "/password", { password: pwToSet });
            if (!pw.ok) { fail("the password", await refusal(pw, "Request failed")); return; }
            pwInput.value = "";
            initial.passwordOn = true;
            saved.push("the password");
          } else if (pwOnBox && !pwOn && initial.passwordOn) {
            const pw = await del(base + "/password");
            if (!pw.ok) { fail("the password", await refusal(pw, "Request failed")); return; }
            initial.passwordOn = false;
            saved.push("the password");
          }
          toast("success", saved.length ? "Access saved" : "Nothing to save");
          if (saved.length) await reload();
        } catch (e) {
          fail("access", e && e.message ? e.message : String(e));
        } finally {
          locked.forEach(function (el) { el.disabled = false; });
          setBusy(saveBtn, false, "Save access");
        }
      });
    })();

    // Summary (wave 3) — the head version's summary + keywords, edited in
    // place for a manager or the version's author. Keywords go up as a list;
    // the server trims, lower-cases and de-duplicates them.
    const summaryEditBtn = $("pd-summary-edit");
    const summaryForm = $("pd-summary-form");
    if (summaryEditBtn && summaryForm) {
      const summaryEmptyGen = $("pd-summary-generate-empty");
      summaryEditBtn.addEventListener("click", function () {
        summaryForm.hidden = false;
        summaryEditBtn.hidden = true;
        if (summaryEmptyGen) summaryEmptyGen.hidden = true;
        $("pd-summary-input").focus();
      });
      $("pd-summary-cancel").addEventListener("click", function () {
        summaryForm.hidden = true;
        summaryEditBtn.hidden = false;
        if (summaryEmptyGen) summaryEmptyGen.hidden = false;
      });
      // "Generate with AI": the server returns a suggestion WITHOUT saving
      // it; it fills the fields and the person reviews, edits and saves. The
      // token goes back with the save — unchanged text is stored as the
      // model's (`summary_source='llm'`), edited text as the author's.
      let suggestionToken = null;
      async function generateSummary(btn) {
        summaryForm.hidden = false;
        summaryEditBtn.hidden = true;
        if (summaryEmptyGen) summaryEmptyGen.hidden = true;
        const genBtn = $("pd-summary-generate");
        setBusy(genBtn, true, "Generating…");
        try {
          const res = await postJSON(
            base + "/versions/" + encodeURIComponent(summaryEditBtn.dataset.version) + "/summary/suggest", {}
          );
          if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not generate a summary")); return; }
          const s = await res.json();
          $("pd-summary-input").value = s.summary || "";
          $("pd-keywords-input").value = (s.keywords || []).join(", ");
          suggestionToken = s.suggestion_token || null;
          toast("success", "Suggestion ready — review it, then save");
          $("pd-summary-input").focus();
        } finally {
          setBusy(genBtn, false, "Generate with AI");
        }
      }
      document.querySelectorAll(".pd-summary-generate").forEach(function (btn) {
        btn.addEventListener("click", function () { generateSummary(btn); });
      });
      const saveSummaryBtn = $("pd-summary-save");
      saveSummaryBtn.addEventListener("click", async function () {
        const keywords = $("pd-keywords-input").value.split(",")
          .map(function (k) { return k.trim(); })
          .filter(function (k) { return k; });
        setBusy(saveSummaryBtn, true, "Saving…");
        try {
          const body = { summary: $("pd-summary-input").value.trim() || null, keywords: keywords };
          if (suggestionToken) body.suggestion_token = suggestionToken;
          const res = await patchJSON(
            base + "/versions/" + encodeURIComponent(summaryEditBtn.dataset.version) + "/summary",
            body
          );
          if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not save the summary")); return; }
          toast("success", "Summary saved");
          await reload();
        } finally {
          setBusy(saveSummaryBtn, false, "Save summary");
        }
      });
    }

    // Trash / restore / purge.
    const trashBtn = $("pd-trash");
    if (trashBtn) trashBtn.addEventListener("click", function () {
      withConfirmedAction(
        { title: "Move to trash?", message: "It stops being reachable at its link until restored.", confirmText: "Move to trash", successMsg: "Moved to trash" },
        function () { return del(base); }
      );
    });
    // The header's Restore and its copy in the sticky title bar.
    document.querySelectorAll("[data-pd-restore]").forEach(function (restoreBtn) {
      restoreBtn.addEventListener("click", function () {
        withConfirmedAction(
          { title: "Restore this Artifact?", message: "It becomes reachable at its link again.", confirmText: "Restore", danger: false, successMsg: "Restored" },
          function () { return postJSON(base + "/restore", {}); }
        );
      });
    });
    const purgeBtn = $("pd-purge");
    if (purgeBtn) purgeBtn.addEventListener("click", function () {
      withConfirmedAction(
        { title: "Purge permanently?", message: "Every version, blob and comment is deleted. This cannot be undone.", confirmText: "Purge permanently", successMsg: "Purged" },
        function () { return del(base + "/purge"); }
      );
    });

    // Admin: transfer ownership.
    const transferBtn = $("pd-transfer-owner");
    if (transferBtn) transferBtn.addEventListener("click", async function () {
      const newOwner = $("pd-new-owner").value.trim();
      if (!newOwner) { toast("error", "Enter the new owner's user ID"); return; }
      withConfirmedAction(
        { title: "Transfer ownership?", message: "The new owner gets full control; you keep your current level.", confirmText: "Transfer", successMsg: "Ownership transferred" },
        function () {
          return postJSON("/api/admin/artifacts/" + encodeURIComponent(pubId) + "/transfer-ownership", {
            new_owner_user_id: newOwner,
          });
        }
      );
    });

    // ── Data panel (wave 2, spec §2.1/§6) ─────────────────────────────────
    (function dataPanel() {
      const modeGroup = $("pd-data-mode");
      if (!modeGroup) return; // not a manager, or the artifact is trashed
      const radios = Array.prototype.slice.call(modeGroup.querySelectorAll('input[name="pd-data-mode"]'));
      const identitySel = $("pd-data-identity");
      const identityWrap = $("pd-data-identity-wrap");
      const audienceEl = $("pd-data-identity-audience");
      const readsEl = $("pd-data-identity-reads");
      const cadenceSel = $("pd-data-cadence");
      const remoteCheck = $("pd-data-remote");
      const saveBtn = $("pd-data-save");
      const refreshBtn = $("pd-data-refresh");
      const errEl = $("pd-data-err");
      const summaryEl = $("pd-data-summary");
      const dotEl = $("pd-data-status-dot");
      const tbody = $("pd-data-queries-tbody");
      let reloadReview = null;

      function currentMode() {
        const on = radios.filter(function (r) { return r.checked; })[0];
        return on ? on.value : "none";
      }

      function syncModeCards() {
        const mode = currentMode();
        modeGroup.querySelectorAll("[data-mode-card]").forEach(function (card) {
          card.classList.toggle("is-selected", card.dataset.modeCard === mode);
        });
        if (identityWrap) identityWrap.hidden = mode !== "shared";
      }
      radios.forEach(function (r) { r.addEventListener("change", syncModeCards); });

      const accountLink = $("pd-data-identity-open");
      function showAudience() {
        if (!identitySel || !audienceEl) return;
        const opt = identitySel.options[identitySel.selectedIndex];
        if (accountLink) {
          accountLink.hidden = !(opt && opt.value);
          if (opt && opt.value) accountLink.href = accountLink.dataset.accountLink + encodeURIComponent(opt.value);
        }
        const groups = opt && opt.dataset.audience;
        audienceEl.textContent = opt && opt.value
          ? (groups ? "May serve readers in: " + groups : "This account may not serve any group yet.")
          : "Pick the account the numbers are fetched with.";
        if (readsEl) {
          const unreadable = opt && opt.value ? opt.dataset.unreadable : "";
          readsEl.hidden = !unreadable;
          readsEl.textContent = unreadable
            ? "This account cannot read " + unreadable + ", which your queries use. An admin has to give it access "
              + "before it can fetch these numbers, or pick another account."
            : "";
        }
      }
      if (identitySel) identitySel.addEventListener("change", showAudience);
      showAudience();
      syncModeCards();

      function setStatus(text, tone) {
        summaryEl.textContent = text;
        dotEl.classList.toggle("is-fresh", tone === "fresh");
        dotEl.classList.toggle("is-failed", tone === "failed");
      }

      function renderStatus(body) {
        if (body.mode === "none") { setStatus("Live data is off for this artifact.", ""); return; }
        if (body.mode === "viewer") {
          setStatus("Each reader's numbers are fetched when they open the artifact.", "");
          return;
        }
        const queries = body.queries || [];
        const refreshed = queries.map(function (q) { return q.refreshed_at; }).filter(Boolean).sort();
        const failed = queries.some(function (q) { return q.last_error; });
        summaryEl.replaceChildren();
        if (refreshed.length) {
          summaryEl.appendChild(document.createTextNode("Data as of "));
          summaryEl.appendChild(timeEl(refreshed[0]));
        } else {
          summaryEl.appendChild(document.createTextNode("Not refreshed yet — press Refresh now to fetch the first numbers."));
        }
        if (body.next_allowed_at) {
          summaryEl.appendChild(document.createTextNode(" · next refresh possible "));
          summaryEl.appendChild(timeEl(body.next_allowed_at));
        } else if (body.can_refresh && refreshed.length) {
          // Never refreshed: the "press Refresh now" sentence already says it.
          summaryEl.appendChild(document.createTextNode(" · a refresh is possible now"));
        }
        if (failed) summaryEl.appendChild(document.createTextNode(" · the last refresh of a query failed"));
        sectionStatus("pd-data", "Same for everyone · "
          + (failed ? "last refresh failed" : refreshed.length ? "refreshed " + relText(refreshed[0]) : "not refreshed yet"));
        dotEl.classList.toggle("is-fresh", !failed && refreshed.length > 0);
        dotEl.classList.toggle("is-failed", failed);
      }

      function renderQueries(body) {
        const queries = body.queries || [];
        if (!queries.length) {
          messageRow(tbody, 5, body.mode === "none"
            ? "Turn live data on to see the queries this artifact asks for."
            : "The current version asks for no data.");
          return;
        }
        tbody.replaceChildren();
        queries.forEach(function (q) {
          const tr = document.createElement("tr");
          // A query with SQL (Editors only) expands to show it in a row below.
          if (q.sql) {
            const toggle = el("button", "pd-sql-toggle", "▸ " + q.name);
            toggle.type = "button";
            toggle.setAttribute("aria-expanded", "false");
            toggle.title = "Show the SQL";
            tr.appendChild(cell(toggle));
            const sqlRow = document.createElement("tr");
            sqlRow.className = "pd-sql-row";
            sqlRow.setAttribute("data-pager-skip", "");
            sqlRow.hidden = true;
            const td = document.createElement("td");
            td.colSpan = 5;
            td.appendChild(el("pre", "pd-sql", q.sql));
            sqlRow.appendChild(td);
            toggle.addEventListener("click", function () {
              const open = sqlRow.hidden;
              sqlRow.hidden = !open;
              toggle.setAttribute("aria-expanded", open ? "true" : "false");
              toggle.textContent = (open ? "▾ " : "▸ ") + q.name;
            });
            tr._sqlRow = sqlRow;
          } else {
            tr.appendChild(cell(el("span", "pd-mono", q.name)));
          }
          tr.appendChild(cell(q.description || "—"));
          tr.appendChild(cell(q.row_count == null ? "—" : Number(q.row_count).toLocaleString() + (q.truncated ? " (capped)" : ""), "num"));
          tr.appendChild(cell(q.refreshed_at ? timeEl(q.refreshed_at) : "never"));
          if (q.last_error) {
            const wrap = document.createElement("span");
            wrap.appendChild(el("span", "pd-cell-err", q.last_error));
            if (q.last_attempt_at) {
              const when = el("span", "pd-sub", "");
              when.appendChild(document.createTextNode("tried "));
              when.appendChild(timeEl(q.last_attempt_at));
              wrap.appendChild(when);
            }
            tr.appendChild(cell(wrap));
          } else {
            tr.appendChild(cell("—"));
          }
          tbody.appendChild(tr);
          if (tr._sqlRow) tbody.appendChild(tr._sqlRow);
        });
        paginate(tbody);
      }

      async function loadManifest() {
        try {
          const res = await fetch(base + "/data", { credentials: "same-origin" });
          if (!res.ok) {
            const msg = await errorMessage(res, "Could not load data");
            setStatus(msg, "failed");
            messageRow(tbody, 5, "—");
            return null;
          }
          const body = await res.json();
          renderStatus(body);
          renderQueries(body);
          return body;
        } catch (e) {
          setStatus("Could not load data: " + (e && e.message ? e.message : e), "failed");
          return null;
        }
      }

      onSave(saveBtn, async function () {
        clearErr(errEl);
        const mode = currentMode();
        const payload = {
          data_mode: mode,
          refresh_min_interval_s: Number(cadenceSel.value) || 3600,
        };
        if (remoteCheck) payload.remote_allowed = remoteCheck.checked;
        if (mode === "shared") {
          const account = identitySel ? identitySel.value : "";
          if (!account) {
            showErr(errEl, identitySel
              ? "Choose the technical account the numbers are fetched with."
              : "No technical account is available yet — ask an admin to allow one for artifacts.");
            return;
          }
          payload.data_identity_user_id = account;
        }
        setBusy(saveBtn, true, "Saving…");
        try {
          const res = await putJSON(base + "/data-settings", payload);
          if (!res.ok) {
            // 409 audience_exceeded shows inline, not as a generic toast —
            // the account's audience is the fixable part.
            showErr(errEl, await errorMessage(res, "Could not save data settings"));
            return;
          }
          toast("success", "Data settings saved");
          await loadManifest();
          if (reloadReview) reloadReview();
        } finally {
          setBusy(saveBtn, false, "Save data settings");
        }
      });

      if (refreshBtn) refreshBtn.addEventListener("click", async function () {
        clearErr(errEl);
        setBusy(refreshBtn, true, "Refreshing…");
        try {
          const before = await loadManifest();
          const res = await postJSON(base + "/data/refresh", {});
          if (!res.ok) { showErr(errEl, await errorMessage(res, "Could not start the refresh")); return; }
          // No job-status route at this origin (only the reader host has
          // one) — poll the manifest itself until its generation moves, a
          // bounded number of times.
          for (let i = 0; i < 15; i++) {
            await new Promise(function (r) { setTimeout(r, 2000); });
            const after = await fetch(base + "/data", { credentials: "same-origin" });
            if (after.ok) {
              const body = await after.json();
              if (!before || body.generation !== before.generation) break;
            }
          }
          await loadManifest();
          toast("success", "Refresh requested");
        } finally {
          setBusy(refreshBtn, false, "Refresh now");
        }
      });

      loadManifest();
      reloadReview = codeReview();

      // ── The security check per-reader ("viewer") data waits for ───────
      function codeReview() {
        const box = $("pd-review");
        if (!box) return null;
        const isAdmin = box.dataset.admin === "1";
        const summary = $("pd-review-summary");
        const dot = $("pd-review-dot");
        const authorEl = $("pd-review-author");
        const noteEl = $("pd-review-note");
        const list = $("pd-review-findings");
        const rerunBtn = $("pd-review-rerun");
        const reviewErr = $("pd-review-err");
        const reason = $("pd-review-reason");
        const STATES = {
          pending: "Checking this version — readers' data appears once the check passes.",
          approved: "Approved — readers see their own data.",
          flagged: "Held — the check found a way this version's script could send readers' data off the page.",
          needs_admin: "Held until an Admin approves this version.",
          error: "Held — the check could not finish. Re-run it.",
        };

        function render(body) {
          box.hidden = !body.applies;
          const state = body.state;
          const author = body.author || {};
          // The headline reflects the COMBINED gate: even a passed code
          // review holds data when the version's publisher is not an
          // approved live-data author.
          if (state === "approved" && !author.approved) {
            summary.textContent = "Held — the author of this version is not approved for per-reader data.";
          } else {
            summary.textContent = state ? (STATES[state] || state) : "Not checked yet — it starts when readers open this version.";
          }
          // Only when the hold is needs_admin FOR THE LACK of an automatic
          // check (no model configured, or the check switched off) — not
          // for a version the deterministic scan itself flagged.
          if (!body.automatic && state === "needs_admin") {
            summary.textContent += " This instance has no automatic check (no server-side model, or the check is switched off), so an Admin approves each version.";
          }
          dot.classList.toggle("is-fresh", !!body.data_released);
          dot.classList.toggle("is-failed", state === "flagged" || state === "error" || !(body.author && body.author.approved));
          authorEl.textContent = author.approved
            ? "Author of v" + body.version + ": approved for per-reader data."
            : "Held: the author of v" + body.version + " is not approved for per-reader data — an Admin adds them to the “" + author.group + "” group in Admin → Access.";
          const bits = [];
          if (body.reviewer) bits.push("Checked by " + (body.reviewer_display || body.reviewer) + (body.reviewed_at ? " at " + body.reviewed_at : ""));
          if (body.note) bits.push(body.note);
          noteEl.textContent = bits.join(" — ");
          noteEl.hidden = !bits.length;
          list.replaceChildren();
          (body.findings || []).forEach(function (f) {
            const li = document.createElement("li");
            li.appendChild(document.createTextNode("[" + f.severity + "] " + (f.where || "") + ": " + (f.why || "")));
            if (f.trace) li.appendChild(el("span", "pd-review__trace", f.trace));
            list.appendChild(li);
          });
          list.hidden = !list.children.length;
          // Editors re-run only a failed / never-run check; an Admin any.
          rerunBtn.hidden = !(isAdmin || !state || state === "error");
          sectionStatus("pd-data", body.data_released ? "Each reader sees their own · data released"
            : "Each reader sees their own · data held");
        }

        async function load() {
          const res = await fetch(base + "/code-review", { credentials: "same-origin" });
          if (!res.ok) { showErr(reviewErr, await errorMessage(res, "Could not load the security check")); return; }
          clearErr(reviewErr);
          render(await res.json());
        }

        rerunBtn.addEventListener("click", async function () {
          clearErr(reviewErr);
          setBusy(rerunBtn, true, "Requesting…");
          try {
            const res = await postJSON(base + "/code-review/rerun", {});
            if (!res.ok) { showErr(reviewErr, await errorMessage(res, "Could not re-run the check")); return; }
            render(await res.json());
          } finally {
            setBusy(rerunBtn, false, "Re-run check");
          }
        });

        function decide(decision, btn, label) {
          btn.addEventListener("click", async function () {
            clearErr(reviewErr);
            const text = (reason.value || "").trim();
            if (!text) { showErr(reviewErr, "Write the reason first — it is stored on the version."); return; }
            setBusy(btn, true, "Saving…");
            try {
              const res = await postJSON("/api/admin/artifacts/" + encodeURIComponent(pubId) + "/code-review",
                { decision: decision, reason: text });
              if (!res.ok) { showErr(reviewErr, await errorMessage(res, "Could not save the decision")); return; }
              reason.value = "";
              render(await res.json());
              toast("success", decision === "approve" ? "Approved for readers' data" : "Approval revoked");
            } finally {
              setBusy(btn, false, label);
            }
          });
        }
        if (isAdmin && $("pd-review-approve")) {
          decide("approve", $("pd-review-approve"), "Approve anyway");
          decide("revoke", $("pd-review-revoke"), "Revoke approval");
        }
        load();
        return load;
      }
    })();

    // ── Access analytics (wave 2 Task 5) ──────────────────────────────────
    (function accessAnalytics() {
      const enableCheck = $("pd-readership-enabled");
      if (!enableCheck) return;
      const summaryEl = $("pd-readers-summary");
      const tableWrap = $("pd-readers-table-wrap");
      const tbody = $("pd-readers-tbody");

      function setTile(id, value) {
        const node = $(id);
        if (!node) return;
        node.replaceChildren();
        if (value instanceof Node) node.appendChild(value);
        else node.textContent = value;
      }

      async function loadReads() {
        try {
          const res = await fetch(base + "/reads", { credentials: "same-origin" });
          if (!res.ok) { summaryEl.textContent = await errorMessage(res, "Could not load access analytics"); return; }
          const body = await res.json();
          const s = body.summary || {};
          setTile("pd-reads-total", Number(s.total || 0).toLocaleString());
          setTile("pd-reads-unique", Number(s.unique_readers != null ? s.unique_readers : (s.readers || 0)).toLocaleString());
          setTile("pd-reads-anonymous", Number(s.anonymous || 0).toLocaleString());
          setTile("pd-reads-last", s.last_read_at ? timeEl(s.last_read_at) : "Never");
          sectionStatus("pd-analytics", (enableCheck.checked ? "recording on" : "recording off")
            + " · " + plural(Number(s.total || 0), "open", "opens"));
          const readers = body.readers || [];
          if (!enableCheck.checked) {
            summaryEl.textContent = readers.length
              ? "Recording is off — these numbers stop growing until you turn it back on."
              : "Recording is off. Turn it on to see who opens this artifact.";
          } else {
            summaryEl.textContent = readers.length ? "" : "Nobody has opened this artifact since recording was turned on.";
          }
          tableWrap.hidden = readers.length === 0;
          tbody.replaceChildren();
          readers.forEach(function (r) {
            const tr = document.createElement("tr");
            const who = document.createElement("span");
            who.appendChild(el("span", "", r.name || "—"));
            if (r.email) who.appendChild(el("span", "pd-sub", r.email));
            else if (r.kind === "anonymous") who.appendChild(el("span", "pd-sub", "Public link, no sign-in"));
            tr.appendChild(cell(who));
            tr.appendChild(cell("v" + r.version_number));
            tr.appendChild(cell(Number(r.opens || 0).toLocaleString(), "num"));
            tr.appendChild(cell(timeEl(r.last_read_at)));
            tbody.appendChild(tr);
          });
          paginate(tbody);
        } catch (e) {
          summaryEl.textContent = "Could not load access analytics: " + (e && e.message ? e.message : e);
        }
      }

      enableCheck.addEventListener("change", async function () {
        const res = await patchJSON(base, { readership_enabled: enableCheck.checked });
        if (!res.ok) {
          toast("error", await errorMessage(res, "Could not change the recording setting"));
          enableCheck.checked = !enableCheck.checked;
          return;
        }
        toast("success", enableCheck.checked ? "Recording turned on" : "Recording turned off");
        await loadReads();
      });

      loadReads();
    })();

    // ── Webhooks / Watch this artifact ───────────────────────────────────
    // The role-based notifications section (URL webhooks and agent targets
    // for a manager, a reader's watches otherwise) lives in
    // js/artifact_watch.js, section status included.

    // ── Comments ──────────────────────────────────────────────────────────
    // One card per thread — a passage comment (a quote from the review page)
    // or a document comment (a whole Markdown reply). Every piece of author
    // text goes in through textContent, and a Markdown body through
    // AgnesIssueMarkdown, which builds nodes with createElement (never
    // innerHTML) — a comment is another person's text, the same threat as a
    // synced support comment.
    (function commentsPanel() {
      const wrap = $("pd-comments");
      if (!wrap) return;
      const list = $("pd-comments-list");
      const errEl = $("pd-comments-err");
      const statusSel = $("pd-comments-status");
      const countsEl = $("pd-comments-counts");
      const sendBox = $("pd-comments-send");
      const submitBtn = $("pd-comments-submit");
      const canManage = wrap.dataset.canManage === "true";
      const reviewUrl = wrap.dataset.reviewUrl || "";
      // "Incorporate into a new version": the "Discuss in Agnes" address
      // (`/chat?artifact=<share id>`), stamped by the router only for an
      // Editor who may start a chat on an artifact that still takes a
      // version. Empty → no such button on any row.
      const foldUrl = wrap.dataset.foldUrl || "";
      const liveVersions = (wrap.dataset.liveVersions || "").split(",").filter(Boolean)
        .map(function (n) { return parseInt(n, 10); }).sort(function (a, b) { return b - a; });

      function statusBadge(row) {
        if (row.status === "addressed") {
          return el("span", "badge badge--success", "addressed in v" + row.addressed_in_version);
        }
        if (row.status === "dismissed") return el("span", "badge", "dismissed");
        return el("span", "badge badge--info", "open");
      }

      function renderMarkdown(target, text) {
        const md = window.AgnesIssueMarkdown;
        target.replaceChildren();
        if (md && md.render) target.appendChild(md.render(text || ""));
        else target.appendChild(el("pre", "pd-mono", text || ""));
      }

      async function setStatus(row, payload, successMsg) {
        clearErr(errEl);
        try {
          const res = await patchJSON(base + "/comments/" + encodeURIComponent(row.id), payload);
          if (!res.ok) { showErr(errEl, await errorMessage(res, "Could not update the comment")); return; }
          toast("success", successMsg);
          await load();
        } catch (e) {
          showErr(errEl, "Request failed: " + (e && e.message ? e.message : e));
        }
      }

      function actionsFor(row) {
        const bar = el("div", "pd-comments__actions");
        if (canManage && row.status === "open") {
          if (foldUrl) {
            // Same tab, and the link carries ONLY the comment id: the chat
            // page fetches the comment as the signed-in user and builds the
            // request from a fixed template, so nothing an author wrote —
            // and nothing a crafted link says — becomes the message. The
            // request is pre-filled there, never sent; the new version and
            // the status change still go through the chat's approval cards.
            const foldLink = el("a", "btn btn-secondary btn-sm", "Incorporate into a new version");
            foldLink.href = foldUrl + "&comment=" + encodeURIComponent(row.id);
            bar.appendChild(foldLink);
          }
          if (liveVersions.length) {
            const sel = document.createElement("select");
            sel.setAttribute("aria-label", "Version that addressed it");
            liveVersions.forEach(function (n) {
              const opt = document.createElement("option");
              opt.value = String(n);
              opt.textContent = "v" + n;
              sel.appendChild(opt);
            });
            const selWrap = el("span", "fbar-select");
            selWrap.appendChild(sel);
            const addressBtn = el("button", "btn btn-secondary btn-sm", "Mark addressed in");
            addressBtn.type = "button";
            addressBtn.addEventListener("click", function () {
              setStatus(row, { status: "addressed", addressed_in_version: parseInt(sel.value, 10) },
                "Marked addressed in v" + sel.value);
            });
            bar.appendChild(addressBtn);
            bar.appendChild(selWrap);
          }
          const dismissBtn = el("button", "btn btn-secondary btn-sm", "Dismiss");
          dismissBtn.type = "button";
          dismissBtn.addEventListener("click", async function () {
            const ok = await window.confirmModal({
              title: "Dismiss this comment?",
              message: "It stays in the list as dismissed; its author can see that.",
              confirmText: "Dismiss",
            });
            if (ok) setStatus(row, { status: "dismissed" }, "Comment dismissed");
          });
          bar.appendChild(dismissBtn);
        } else if (canManage) {
          const reopenBtn = el("button", "btn btn-secondary btn-sm", "Reopen");
          reopenBtn.type = "button";
          reopenBtn.addEventListener("click", function () { setStatus(row, { status: "open" }, "Comment reopened"); });
          bar.appendChild(reopenBtn);
        } else if (row.mine && row.status === "open") {
          const withdrawBtn = el("button", "btn btn-secondary btn-sm", "Withdraw");
          withdrawBtn.type = "button";
          withdrawBtn.addEventListener("click", async function () {
            const ok = await window.confirmModal({
              title: "Withdraw your comment?",
              message: "It stays in the list as withdrawn.",
              confirmText: "Withdraw",
            });
            if (ok) setStatus(row, { status: "dismissed" }, "Comment withdrawn");
          });
          bar.appendChild(withdrawBtn);
        }
        return bar;
      }

      function card(row) {
        const li = el("li", "pd-comments__item");
        li.dataset.commentId = row.id;
        const isDocument = row.kind === "document";
        const head = el("div", "pd-comments__head");
        const firstLine = String(row.body || "").trim().split("\n")[0] || "";
        const heading = isDocument
          ? (row.title || firstLine.replace(/^#+\s*/, "").slice(0, 120) || "Document comment")
          : "“" + String((row.selector || {}).exact || "").slice(0, 120) + "”";
        head.appendChild(el("span", "pd-comments__title", heading));
        head.appendChild(el("span", "badge", isDocument ? "document" : "passage"));
        head.appendChild(statusBadge(row));
        const replies = (row.replies || []).length;
        const meta = el("span", "pd-comments__meta", (row.author_name || "a reader") + " · on v" + row.version_number
          + (replies ? " · " + plural(replies, "reply", "replies") : "") + " · ");
        meta.appendChild(timeEl(row.created_at));
        head.appendChild(meta);
        li.appendChild(head);

        const lines = String(row.body || "").trim().split("\n").filter(function (l) { return l.trim(); });
        li.appendChild(el("p", "pd-comments__preview", lines.slice(0, 3).join(" ").slice(0, 280)));
        if (row.status_note) li.appendChild(el("p", "pd-comments__note", "Note: " + row.status_note));

        const body = el("div", "pd-comments__body");
        body.hidden = true;
        const bar = actionsFor(row);
        if (isDocument || lines.length > 3) {
          const toggle = el("button", "btn btn-secondary btn-sm", "Show full comment");
          toggle.type = "button";
          toggle.setAttribute("aria-expanded", "false");
          toggle.addEventListener("click", function () {
            const open = body.hidden;
            if (open && !body.childNodes.length) renderMarkdown(body, row.body);
            body.hidden = !open;
            toggle.textContent = open ? "Hide" : "Show full comment";
            toggle.setAttribute("aria-expanded", open ? "true" : "false");
          });
          bar.insertBefore(toggle, bar.firstChild);
        }
        if (!isDocument && reviewUrl) {
          const link = el("a", "btn btn-secondary btn-sm", "Open on the page");
          link.href = reviewUrl + (row.version_number ? "?v=" + encodeURIComponent(row.version_number) : "");
          link.target = "_blank";
          link.rel = "noopener";
          bar.appendChild(link);
        }
        li.appendChild(bar);
        li.appendChild(body);
        return li;
      }

      async function load() {
        clearErr(errEl);
        const status = statusSel ? statusSel.value : "open";
        const url = base + "/comments" + (status ? "?status=" + encodeURIComponent(status) : "");
        try {
          const res = await fetch(url, { credentials: "same-origin" });
          if (!res.ok) {
            list.replaceChildren(el("li", "pd-note", await errorMessage(res, "Could not load comments")));
            return;
          }
          const body = await res.json();
          const rows = body.data || [];
          if (sendBox) sendBox.hidden = !body.may_comment;
          document.querySelectorAll("[data-pd-comment-invite]").forEach(function (n) { n.hidden = !body.may_comment; });
          document.querySelectorAll("[data-pd-comment-closed]").forEach(function (n) { n.hidden = !!body.may_comment; });
          // `scope: "own"` — comments are not visible to everyone and the
          // caller is not an Editor: say so, and do not claim "from everyone".
          document.querySelectorAll("[data-pd-comment-scope-own]").forEach(function (n) { n.hidden = body.scope !== "own"; });
          document.querySelectorAll("[data-pd-comment-scope-all]").forEach(function (n) { n.hidden = body.scope === "own"; });
          if (countsEl) {
            const c = body.counts;
            countsEl.textContent = c ? (c.open + " open · " + c.addressed + " addressed · " + c.dismissed + " dismissed") : "";
          }
          if (body.counts) sectionStatus("pd-comments-section", body.counts.open + " open");
          list.replaceChildren();
          paginate(list);
          if (!rows.length) {
            const empty = status === "open" ? "No open comments." : "No comments here.";
            list.appendChild(el("li", "pd-note", body.scope === "own" ? empty + " You see only your own comments." : empty));
            return;
          }
          rows.forEach(function (row) { list.appendChild(card(row)); });
          paginate(list);
        } catch (e) {
          list.replaceChildren(el("li", "pd-note", "Could not load comments: " + (e && e.message ? e.message : e)));
        }
      }

      if (statusSel) statusSel.addEventListener("change", load);

      if (submitBtn) submitBtn.addEventListener("click", async function () {
        clearErr(errEl);
        const bodyEl = $("pd-comments-body");
        const titleEl = $("pd-comments-title");
        const text = bodyEl ? bodyEl.value : "";
        if (!text.trim()) { showErr(errEl, "Write the comment first."); return; }
        const payload = { body: text };
        const title = titleEl ? titleEl.value.trim() : "";
        if (title) payload.title = title;
        setBusy(submitBtn, true, "Posting…");
        try {
          const res = await postJSON(base + "/comments", payload);
          if (!res.ok) { showErr(errEl, await errorMessage(res, "Could not post the comment")); return; }
          if (bodyEl) bodyEl.value = "";
          if (titleEl) titleEl.value = "";
          toast("success", "Comment posted");
          if (statusSel) statusSel.value = "open";
          await load();
        } catch (e) {
          showErr(errEl, "Request failed: " + (e && e.message ? e.message : e));
        } finally {
          setBusy(submitBtn, false, "Post comment");
        }
      });

      load();
    })();

    (function settingsSheet() {
      const sheet = $("pd-sheet");
      if (!sheet) return;
      const panel = sheet.querySelector(".ds-drawer__panel");
      const body = $("pd-sheet-body");
      const saveBtn = $("pd-sheet-save");
      const stateEl = $("pd-sheet-state");
      const resting = stateEl ? stateEl.textContent : "";
      const SAVED_KEY = "agnes.artifact.sheet-saved";
      const dirty = new Set();
      let opener = null;
      let saving = false;

      function setState(text, tone) {
        if (!stateEl) return;
        stateEl.textContent = text;
        stateEl.classList.toggle("is-dirty", tone === "dirty");
        stateEl.classList.toggle("is-error", tone === "error");
      }
      function handlerFor(section) {
        for (const [btn, run] of sheetSaves) {
          if (section.contains(btn)) return run;
        }
        return null;
      }
      function markDirty(target) {
        const section = target.closest(".detail-section");
        if (!section || !handlerFor(section)) return;
        dirty.add(section);
        if (saveBtn) saveBtn.disabled = saving;
        setState("Unsaved changes", "dirty");
      }
      body.addEventListener("change", function (e) {
        if (e.target.type === "search" || e.target.hasAttribute("list")) return;
        markDirty(e.target);
      });
      body.addEventListener("input", function (e) {
        if (e.target.type === "search" || e.target.hasAttribute("list")) return;
        markDirty(e.target);
      });
      body.addEventListener("click", function (e) {
        const btn = e.target.closest("#pd-menu-items-show-all");
        if (btn) markDirty(btn);
      });

      function focusables() {
        return Array.prototype.filter.call(
          panel.querySelectorAll("a[href], button, input, select, textarea, [tabindex]:not([tabindex='-1'])"),
          function (node) { return !node.disabled && node.offsetParent !== null; }
        );
      }
      function open(target) {
        if (sheet.hidden) {
          opener = document.activeElement;
          sheet.hidden = false;
          sheet.classList.add("is-open");
          document.documentElement.style.overflow = "hidden";
        }
        if (target && target !== sheet) {
          if (window.AgnesDetailSections) window.AgnesDetailSections.expand(target);
          window.setTimeout(function () {
            target.scrollIntoView({ block: "start" });
            const field = target.matches("input, select, textarea, button") ? target
              : target.querySelector("input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])");
            const x = sheet.querySelector(".ds-drawer__x");
            (field || x).focus({ preventScroll: true });
          }, 120);
        } else {
          const x = sheet.querySelector(".ds-drawer__x");
          if (x) x.focus();
        }
      }
      function shut() {
        sheet.classList.remove("is-open");
        sheet.hidden = true;
        document.documentElement.style.overflow = "";
        if (opener && opener.isConnected) opener.focus();
        opener = null;
      }
      async function close() {
        if (saving) return;
        if (!dirty.size) return shut();
        const discard = await window.confirmModal({
          title: "Discard your changes?",
          message: "Nothing is saved yet. If you close now, the changes you made here are lost.",
          confirmText: "Discard",
          danger: true,
        });
        if (discard) window.location.reload();
      }
      sheet.querySelectorAll("[data-pd-sheet-close]").forEach(function (node) {
        node.addEventListener("click", close);
      });
      sheet.addEventListener("keydown", function (e) {
        if (e.key === "Escape") { e.preventDefault(); close(); return; }
        if (e.key !== "Tab") return;
        const nodes = focusables();
        if (!nodes.length) return;
        const first = nodes[0];
        const last = nodes[nodes.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      });
      document.querySelectorAll("[data-pd-sheet-open]").forEach(function (btn) {
        btn.addEventListener("click", function () { open(null); });
      });
      function sheetTarget(hash) {
        const id = hash ? decodeURIComponent(hash.replace(/^#/, "")) : "";
        const target = id ? document.getElementById(id) : null;
        return target && sheet.contains(target) ? target : null;
      }
      document.addEventListener("click", function (e) {
        const link = e.target.closest('a[href^="#"]');
        if (!link) return;
        const target = sheetTarget(link.getAttribute("href"));
        if (!target) return;
        e.preventDefault();
        open(target);
      });
      const landing = sheetTarget(window.location.hash);
      if (landing) open(landing);

      async function saveAll() {
        if (saving || !dirty.size) return;
        saving = true;
        setBusy(saveBtn, true, "Saving…");
        setState("Saving…");
        const realAlert = window.alertModal;
        sheetBatch = { failed: false, reload: false };
        window.alertModal = function (msg) {
          if (sheetBatch) sheetBatch.failed = true;
          return realAlert ? realAlert(msg) : Promise.resolve();
        };
        const failed = [];
        let saved = 0;
        for (const section of Array.from(dirty)) {
          const run = handlerFor(section);
          if (!run) { dirty.delete(section); continue; }
          sheetBatch.failed = false;
          sheetBatch.message = sheetBatch.message || "";
          try { await run(); } catch (e) {
            sheetBatch.failed = true;
            sheetBatch.message = e && e.message ? e.message : String(e);
          }
          if (sheetBatch.failed) failed.push(section);
          else { dirty.delete(section); saved += 1; }
        }
        window.alertModal = realAlert;
        const message = sheetBatch.message || "";
        sheetBatch = null;
        saving = false;
        setBusy(saveBtn, false, "Save");
        if (failed.length) {
          saveBtn.disabled = false;
          const why = message ? " " + message : "";
          setState((saved ? "Some changes were saved. Fix the one marked below and save again." : "Nothing was saved. Fix the one marked below and save again.") + why, "error");
          failed[0].scrollIntoView({ block: "start" });
          return;
        }
        try { window.sessionStorage.setItem(SAVED_KEY, pubId); } catch (_) {}
        window.location.reload();
      }
      if (saveBtn) saveBtn.addEventListener("click", saveAll);

      let reopened = false;
      try {
        reopened = window.sessionStorage.getItem(SAVED_KEY) === pubId;
        if (reopened) window.sessionStorage.removeItem(SAVED_KEY);
      } catch (_) {}
      if (reopened) {
        open(null);
        setState("Saved.");
      } else {
        setState(resting);
      }
    })();
  })();
})();
