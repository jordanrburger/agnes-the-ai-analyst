/* =====================================================================
 * publications.js — the Artifacts web section (plan Task 11).
 *
 * Three pages share this one file (guarded by element presence, the same
 * convention chat.js/library.js use for their multi-purpose scripts):
 *
 *   - /publications                — "New publication" modal
 *   - /artifacts/design-systems — "New design system" modal
 *   - /publications/{id}           — every state-changing detail-page action
 *
 * Every write is a `fetch` against the REST API (`credentials:
 * "same-origin"` — Origin-gated, no CSRF token needed) built in
 * `app/api/publications.py` / `app/api/publication_comments.py` /
 * `app/api/design_systems.py` / `app/api/publications_admin.py`. The page
 * itself is a plain server render (`app/web/router.py`), so every action
 * here finishes with a full reload rather than a client-side patch — the
 * server-rendered table/section is always the truth after that reload.
 *
 * Confirmations use `window.confirmModal` (modal.js) — never `confirm()`.
 * The "New publication"/"New design system" dialogs are static markup using
 * the same `.modal-backdrop`/`.modal-card`/`.modal-actions` building blocks
 * modal.js's own dialogs render (style-custom.css), with `.modal-overlay` so
 * the app-global Escape handler (_app_scripts.html) closes them for free.
 * ===================================================================== */
