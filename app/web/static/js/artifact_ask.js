/* =====================================================================
 * artifact_ask.js — the "Ask Agnes" companion page (`/artifacts/{ref}/ask`,
 * design spec 2026-09-27 §5.6–5.7).
 *
 * Three things live here, and the boundary between them is the point:
 *
 *  1. THE FRAME. The artifact is the reader host's ask-mode embed, opened
 *     with a one-time code this page mints (`POST /api/artifacts/{id}/
 *     embed-codes`, purpose "ask", exactly one version) — the reader host's
 *     cookie never rides into a cross-site frame, so the code is how the
 *     frame authenticates. A code is single-use and short-lived: every load
 *     (and every reload of the frame) mints afresh.
 *
 *  2. THE SELECTION. The frame runs `sandbox="allow-scripts"` with no
 *     `allow-same-origin`, so the author's document has an OPAQUE origin and
 *     can reach this page only through `postMessage`. Everything it posts is
 *     a claim from author-controlled code: a message counts only when
 *     `event.source` is our frame's window AND `event.origin` is what that
 *     frame can legitimately report — the literal string "null" for the
 *     sandboxed frame (an opaque origin serialises as "null"), or the reader
 *     host's origin should a deployment ever frame it unsandboxed. Then the
 *     shape is checked and every field re-capped (the helper caps too; a
 *     forged message need not). A selection is only STAGED as a text-only
 *     chip (`textContent`, never markup); nothing is sent, run or charged
 *     until the reader presses Send in this trusted panel. Parent → frame
 *     messages (`ask-mode`) use targetOrigin "*": the sandboxed frame's
 *     origin is null, so no named origin can address it, and the message
 *     carries nothing secret.
 *
 *  3. THE CHAT. A `BuilderPreview` session on the `artifact-companion`
 *     profile with `profile_context = {artifact_id: <ref as given>,
 *     version}` — the ref exactly as the URL carried it (the share id from
 *     the reader menu), so a rotated link cuts the companion off like it
 *     does "Discuss in Agnes". No `agent_slug`: the pinned agent, if any, is
 *     applied server-side. Assistant Markdown is rendered by
 *     `AgnesIssueMarkdown.render` — an AST built with createElement, no HTML
 *     string anywhere — and the page's own CSP (`img-src 'self' data:`)
 *     keeps a remote image out of the transcript even so. Links show their
 *     full URL beside their label: a link the model writes can carry data if
 *     the reader clicks it, so the reader sees where it goes.
 *
 * Continuing a conversation: on load the page asks
 * `GET /api/chat/sessions?profile=artifact-companion&subject=<ref>` for the
 * reader's live companion session on this artifact and adopts it — with its
 * transcript — ONLY when the row says which version it is bound to
 * (`profile_context.version`, the one thing of the binding the listing
 * projects) and that is this page's version; a companion session is pinned
 * to one version and switching version starts a new one. A restored user
 * row that carries a server-grounded selection block (the persisted text
 * is that block ahead of the question) is shown as the chip it was sent
 * with, not as the raw block.
 *
 * "Open in full chat" (`POST /api/chat/sessions/{id}/open-in-full-chat`)
 * copies this conversation, whole, into a NEW full-policy session and
 * navigates there in the SAME tab; this companion session is left as it is.
 * ===================================================================== */

