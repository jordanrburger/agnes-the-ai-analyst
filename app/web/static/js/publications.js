/* =====================================================================
 * publications.js — the Publications web section (plan Task 11).
 *
 * Three pages share this one file (guarded by element presence, the same
 * convention chat.js/library.js use for their multi-purpose scripts):
 *
 *   - /publications                — "New publication" modal
 *   - /publications/design-systems — "New design system" modal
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

  /** The message worth showing a human from a Publications API error body
   *  (`{"detail": {"error": "...", "message": "...", "hint": "..."}}` —
   *  see `src.publications.errors.PublicationError.as_dict`). */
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
    const uploadField = $("pub-new-upload-field");
    const pasteField = $("pub-new-paste-field");
    const fileInput = $("pub-new-file");
    const markdownInput = $("pub-new-markdown");
    const titleInput = $("pub-new-title-input");
    const visibilitySelect = $("pub-new-visibility");
    const designSystemSelect = $("pub-new-design-system");

    function setMode(mode) {
      const upload = mode === "upload";
      uploadModeBtn.setAttribute("aria-pressed", String(upload));
      pasteModeBtn.setAttribute("aria-pressed", String(!upload));
      uploadField.hidden = !upload;
      pasteField.hidden = upload;
    }

    function reset() {
      clearErr(errEl);
      fileInput.value = "";
      markdownInput.value = "";
      titleInput.value = "";
      setMode("upload");
      setBusy(submitBtn, false, "Publish");
    }

    if (openBtn) openBtn.addEventListener("click", function () { reset(); openModal(modal); fileInput.focus(); });
    if (cancelBtn) cancelBtn.addEventListener("click", function () { closeModal(modal); });
    modal.addEventListener("click", function (e) { if (e.target === modal) closeModal(modal); });
    if (uploadModeBtn) uploadModeBtn.addEventListener("click", function () { setMode("upload"); });
    if (pasteModeBtn) pasteModeBtn.addEventListener("click", function () { setMode("paste"); });

    if (submitBtn) submitBtn.addEventListener("click", async function () {
      clearErr(errEl);
      const payload = {
        title: titleInput.value.trim() || null,
        visibility: visibilitySelect.value,
        design_system: designSystemSelect.value || null,
      };
      try {
        const uploading = uploadModeBtn.getAttribute("aria-pressed") === "true";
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
        const res = await postJSON("/api/publications", payload);
        if (!res.ok) { showErr(errEl, await errorMessage(res, "Could not create the Publication")); return; }
        const pub = await res.json();
        window.location.assign("/publications/" + encodeURIComponent(pub.id));
      } catch (e) {
        showErr(errEl, "Could not create the Publication: " + (e && e.message ? e.message : e));
      } finally {
        setBusy(submitBtn, false, "Publish");
      }
    });
  })();

  // ── /publications/design-systems — "New design system" ─────────────────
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

  // ── /publications/{id} — the detail page ────────────────────────────────
  (function detailPage() {
    const page = document.querySelector(".publication-detail-page");
    if (!page) return;
    const pubId = page.dataset.pubId;
    const base = "/api/publications/" + encodeURIComponent(pubId);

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

    // Visibility.
    const saveVisBtn = $("pd-save-visibility");
    if (saveVisBtn) saveVisBtn.addEventListener("click", async function () {
      const visibility = $("pd-visibility").value;
      setBusy(saveVisBtn, true, "Saving…");
      try {
        const res = await putJSON(base + "/visibility", { visibility: visibility });
        if (!res.ok) { await window.alertModal(await errorMessage(res, "Could not update visibility")); return; }
        toast("success", "Visibility updated");
        await reload();
      } finally {
        setBusy(saveVisBtn, false, "Save");
      }
    });

    // Settings (status / accept-versions / comments / reader menu).
    const saveSettingsBtn = $("pd-save-settings");
    if (saveSettingsBtn) saveSettingsBtn.addEventListener("click", async function () {
      setBusy(saveSettingsBtn, true, "Saving…");
      try {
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
        setBusy(saveSettingsBtn, false, "Save");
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
        { title: "Restore this Publication?", message: "It becomes reachable at its link again.", confirmText: "Restore", danger: false, successMsg: "Restored" },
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
          return postJSON("/api/admin/publications/" + encodeURIComponent(pubId) + "/transfer-ownership", {
            new_owner_user_id: newOwner,
          });
        }
      );
    });
  })();
})();