(function () {
  "use strict";

  function $(id) { return document.getElementById(id); }

  /** The message worth showing a human from an Artifacts API error body
   *  (`{"detail": {"error": "...", "message": "...", "hint": "..."}}` —
   *  see `src.artifacts.errors.PublicationError.as_dict`). */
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

  function showErr(el, msg) {
    if (!el) return;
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

  // ── /publications — "New publication" ──────────────────────────────────
  (function newPublicationDialog() {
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

  // ── /artifacts/design-systems — "New design system" ─────────────────
  (function newDesignSystemDialog() {
    const modal = $("ds-new-modal");
    if (!modal) return;

    const openBtn = $("ds-new-btn");
    const cancelBtn = $("ds-new-cancel");
    const submitBtn = $("ds-new-submit");
    const errEl = $("ds-new-err");
    const slugInput = $("ds-new-slug");
    const nameInput = $("ds-new-name");
    const descInput = $("ds-new-description");

    function reset() {
      clearErr(errEl);
      slugInput.value = "";
      nameInput.value = "";
      descInput.value = "";
      setBusy(submitBtn, false, "Create");
    }

    if (openBtn) openBtn.addEventListener("click", function () { reset(); openModal(modal); slugInput.focus(); });
    if (cancelBtn) cancelBtn.addEventListener("click", function () { closeModal(modal); });
    modal.addEventListener("click", function (e) { if (e.target === modal) closeModal(modal); });

    if (submitBtn) submitBtn.addEventListener("click", async function () {
      clearErr(errEl);
      const slug = slugInput.value.trim();
      const name = nameInput.value.trim();
      if (!slug || !name) { showErr(errEl, "Slug and name are both required."); return; }
      setBusy(submitBtn, true, "Creating…");
      try {
        const res = await postJSON("/api/design-systems", {
          slug: slug, name: name, description: descInput.value.trim() || null,
        });
        if (!res.ok) { showErr(errEl, await errorMessage(res, "Could not create the design system")); return; }
        window.location.reload();
      } catch (e) {
        showErr(errEl, "Could not create the design system: " + (e && e.message ? e.message : e));
      } finally {
        setBusy(submitBtn, false, "Create");
      }
    });
  })();

  // ── /artifacts/design-systems — "Import the starter design systems" ──
  // Admin-only one-shot (`POST /api/admin/design-systems/import-examples`);
  // the button is rendered only while some of the shipped systems are
  // missing, and the endpoint is idempotent anyway, so a double click can
  // never duplicate anything.
  (function importExampleDesignSystems() {
    const btn = $("ds-import-examples");
    if (!btn) return;
    btn.addEventListener("click", async function () {
      setBusy(btn, true, "Importing…");
      try {
        const res = await postJSON("/api/admin/design-systems/import-examples", {});
        if (!res.ok) {
          await window.alertModal(await errorMessage(res, "Could not import the starter design systems"));
          return;
        }
        const body = await res.json();
        const added = (body.imported || []).length;
        toast("success", added
          ? "Imported " + added + " design system" + (added === 1 ? "" : "s")
          : "Every starter design system was already here");
        window.location.reload();
      } catch (e) {
        await window.alertModal("Could not import the starter design systems: " + (e && e.message ? e.message : e));
      } finally {
        setBusy(btn, false, "Import the starter design systems");
      }
    });
  })();

  // ── /publications/{id} — the detail page ────────────────────────────────
  (function detailPage() {
    const page = document.querySelector(".publication-detail-page");
    if (!page) return;
    const pubId = page.dataset.pubId;
    const base = "/api/artifacts/" + encodeURIComponent(pubId);

    async function reload() { window.location.reload(); }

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

    // Copy-link buttons (`.pd-copy[data-copy]`).
    page.querySelectorAll(".pd-copy").forEach(function (btn) {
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

    // Versions table: promote / reject / pin / delete.
    page.querySelectorAll("[data-pub-action]").forEach(function (btn) {
      const action = btn.dataset.pubAction;
      const number = btn.dataset.version;
      if (action === "promote") {
        btn.addEventListener("click", function () {
          withConfirmedAction(
            { title: "Promote v" + number + "?", message: "It becomes the live head.", confirmText: "Promote", danger: false, successMsg: "Promoted v" + number },
            function () { return postJSON(base + "/versions/" + encodeURIComponent(number) + "/promote", {}); }
          );
        });
      } else if (action === "reject") {
        btn.addEventListener("click", function () {
          withConfirmedAction(
            { title: "Reject v" + number + "?", message: "The proposal is discarded.", confirmText: "Reject", successMsg: "Rejected v" + number },
            function () { return del(base + "/versions/" + encodeURIComponent(number)); }
          );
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
      } else if (action === "revoke-invitation") {
        const invId = btn.dataset.invitation;
        btn.addEventListener("click", function () {
          withConfirmedAction(
            { title: "Revoke this invitation?", message: "The guest immediately loses access.", confirmText: "Revoke", successMsg: "Invitation revoked" },
            function () { return del(base + "/invitations/" + encodeURIComponent(invId)); }
          );
        });
      }
    });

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

    // Settings — one Save for the whole section. Link reach ("who can open
    // the link") is a SEPARATE endpoint from the rest (`PUT .../visibility`
    // vs `PATCH …`) and is owner-only, so the select is simply absent for a
    // manager; when it is there and unchanged, it is not sent at all.
    const saveSettingsBtn = $("pd-save-settings");
    if (saveSettingsBtn) saveSettingsBtn.addEventListener("click", async function () {
      const visSelect = $("pd-visibility");
      const visibility = visSelect ? visSelect.value : null;
      const visibilityChanged = !!visSelect && visibility !== visSelect.dataset.initial;
      setBusy(saveSettingsBtn, true, "Saving…");
      try {
        if (visibilityChanged) {
          const visRes = await putJSON(base + "/visibility", { visibility: visibility });
          if (!visRes.ok) { await window.alertModal(await errorMessage(visRes, "Could not update who can open the link")); return; }
        }
        const res = await patchJSON(base, {
          status: $("pd-status").value,
          accept_versions_mode: $("pd-accept-versions").value,
          comments_mode: $("pd-comments-mode").value,
          reader_menu: $("pd-reader-menu").checked,
        });
        if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not save settings")); return; }
        toast("success", "Settings saved");
        await reload();
      } finally {
        setBusy(saveSettingsBtn, false, "Save settings");
      }
    });

    // Invitations: create (secret shown once).
    const inviteBtn = $("pd-invite-create");
    if (inviteBtn) inviteBtn.addEventListener("click", async function () {
      const nameInput = $("pd-invite-name");
      const name = nameInput.value.trim();
      if (!name) { toast("error", "Name the guest first"); return; }
      setBusy(inviteBtn, true, "Creating…");
      try {
        const res = await postJSON(base + "/invitations", { name: name });
        if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not create the invitation")); return; }
        const inv = await res.json();
        const link = inv.guest_url || "(no reader host configured — share the invitation ID and secret directly)";
        await window.alertModal({
          title: "Invitation created — shown once",
          message: "Send this link to " + name + ":\n" + link,
        });
        await reload();
      } finally {
        setBusy(inviteBtn, false, "Create invitation");
      }
    });

    // Trash / restore / purge.
    const trashBtn = $("pd-trash");
    if (trashBtn) trashBtn.addEventListener("click", function () {
      withConfirmedAction(
        { title: "Move to trash?", message: "It stops being reachable at its link until restored.", confirmText: "Move to trash", successMsg: "Moved to trash" },
        function () { return del(base); }
      );
    });
    const restoreBtn = $("pd-restore");
    if (restoreBtn) restoreBtn.addEventListener("click", function () {
      withConfirmedAction(
        { title: "Restore this Artifact?", message: "It becomes reachable at its link again.", confirmText: "Restore", danger: false, successMsg: "Restored" },
        function () { return postJSON(base + "/restore", {}); }
      );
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

    // Invitations: "may propose" toggle.
    page.querySelectorAll('[data-pub-action="toggle-may-propose"]').forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const invId = btn.dataset.invitation;
        const next = btn.dataset.mayPropose !== "true";
        const res = await patchJSON(base + "/invitations/" + encodeURIComponent(invId), { may_propose: next });
        if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not update the invitation")); return; }
        toast("success", next ? "Proposing enabled" : "Proposing disabled");
        await reload();
      });
    });

    // ── Data panel (wave 2, spec §2.1/§6) ─────────────────────────────────
    (function dataPanel() {
      const modeSel = $("pd-data-mode");
      if (!modeSel) return; // not a manager, or the artifact is trashed
      const identitySel = $("pd-data-identity");
      const cadenceInput = $("pd-data-cadence");
      const remoteCheck = $("pd-data-remote");
      const saveBtn = $("pd-data-save");
      const refreshBtn = $("pd-data-refresh");
      const errEl = $("pd-data-err");
      const summaryEl = $("pd-data-summary");
      const tbody = $("pd-data-queries-tbody");

      function escHtml(s) {
        return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
          return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
        });
      }

      async function loadManifest() {
        try {
          const res = await fetch(base + "/data", { credentials: "same-origin" });
          if (!res.ok) { tbody.innerHTML = "<tr><td colspan=\"5\">" + escHtml(await errorMessage(res, "Could not load data")) + "</td></tr>"; return; }
          const body = await res.json();
          const queries = body.queries || [];
          if (!queries.length) {
            tbody.innerHTML = "<tr><td colspan=\"5\">No queries in the head version.</td></tr>";
          } else {
            tbody.innerHTML = queries.map(function (q) {
              return "<tr><td>" + escHtml(q.name) + "</td><td>" + escHtml(q.description || "—") + "</td>"
                + "<td>" + (q.row_count == null ? "—" : escHtml(q.row_count)) + "</td>"
                + "<td>" + (q.refreshed_at ? escHtml(q.refreshed_at) : "never") + "</td>"
                + "<td>" + (q.last_error ? escHtml(q.last_error) : "—") + "</td></tr>";
            }).join("");
          }
          const parts = ["Mode: " + escHtml(body.mode)];
          if (body.generation) parts.push("generation " + escHtml(body.generation));
          if (body.next_allowed_at) parts.push("next refresh at " + escHtml(body.next_allowed_at));
          summaryEl.textContent = parts.join(" · ");
        } catch (e) {
          summaryEl.textContent = "Could not load data: " + (e && e.message ? e.message : e);
        }
      }

      function toggleIdentityVisibility() {
        const wrap = $("pd-data-identity-wrap");
        if (wrap) wrap.style.display = modeSel.value === "shared" ? "" : "none";
      }
      modeSel.addEventListener("change", toggleIdentityVisibility);
      toggleIdentityVisibility();

      if (saveBtn) saveBtn.addEventListener("click", async function () {
        clearErr(errEl);
        const payload = {
          data_mode: modeSel.value,
          refresh_min_interval_s: Number(cadenceInput.value) || 3600,
          remote_allowed: remoteCheck.checked,
        };
        if (modeSel.value === "shared") payload.data_identity_user_id = identitySel.value || null;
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
        } finally {
          setBusy(saveBtn, false, "Save data settings");
        }
      });

      if (refreshBtn) refreshBtn.addEventListener("click", async function () {
        setBusy(refreshBtn, true, "Refreshing…");
        try {
          const res = await postJSON(base + "/data/refresh", {});
          if (!res.ok) { toast("error", await errorMessage(res, "Could not start the refresh")); return; }
          // No job-status route at this origin (only the reader host has
          // one) — poll the manifest itself until its generation/refreshed
          // timestamps move, a bounded number of times.
          const before = await (await fetch(base + "/data", { credentials: "same-origin" })).json().catch(function () { return {}; });
          for (let i = 0; i < 15; i++) {
            await new Promise(function (r) { setTimeout(r, 2000); });
            const after = await fetch(base + "/data", { credentials: "same-origin" });
            if (after.ok) {
              const body = await after.json();
              if (body.generation !== before.generation) { await loadManifest(); break; }
            }
          }
          await loadManifest();
          toast("success", "Refresh requested");
        } finally {
          setBusy(refreshBtn, false, "Refresh now");
        }
      });

      loadManifest();
    })();

    // ── Readers panel (wave 2 Task 5) ─────────────────────────────────────
    (function readersPanel() {
      const enableCheck = $("pd-readership-enabled");
      if (!enableCheck) return;
      const summaryEl = $("pd-readers-summary");
      const tableWrap = $("pd-readers-table-wrap");
      const tbody = $("pd-readers-tbody");

      function escHtml(s) {
        return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
          return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
        });
      }

      async function loadReads() {
        if (!enableCheck.checked) {
          summaryEl.textContent = "Off — Agnes is not recording readers.";
          tableWrap.hidden = true;
          return;
        }
        try {
          const res = await fetch(base + "/reads", { credentials: "same-origin" });
          if (!res.ok) { summaryEl.textContent = await errorMessage(res, "Could not load readers"); return; }
          const body = await res.json();
          const s = body.summary || {};
          summaryEl.textContent = (s.readers || 0) + " reader" + (s.readers === 1 ? "" : "s")
            + (s.anonymous ? ", " + s.anonymous + " anonymous" : "")
            + (s.last_read_at ? " · last read " + s.last_read_at : "");
          const recent = body.recent || [];
          tableWrap.hidden = recent.length === 0;
          tbody.innerHTML = recent.map(function (r) {
            const who = r.user_id || (r.anonymous ? "anonymous" : r.guest_id) || "—";
            return "<tr><td>" + escHtml(who) + "</td><td>v" + escHtml(r.version_number) + "</td><td>" + escHtml(r.read_at) + "</td></tr>";
          }).join("");
        } catch (e) {
          summaryEl.textContent = "Could not load readers: " + (e && e.message ? e.message : e);
        }
      }

      enableCheck.addEventListener("change", async function () {
        const res = await patchJSON(base, { readership_enabled: enableCheck.checked });
        if (!res.ok) {
          toast("error", await errorMessage(res, "Could not change the readership setting"));
          enableCheck.checked = !enableCheck.checked;
          return;
        }
        toast("success", enableCheck.checked ? "Reader recording enabled" : "Reader recording disabled");
        await loadReads();
      });

      loadReads();
    })();

    // ── Webhooks panel (wave 2 Task 5) ────────────────────────────────────
    (function webhooksPanel() {
      const addBtn = $("pd-webhook-add");
      if (!addBtn) return;
      const urlInput = $("pd-webhook-url");
      const errEl = $("pd-webhook-err");
      const tbody = $("pd-webhooks-tbody");
      const eventsWrap = $("pd-webhook-events");

      function escHtml(s) {
        return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
          return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
        });
      }

      async function loadWebhooks() {
        try {
          const res = await fetch(base + "/webhooks", { credentials: "same-origin" });
          if (!res.ok) { tbody.innerHTML = "<tr><td colspan=\"4\">" + escHtml(await errorMessage(res, "Could not load webhooks")) + "</td></tr>"; return; }
          const body = await res.json();
          const rows = body.data || [];
          tbody.innerHTML = rows.length ? rows.map(function (w) {
            return "<tr data-webhook-id=\"" + escHtml(w.id) + "\"><td>" + escHtml(w.url) + "</td>"
              + "<td>" + escHtml((w.events || []).join(", ")) + "</td>"
              + "<td>" + (w.active ? "yes" : "no") + "</td>"
              + "<td><button type=\"button\" class=\"btn btn-secondary btn-sm\" data-webhook-remove=\"" + escHtml(w.id) + "\">Remove</button></td></tr>";
          }).join("") : "<tr><td colspan=\"4\">No webhooks yet.</td></tr>";
          tbody.querySelectorAll("[data-webhook-remove]").forEach(function (btn) {
            btn.addEventListener("click", function () {
              withConfirmedAction(
                { title: "Remove this webhook?", message: "It stops receiving change notifications.", confirmText: "Remove", successMsg: "Webhook removed" },
                function () { return del(base + "/webhooks/" + encodeURIComponent(btn.dataset.webhookRemove)); }
              );
            });
          });
        } catch (e) {
          tbody.innerHTML = "<tr><td colspan=\"4\">Could not load webhooks: " + escHtml(e && e.message ? e.message : e) + "</td></tr>";
        }
      }

      addBtn.addEventListener("click", async function () {
        clearErr(errEl);
        const url = urlInput.value.trim();
        if (!url) { showErr(errEl, "Enter a URL"); return; }
        const events = Array.prototype.slice.call(eventsWrap.querySelectorAll("input[type=checkbox]"))
          .filter(function (i) { return i.checked; }).map(function (i) { return i.value; });
        if (!events.length) { showErr(errEl, "Pick at least one event"); return; }
        setBusy(addBtn, true, "Adding…");
        try {
          const res = await postJSON(base + "/webhooks", { url: url, events: events });
          if (!res.ok) { showErr(errEl, await errorMessage(res, "Could not create the webhook")); return; }
          const webhook = await res.json();
          await window.alertModal({
            title: "Webhook created — signing secret shown once",
            message: "Store this secret to verify deliveries:\n" + webhook.secret,
          });
          urlInput.value = "";
          await loadWebhooks();
        } finally {
          setBusy(addBtn, false, "Add webhook");
        }
      });

      loadWebhooks();
    })();
  })();
})();