(function () {
  "use strict";

  var page = document.getElementById("ask-page");
  if (!page || !window.BuilderPreview || !window.AgnesIssueMarkdown) return;

  function $(id) { return document.getElementById(id); }

  var artifactId = page.dataset.artifactId || "";
  var ref = page.dataset.ref || "";
  var version = Number(page.dataset.version);
  var readerUrl = page.dataset.readerUrl || "";
  var readerOrigin = page.dataset.readerOrigin || "";
  var brand = page.dataset.brand || "Agnes";

  var frame = $("ask-frame");
  var frameStatus = $("ask-frame-status");
  var transcript = $("ask-transcript");
  var errorBox = $("ask-error");
  var chip = $("ask-selection");
  var chipText = $("ask-selection-text");
  var chipClear = $("ask-selection-clear");
  var form = $("ask-form");
  var composer = $("ask-composer");
  var sendBtn = $("ask-send");
  var modeBox = $("ask-mode");
  var openFullSlot = $("ask-open-full");
  var openFullBtn = $("ask-open-full-btn");

  /* The same caps the helper applies (ask-helper.js) and the server verifies
     against; a message over them is dropped, never trimmed — a forged
     message that ignores the contract gets nothing staged. */
  var MAX_EXACT = 2000;
  var MAX_CONTEXT = 64;

  var mode = "off";
  var staged = null;
  /* The selection each sent turn carried, by its index in the transcript —
     kept beside `preview.state` (which is the service's to write). */
  var quotes = {};
  /* Rows adopted from an earlier session on this artifact and version —
     rendered ahead of `preview.state.msgs`, which is the service's to
     write, never this page's. */
  var restored = [];

  function setStatus(text) {
    if (!frameStatus) return;
    frameStatus.textContent = text || "";
    frameStatus.hidden = !text;
  }

  function postJSON(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body),
    });
  }

  /* ---- 1. the frame ------------------------------------------------- */

  function refused() {
    /* The reader host (or the mint) says chat is off for this artifact now:
       the page was rendered before an Editor turned it off. Same refusal
       the route renders, in place. */
    var layout = page.querySelector(".ask-layout");
    var toolbar = page.querySelector(".ask-toolbar");
    if (layout) layout.hidden = true;
    if (toolbar) toolbar.hidden = true;
    var note = document.createElement("div");
    note.className = "empty-state ask-refusal";
    var p = document.createElement("p");
    p.textContent = "Ask " + brand + " was turned off for this artifact.";
    var back = document.createElement("a");
    back.className = "btn btn-secondary";
    back.href = "/artifacts/" + encodeURIComponent(artifactId);
    back.textContent = "Back to the artifact";
    note.appendChild(p);
    note.appendChild(back);
    page.appendChild(note);
    if (preview) preview.close();
  }

  async function loadFrame() {
    if (!frame) return;
    if (!readerUrl) {
      setStatus("This instance has no reader host configured, so the document cannot be shown here.");
      return;
    }
    setStatus("Opening the document…");
    var res;
    try {
      /* Minted by the ref this page was opened with — a public link's
         share id opens the mint exactly as it opened the page, and a
         rotated link cuts both off together. */
      res = await postJSON("/api/artifacts/" + encodeURIComponent(ref) + "/embed-codes",
        { versions: [version], purpose: "ask" });
    } catch (_) {
      setStatus("Could not reach " + brand + " to open the document. Reload to try again.");
      return;
    }
    if (res.status === 409) {
      // artifact_chat_disabled — the one 409 this mint answers.
      refused();
      return;
    }
    if (!res.ok) {
      setStatus(res.status === 404 || res.status === 403
        ? "The document could not be opened here with your access. Open it on the reader host instead."
        : "The document could not be opened (HTTP " + res.status + "). Reload to try again.");
      return;
    }
    var body = null;
    try { body = await res.json(); } catch (_) { body = null; }
    var code = body && body.codes && body.codes[String(version)];
    if (!code) {
      setStatus("The document could not be opened. Reload to try again.");
      return;
    }
    setStatus("");
    /* The same shape artifacts.js builds for the compare modal, plus
       `ask=1`, which the reader host honours only for a code minted for
       purpose "ask". */
    frame.setAttribute("src", readerUrl + "/v/" + encodeURIComponent(String(version)) +
      "/embed?c=" + encodeURIComponent(code) + "&ask=1");
  }

  /* ---- 2. the selection -------------------------------------------- */

  function sendMode() {
    if (!frame || !frame.contentWindow) return;
    /* "*" on purpose: the sandboxed frame's origin is null and nothing else
       can address it; the message carries only the mode. */
    frame.contentWindow.postMessage({ type: "ask-mode", mode: mode }, "*");
  }

  function readSelection(data) {
    if (typeof data.exact !== "string") return null;
    var exact = data.exact;
    if (!exact.replace(/\s+/g, "") || exact.length > MAX_EXACT) return null;
    var prefix = typeof data.prefix === "string" ? data.prefix : "";
    var suffix = typeof data.suffix === "string" ? data.suffix : "";
    if (prefix.length > MAX_CONTEXT || suffix.length > MAX_CONTEXT) return null;
    return { exact: exact, prefix: prefix, suffix: suffix };
  }

  function stage(selection) {
    staged = selection;
    if (!chip || !chipText) return;
    chipText.textContent = selection.exact;
    chip.hidden = false;
  }

  function clearStaged() {
    staged = null;
    if (chip) chip.hidden = true;
    if (chipText) chipText.textContent = "";
  }

  window.addEventListener("message", function (event) {
    if (!frame || event.source !== frame.contentWindow) return;
    if (event.origin !== "null" && event.origin !== readerOrigin) return;
    var data = event.data;
    if (!data || typeof data !== "object") return;
    if (data.type === "agnes-artifact-embed-gate") {
      // A spent or refused code, or a reader host that does not know this
      // browser: say so rather than leave an empty frame.
      setStatus(data.reason === "password"
        ? "This artifact is password-protected. Open it once on the reader host to unlock it, then reload this page."
        : "Open the artifact once on the reader host to sign in there, then reload this page.");
      return;
    }
    if (data.type === "ask-ready") {
      sendMode();
      return;
    }
    if (data.type === "ask-select") {
      var selection = readSelection(data);
      if (selection) stage(selection);
    }
  });

  if (modeBox) {
    modeBox.addEventListener("change", function (e) {
      var t = e.target;
      if (!t || t.name !== "ask-mode") return;
      mode = t.value === "text" ? "text" : "off";
      sendMode();
    });
  }
  if (chipClear) chipClear.addEventListener("click", clearStaged);

  /* ---- 3. the chat ------------------------------------------------- */

  var preview = window.BuilderPreview({
    label: "ask",
    noun: "The companion",
    resolveSlug: function () { return ""; },
    sessionExtras: function () {
      return {
        profile: "artifact-companion",
        profile_context: { artifact_id: ref, version: version },
      };
    },
    sessionKey: function () { return ref + "|" + version; },
    onUpdate: render,
  });

  function revealLinks(root) {
    /* A link shows where it goes. `AgnesIssueMarkdown` already refuses
       unsafe schemes; this adds the destination as text when the label
       hides it. */
    var links = root.querySelectorAll("a[href]");
    Array.prototype.forEach.call(links, function (a) {
      var href = a.getAttribute("href") || "";
      if (!href || a.textContent.trim() === href) return;
      a.appendChild(document.createTextNode(" (" + href + ")"));
    });
  }

  function bubble(m, index) {
    var row = document.createElement("div");
    row.className = "ask-msg" + (m.role === "user" ? " ask-msg--me" : "") + (m.busy ? " ask-msg--busy" : "");
    if (m.role !== "user") {
      var dot = document.createElement("span");
      dot.className = "ask-msg__dot";
      dot.setAttribute("aria-hidden", "true");
      row.appendChild(dot);
    }
    var text = document.createElement("div");
    text.className = "ask-msg__text";
    if (m.role === "user") {
      var quote = m.selection || quotes[index];
      if (quote && quote.exact) {
        var q = document.createElement("span");
        q.className = "ask-msg__quote";
        q.textContent = quote.exact;
        text.appendChild(q);
      }
      text.appendChild(document.createTextNode(m.text || ""));
    } else if (m.busy) {
      text.textContent = m.text || "";
    } else {
      text.appendChild(window.AgnesIssueMarkdown.render(m.text || ""));
      revealLinks(text);
    }
    row.appendChild(text);
    return row;
  }

  function button(label, cls, onClick) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn-sm " + cls;
    b.textContent = label;
    b.addEventListener("click", onClick);
    return b;
  }

  function questionCard(frame_) {
    var card = document.createElement("div");
    card.className = "ask-card";
    card.setAttribute("role", "group");
    card.setAttribute("aria-label", "The companion has a question");
    var picked = {};
    (frame_.questions || []).forEach(function (q) {
      var head = document.createElement("div");
      head.className = "ask-card__head";
      head.textContent = String(q.question || "");
      card.appendChild(head);
      (q.options || []).forEach(function (o) {
        var label = String(o.label || "");
        var opt = button(label, "btn-secondary ask-card__opt", function () {
          picked[q.question] = label;
          Array.prototype.forEach.call(card.querySelectorAll(".ask-card__opt"), function (b) {
            b.classList.toggle("is-on", b.textContent === label && b.parentNode === card);
          });
        });
        card.appendChild(opt);
      });
    });
    var acts = document.createElement("div");
    acts.className = "ask-card__acts";
    acts.appendChild(button("Answer", "btn-primary", function () {
      preview.answerQuestion(frame_.request_id, { answers: picked });
    }));
    acts.appendChild(button("Skip", "btn-secondary", function () {
      preview.answerQuestion(frame_.request_id, { dismissed: true });
    }));
    card.appendChild(acts);
    return card;
  }

  function approvalCard(frame_) {
    /* The companion is read-only by its persona; a write it still proposes
       goes through this card, one decision at a time — no standing
       approvals from here. */
    var card = document.createElement("div");
    card.className = "ask-card";
    card.setAttribute("role", "group");
    card.setAttribute("aria-label", "Approval needed");
    var head = document.createElement("div");
    head.className = "ask-card__head";
    head.textContent = "Allow " + String(frame_.tool || "this tool") + "?";
    card.appendChild(head);
    if (frame_.command) {
      var cmd = document.createElement("pre");
      cmd.className = "ask-card__cmd";
      cmd.textContent = String(frame_.command);
      card.appendChild(cmd);
    }
    if (frame_.reason) {
      var why = document.createElement("div");
      why.textContent = String(frame_.reason);
      card.appendChild(why);
    }
    var acts = document.createElement("div");
    acts.className = "ask-card__acts";
    acts.appendChild(button("Allow once", "btn-primary", function () { preview.decideApproval(frame_.request_id, "allow"); }));
    acts.appendChild(button("Deny", "btn-secondary", function () { preview.decideApproval(frame_.request_id, "deny"); }));
    card.appendChild(acts);
    return card;
  }

  /* ---- open in full chat ------------------------------------------- */

  function openInFullChat() {
    var session = preview.state.session;
    if (!session || !session.id || preview.state.busy) return;
    if (openFullBtn) openFullBtn.disabled = true;
    postJSON("/api/chat/sessions/" + encodeURIComponent(session.id) + "/open-in-full-chat", {})
      .then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (body) {
          if (res.ok && body && body.url) {
            /* Same tab, like every door out of the reader host. */
            window.location.assign(body.url);
            return;
          }
          var detail = body && body.detail;
          var code = (detail && (detail.error || detail.kind)) || body.error || ("HTTP " + res.status);
          if (errorBox) {
            errorBox.textContent = code === "artifact_chat_disabled" || code === "artifact_not_found"
              ? "This conversation is closed — you no longer have access, or chat was turned off."
              : "Could not open this conversation in full chat (" + code + ").";
            errorBox.hidden = false;
          }
          if (openFullBtn) openFullBtn.disabled = false;
        });
      }, function () {
        if (errorBox) {
          errorBox.textContent = "Could not reach " + brand + " to open the full chat. Try again.";
          errorBox.hidden = false;
        }
        if (openFullBtn) openFullBtn.disabled = false;
      });
  }

  if (openFullBtn) openFullBtn.addEventListener("click", openInFullChat);

  /* The server's grounded selection block, as persisted ahead of the
     reader's question (app/chat/artifact_selection.py): a lead line, the
     nonce-fenced quote, a blank line, the question. Parsed only to show a
     restored row the way it was sent; a row that is not shaped like that
     is shown as it is. */
  var BLOCK_LEAD = "Selection from the document";
  var FENCE_BEGIN = "<<<UNTRUSTED_ARTIFACT_CONTENT ";
  var FENCE_END = "<<<END_UNTRUSTED_ARTIFACT_CONTENT ";

  function splitGrounded(text) {
    if (typeof text !== "string" || text.indexOf(BLOCK_LEAD) !== 0) return null;
    var open = text.indexOf("\n" + FENCE_BEGIN);
    if (open < 0) return null;
    var nonceStart = open + 1 + FENCE_BEGIN.length;
    var nonceEnd = text.indexOf(">>>", nonceStart);
    if (nonceEnd < 0) return null;
    var nonce = text.slice(nonceStart, nonceEnd);
    var closeLine = "\n" + FENCE_END + nonce + ">>>";
    var close = text.indexOf(closeLine, nonceEnd);
    if (close < 0) return null;
    var inner = text.slice(nonceEnd + 3 + 1, close);
    var q = inner.indexOf("quote: ");
    if (q !== 0 && inner.indexOf("\nquote: ") < 0) return null;
    var quoteStart = q === 0 ? 7 : inner.indexOf("\nquote: ") + 8;
    var afterAt = inner.indexOf("\nafter: ", quoteStart);
    var quote = afterAt >= 0 ? inner.slice(quoteStart, afterAt) : inner.slice(quoteStart);
    var question = text.slice(close + closeLine.length).replace(/^\n+/, "");
    return { quote: quote, question: question };
  }

  function render() {
    var st = preview.state;
    if (!transcript) return;
    var atBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 40;
    transcript.replaceChildren();
    if (!restored.length && !st.msgs.length && !st.stream && !st.busy) {
      var empty = document.createElement("p");
      empty.className = "ask-empty";
      empty.textContent = "Ask about what you see. Turn on Select: Text, highlight a passage in the document, and it rides along with your next question.";
      transcript.appendChild(empty);
    }
    restored.concat(st.msgs).forEach(function (m, i) { transcript.appendChild(bubble(m, i)); });
    if (st.busy && !st.question && !st.approval) {
      transcript.appendChild(bubble({ role: "assistant", text: st.stream || "Thinking…", busy: true }));
    }
    if (st.question) transcript.appendChild(questionCard(st.question));
    if (st.approval) transcript.appendChild(approvalCard(st.approval));
    if (errorBox) {
      errorBox.textContent = st.err || "";
      errorBox.hidden = !st.err;
    }
    if (sendBtn) sendBtn.disabled = !!st.busy;
    if (composer) composer.disabled = !!st.busy;
    /* Offered once there is a conversation to carry over. */
    if (openFullSlot) openFullSlot.hidden = !(st.session && st.session.id);
    if (openFullBtn) openFullBtn.disabled = !!st.busy;
    if (atBottom) transcript.scrollTop = transcript.scrollHeight;
  }

  if (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var text = composer ? composer.value.trim() : "";
      if (!text || preview.state.busy) return;
      var sel = staged;
      preview.send(text, staged ? { selection: staged } : undefined).then(function (ok) {
        if (!ok) return;
        quotes[restored.length + preview.state.msgs.length - 1] = sel;
        clearStaged();
        render();
      }, function () { /* the pane state already says what happened */ });
      if (composer) composer.value = "";
    });
  }
  if (composer) {
    composer.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (form) form.requestSubmit();
      }
    });
  }

  /* ---- continue the conversation ----------------------------------- */

  function fetchMessages(sid) {
    return fetch("/api/chat/sessions/" + encodeURIComponent(sid) + "/messages", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; });
  }

  function restore() {
    return fetch("/api/chat/sessions?profile=artifact-companion&subject=" + encodeURIComponent(ref),
      { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : []; })
      .then(function (rows) {
        if (!Array.isArray(rows) || !rows.length) return null;
        var row = rows[0];
        var ctx = row && row.profile_context;
        if (!row || !row.id || !ctx || Number(ctx.version) !== version) return null;
        return fetchMessages(row.id).then(function (msgs) {
          if (!Array.isArray(msgs) || preview.state.msgs.length) return;
          var rows_ = [];
          msgs.forEach(function (m) {
            var text = String((m && m.content) || "");
            if (!text || (m.role !== "user" && m.role !== "assistant")) return;
            var grounded = m.role === "user" ? splitGrounded(text) : null;
            if (grounded) {
              rows_.push({ role: "user", text: grounded.question, selection: { exact: grounded.quote } });
            } else {
              rows_.push({ role: m.role, text: text });
            }
          });
          restored = rows_;
          preview.adopt({ id: row.id });
          render();
        });
      })
      .catch(function (err) { console.warn("ask: could not restore the conversation", err); });
  }

  render();
  loadFrame();
  restore();
})();
