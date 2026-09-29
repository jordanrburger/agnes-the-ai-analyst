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
 *     shared panel module (`artifact_selection_panel.js` — the same object
 *     the unified chat pane uses) gates it by THIS page's mode (Off / Text /
 *     Pick / Region), checks the shape and re-caps every field (the helper
 *     caps too; a forged message need not). A selection is only STAGED as
 *     a text-only chip (`textContent`, never markup — an excerpt, the bound
 *     query, the chart hit); nothing is sent, run or charged until the
 *     reader presses Send in this trusted panel. Parent → frame messages
 *     (`ask-mode`) use targetOrigin "*": the sandboxed frame's origin is
 *     null, so no named origin can address it, and the message carries
 *     nothing secret.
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
  if (!page || !window.BuilderPreview || !window.AgnesIssueMarkdown || !window.GroundedSelection || !window.ArtifactSelectionPanel) return;

  function $(id) { return document.getElementById(id); }

  var artifactId = page.dataset.artifactId || "";
  var ref = page.dataset.ref || "";
  var version = Number(page.dataset.version);
  var readerUrl = page.dataset.readerUrl || "";
  var readerOrigin = page.dataset.readerOrigin || "";
  var brand = page.dataset.brand || "Agnes";
  /* The way back the server chose for THIS reader: the detail page for a
     reader with access of their own, the reader host for one admitted only
     through the public link (the detail page answers them 404). */
  var backUrl = page.dataset.backUrl || ("/artifacts/" + encodeURIComponent(artifactId));

  var frame = $("ask-frame");
  var frameStatus = $("ask-frame-status");
  var transcript = $("ask-transcript");
  var errorBox = $("ask-error");
  var chip = $("ask-selection");
  var chipLabel = $("ask-selection-label");
  var chipText = $("ask-selection-text");
  var chipMore = $("ask-selection-more");
  var chipFull = $("ask-selection-full");
  var chipClear = $("ask-selection-clear");
  var form = $("ask-form");
  var composer = $("ask-composer");
  var sendBtn = $("ask-send");
  var modeBox = $("ask-mode");
  var openFullSlot = $("ask-open-full");
  var openFullBtn = $("ask-open-full-btn");
  var newConversationBtn = $("ask-new-conversation");

  /* Suggested questions (issue #2983): the Editor's chips, from the JSON
     on #ask-page, shown above the composer only while the conversation is
     empty (see render). A click PUTS the question into the composer and
     focuses it, caret at the end — never sends: the reader sees and edits
     it before it costs a turn, and presses Send themselves (the same rule
     the web chat's `fillComposer` states). The chips stay until the
     conversation has a message, so another one can be picked instead. */
  var suggestedBox = $("ask-suggested");
  var suggested = [];
  try { suggested = JSON.parse(page.dataset.suggestedQuestions || "[]"); } catch (_) { suggested = []; }
  if (!Array.isArray(suggested)) suggested = [];
  function pickSuggested(text) {
    if (!composer || preview.state.busy) return;
    composer.value = text;
    composer.focus();
    try { composer.setSelectionRange(text.length, text.length); } catch (_) { /* focus is enough */ }
  }
  function syncSuggested(conversationEmpty) {
    if (!suggestedBox || !window.suggestedQuestionChips) return;
    if (conversationEmpty && suggested.length) window.suggestedQuestionChips.render(suggestedBox, suggested, pickSuggested);
    else window.suggestedQuestionChips.clear(suggestedBox);
  }

  /* Mode, validation, the staged selection and its chip description live
     in the shared panel module (the caps it applies are the helper's and
     the server's; a message over them is dropped, never trimmed). Text by
     default: highlighting stages a chip at once (visible and removable
     before Send, verified by the server); Off is the toggle, and while it
     is on every selection the frame posts is ignored. Staging is gated on
     a real gesture through `userActivationState` below. */
  var panel = window.ArtifactSelectionPanel.create({ mode: "text", readerActing: function () { return userActivationState(); } });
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
    back.href = backUrl;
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
    frame.contentWindow.postMessage({ type: "ask-mode", mode: panel.mode() }, "*");
  }

  /* The chip: the panel's description of what is staged, as `textContent`
     only. What rides with the question is on screen before Send — the
     bound query names, the chart hit, and the FULL text behind "Show all"
     when the excerpt cut it. */
  var chipExpanded = false;

  function renderChip() {
    var staged = panel.staged();
    if (!chip || !chipText) return;
    var d = panel.describe();
    chipText.textContent = staged ? d.text : "";
    if (chipLabel) chipLabel.textContent = staged ? d.label : "";
    var cut = !!staged && d.full.length > 0 && d.text.indexOf(d.full) !== 0;
    if (chipMore) {
      chipMore.hidden = !cut;
      chipMore.textContent = chipExpanded ? "Show less" : "Show all";
      chipMore.setAttribute("aria-expanded", chipExpanded && cut ? "true" : "false");
    }
    if (chipFull) {
      chipFull.textContent = cut ? d.full : "";
      chipFull.hidden = !(cut && chipExpanded);
    }
    chip.hidden = !staged;
  }

  if (chipMore) {
    chipMore.addEventListener("click", function () {
      chipExpanded = !chipExpanded;
      renderChip();
    });
  }

  /* true / false when the browser reports user activation; null when it
     cannot (no `navigator.userActivation`). */
  function userActivationState() {
    var nav = typeof navigator !== "undefined" ? navigator : null;
    if (!nav || !nav.userActivation || typeof nav.userActivation.isActive !== "boolean") return null;
    return nav.userActivation.isActive;
  }

  function stage(selection) {
    panel.stage(selection);
    renderChip();
  }

  function clearStaged() {
    panel.clear();
    chipExpanded = false;
    renderChip();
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
    if (data.type === "ask-select" || data.type === "ask-pick" || data.type === "ask-region" || data.type === "ask-capture-start") {
      /* The mode check inside the frame runs in author-controlled code: a
         document that posts a selection on its own must not stage anything
         while the reader's mode does not ask for that kind. The panel's
         mode — this page's — decides, then validates the shape and caps,
         and — with Text the default, the frame could post one at any
         moment and swap the chip right before Send — stages only on a real
         gesture (`userActivationState`: Chrome 72+, Firefox 120+, Safari
         16.4+; activation in the child frame propagates to this page.
         Where unsupported, the first selection stages and a later one
         never replaces it without the reader clearing the chip first). */
      if (panel.accept(data)) renderChip();
    }
  });

  if (modeBox) {
    modeBox.addEventListener("change", function (e) {
      var t = e.target;
      if (!t || t.name !== "ask-mode") return;
      panel.setMode(t.value);
      sendMode();
    });
  }
  if (chipClear) chipClear.addEventListener("click", clearStaged);

  /* ---- 3. the chat ------------------------------------------------- */

  var preview = window.BuilderPreview({
    label: "ask",
    noun: "The companion",
    resolveSlug: function () { return ""; },
    /* resolveSlug has nothing to do here; the label shows for a tick. */
    resolveLabel: "Opening the conversation…",
    /* The submit handler below keeps the draft and the staged chip in place
       until the turn is on the socket and restores both itself when the send
       rejects, so a message the service hands back is already where the
       reader left it. */
    onHandBack: function () {},
    sessionExtras: function () {
      return {
        profile: "artifact-companion",
        profile_context: { artifact_id: ref, version: version },
      };
    },
    sessionKey: function () { return ref + "|" + version; },
    onUpdate: render,
    /* A send the server refused BEFORE persisting it (a sender limit, a
       refused attachment): the service has already taken the bubble back;
       the question returns to the composer and the quote it carried is
       staged again, exactly as a send that could not start a session
       leaves them. Found live after a reload that adopted the session —
       the composer was cleared with nothing to show for it. */
    onRefused: function (text, extra) {
      if (composer && !composer.value.trim()) composer.value = text || "";
      var sel = extra && extra.selection;
      /* The payload as it was sent: a text selection in the phase-2 shape,
         a pick/region with its kind — back into the panel's staged shape. */
      if (sel && !panel.staged()) {
        stage(sel.kind ? sel : { kind: "text", exact: sel.exact, prefix: sel.prefix || "", suffix: sel.suffix || "" });
      }
    },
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

  /* ---- provenance (#2983) ------------------------------------------ */

  /* The answer without its wire-format trailers. The workspace prompt asks
     the agent to end an answer with fenced ```sources / ```next_actions
     blocks; /chat lifts both into chrome. This pane drew them as code
     blocks. Same linear scan as chat.js's stripSourcesFence: the body is
     found with indexOf, and an unterminated opener is not a block. */
  var TRAILER_OPEN = /```(?:sources|next_actions)[ \t]*\r?\n/i;
  function stripTrailers(markdown) {
    var out = markdown || "";
    for (;;) {
      var open = TRAILER_OPEN.exec(out);
      if (!open) break;
      var bodyStart = open.index + open[0].length;
      var close = out.indexOf("```", bodyStart);
      if (close === -1) break;
      out = out.slice(0, open.index) + out.slice(close + 3);
    }
    return out.trimEnd();
  }

  /* A reader-host link the server built, or "" — http(s) only. */
  function artifactHref(url) {
    return typeof url === "string" && /^https?:\/\//.test(url) ? url : "";
  }

  /* The artifact claims of one answer — SERVER-derived from the turn's own
     artifact_read / artifact_query calls (app/chat/artifact_sources.py),
     never from the model's text. */
  function artifactClaims(sources) {
    var claims = sources && Array.isArray(sources.claims) ? sources.claims : [];
    return claims.filter(function (c) { return c && c.kind === "artifact"; });
  }

  function artifactName(c) {
    var title = typeof c.title === "string" ? c.title.trim() : "";
    return title || c.ref || "Untitled artifact";
  }

  function asOf(iso) {
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }

  /* "Sources: <title> v2 · query · data as of …" under an answer. Titles are
     author text: textContent only. */
  function sourcesLine(claims) {
    var line = document.createElement("div");
    line.className = "ask-msg__sources";
    var label = document.createElement("span");
    label.className = "ask-msg__sources-label";
    label.textContent = "Sources:";
    line.appendChild(label);
    claims.forEach(function (c) {
      var chip = document.createElement("span");
      chip.className = "ask-msg__source";
      var href = artifactHref(c.url);
      var name = document.createElement(href ? "a" : "span");
      name.className = "ask-msg__source-title";
      if (href) { name.href = href; name.target = "_blank"; name.rel = "noopener"; }
      name.textContent = artifactName(c);
      chip.appendChild(name);
      var bits = [];
      if (typeof c.version === "number") bits.push("v" + c.version);
      if (typeof c.query === "string" && c.query) bits.push(c.query);
      if (typeof c.refreshed_at === "string" && c.refreshed_at) bits.push("data as of " + asOf(c.refreshed_at));
      if (bits.length) {
        var meta = document.createElement("span");
        meta.className = "ask-msg__source-meta";
        meta.textContent = " " + bits.join(" · ");
        chip.appendChild(meta);
      }
      line.appendChild(chip);
    });
    return line;
  }

  /* The safety net for the answer text: a bare artifact id in inline code
     that IS one of this answer's artifact sources becomes a link carrying
     the title. Only those ids — no guessing — and never inside a code
     block. */
  function linkArtifactIds(root, claims) {
    if (!claims.length) return;
    /* A Map, never a plain object: inline code reading `constructor` or
       `__proto__` would otherwise resolve to a prototype member and turn
       into an "Untitled artifact" link on every answer. */
    var byId = new Map();
    claims.forEach(function (c) {
      if (!artifactHref(c.url)) return;
      if (c.ref) byId.set(c.ref, c);
      if (typeof c.share_id === "string" && c.share_id) byId.set(c.share_id, c);
    });
    if (!byId.size) return;
    var codes = root.querySelectorAll("code");
    Array.prototype.forEach.call(codes, function (code) {
      if (code.closest && code.closest("pre, a")) return;
      var claim = byId.get((code.textContent || "").trim());
      if (!claim) return;
      var a = document.createElement("a");
      a.className = "ask-msg__artifact-ref";
      a.href = artifactHref(claim.url);
      a.target = "_blank";
      a.rel = "noopener";
      a.textContent = artifactName(claim);
      if (code.replaceWith) code.replaceWith(a);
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
      if (Array.isArray(m.artifacts) && m.artifacts.length) {
        /* Text-only chips: the title is the author's. */
        var chips = document.createElement("span");
        chips.className = "ask-msg__artifacts";
        m.artifacts.forEach(function (a) {
          var chip = document.createElement("span");
          chip.className = "ask-msg__artifact";
          var title = (a.title || "").trim() || ("Artifact " + a.ref);
          chip.textContent = Number.isInteger(a.version) ? title + " \u00b7 v" + a.version : title;
          chips.appendChild(chip);
        });
        text.appendChild(chips);
      }
      var quote = m.selection || quotes[index];
      /* A restored row carries `{exact}` (the block's quote); a row sent
         from this page carries the staged selection of whichever kind. */
      var quoteText = quote ? (quote.exact || window.ArtifactSelectionPanel.describe(quote).text) : "";
      if (quoteText) {
        var q = document.createElement("span");
        q.className = "ask-msg__quote";
        q.textContent = quoteText;
        text.appendChild(q);
      }
      text.appendChild(document.createTextNode(m.text || ""));
    } else if (m.busy || m.note) {
      text.textContent = m.text || "";
    } else {
      var claims = artifactClaims(m.sources);
      text.appendChild(window.AgnesIssueMarkdown.render(stripTrailers(m.text || "")));
      linkArtifactIds(text, claims);
      revealLinks(text);
      if (claims.length) text.appendChild(sourcesLine(claims));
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
    /* Per-question selection state: a Set of labels, so a `multiSelect`
       question keeps every picked option and a single-select one replaces
       it. Serialised like /chat does — comma-joined, the AskUserQuestion
       output contract ("multi-select answers are comma-separated"). */
    var picked = [];
    (frame_.questions || []).forEach(function (q, qi) {
      var multi = !!(q && q.multiSelect);
      var chosen = {};
      picked.push({ question: String((q && q.question) || ""), chosen: chosen });
      var head = document.createElement("div");
      head.className = "ask-card__head";
      head.textContent = String((q && q.question) || "") + (multi ? " (select all that apply)" : "");
      card.appendChild(head);
      var group = document.createElement("div");
      group.className = "ask-card__opts";
      group.setAttribute("data-question", String(qi));
      ((q && q.options) || []).forEach(function (o) {
        var label = String((o && o.label) || "");
        if (!label) return;
        var opt = button(label, "btn-secondary ask-card__opt", function () {
          if (multi) {
            if (chosen[label]) delete chosen[label]; else chosen[label] = true;
          } else {
            var was = !!chosen[label];
            Object.keys(chosen).forEach(function (k) { delete chosen[k]; });
            if (!was) chosen[label] = true;
          }
          Array.prototype.forEach.call(group.querySelectorAll(".ask-card__opt"), function (b) {
            b.classList.toggle("is-on", !!chosen[b.textContent]);
            b.setAttribute("aria-pressed", chosen[b.textContent] ? "true" : "false");
          });
        });
        opt.setAttribute("aria-pressed", "false");
        group.appendChild(opt);
      });
      card.appendChild(group);
    });
    function answers() {
      var out = {};
      picked.forEach(function (entry) {
        var labels = Object.keys(entry.chosen);
        if (labels.length) out[entry.question] = labels.join(", ");
      });
      return out;
    }
    var acts = document.createElement("div");
    acts.className = "ask-card__acts";
    acts.appendChild(button("Answer", "btn-primary", function () {
      preview.answerQuestion(frame_.request_id, { answers: answers() });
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
    /* An artifact write carries a server-resolved `preview` (#2983): the
       same readable block /chat draws (components/approval_preview.js),
       the body through the page's AST-based Markdown renderer, the raw
       arguments behind a disclosure. Anything else keeps the plain card. */
    var previewApi = window.ArtifactApprovalPreview;
    /* `preview` (module scope) is the BuilderPreview controller the buttons
       below decide through — the frame's payload gets its own name. */
    var writePreview = previewApi && frame_.preview && typeof frame_.preview === "object" && frame_.preview.kind
      ? frame_.preview : null;
    head.textContent = writePreview
      ? "Allow: " + previewApi.headline(writePreview) + "?"
      : "Allow " + String(frame_.tool || "this tool") + "?";
    card.appendChild(head);
    if (writePreview) {
      card.appendChild(previewApi.render(writePreview, {
        classPrefix: "ask-preview",
        brand: window.AGNES_BRAND_SHORT,
        renderMarkdownNode: window.AgnesIssueMarkdown ? window.AgnesIssueMarkdown.render : null,
      }));
    }
    if (frame_.command) {
      var cmd = document.createElement("pre");
      cmd.className = "ask-card__cmd";
      cmd.textContent = String(frame_.command);
      if (writePreview) {
        var details = document.createElement("details");
        details.className = "ask-card__details";
        var summary = document.createElement("summary");
        summary.textContent = "Technical details";
        details.appendChild(summary);
        details.appendChild(cmd);
        card.appendChild(details);
      } else {
        card.appendChild(cmd);
      }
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

  /* A known refusal reads as a sentence the reader can act on; the raw
     kind in parentheses is kept only for one nothing here recognises
     (found live: "Could not open this conversation in full chat
     (concurrency_cap)."). The server releases the companion's own runner
     before creating the full chat, so the cap here is other conversations'. */
  function openInFullChatCopy(code) {
    if (code === "artifact_chat_disabled" || code === "artifact_not_found") {
      return "This conversation is closed — you no longer have access, or chat was turned off.";
    }
    if (code === "concurrency_cap") {
      return "You have too many conversations running at once. Close one (or wait a minute) and try again.";
    }
    if (code === "companion_busy") {
      return "An answer is still being written — wait for it to finish, then try again.";
    }
    if (code === "copy_failed") {
      return "The conversation could not be copied. Try again in a moment.";
    }
    return "Could not open this conversation in full chat (" + code + ").";
  }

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
            errorBox.textContent = openInFullChatCopy(code);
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
  if (newConversationBtn) {
    newConversationBtn.addEventListener("click", function () {
      if (preview.state.busy || !(preview.state.session && preview.state.session.id)) return;
      startOver();
    });
  }

  /* The server's grounded selection block, as persisted ahead of the
     reader's question (app/chat/artifact_selection.py), parsed by the one
     shared parser (grounded_selection.js — the full chat uses the same) so a
     restored row shows the way it was sent; a row not shaped like that is
     shown as it is. */
  var splitGrounded = window.GroundedSelection.split;
  /* A companion row can also carry the "Attached artifacts" block (a
     companion conversation is listed in /chat, where "+ → Artifact"
     attaches to it): split first, then the grounded quote inside it, as
     chat.js does — chips and the question, never the block. */
  var splitAttached = window.GroundedSelection.splitAttached;

  function restoredUserRow(text) {
    var attached = splitAttached ? splitAttached(text) : null;
    var rest = attached ? attached.question : text;
    var grounded = splitGrounded(rest);
    var row = { role: "user", text: grounded ? grounded.question : rest };
    if (grounded) row.selection = { exact: grounded.quote };
    if (attached) row.artifacts = attached.artifacts;
    return row;
  }

  /* ---- a conversation the server has closed --------------------------- */

  /* A companion's binding can stop validating while the page is open or
     between two visits (the pin was changed or cleared, chat was turned off,
     the version withdrawn): the server refuses every further turn with
     `companion_access`, and a page that kept adopting that session on every
     reload was trapped. The way out is a NEW companion session — the next
     send creates one, bound to whatever is pinned now — so the refusal
     offers exactly that. */
  function companionClosed(st) {
    return !!st.err && /companion_access/.test(String(st.errKind || ""));
  }

  /* Drop the adoption: the old session stays as it is server-side (neither
     archived nor deleted — a reload finds it again until the new one has a
     message), and the next Send creates a fresh companion bound to whatever
     is pinned now. Shared by the refusal's "Start a new conversation" and
     the toolbar's "New conversation". */
  function startOver() {
    preview.reset();
    restored = [];
    quotes = {};
    render();
  }

  /* One row that cannot be drawn must not blank the page: `render()`
     empties the transcript before redrawing it, and a renderer throwing on
     one row used to leave nothing on screen — no rows, no error box, the
     controls never repainted, which reads exactly like "nothing happened".
     The bad row falls back to its plain text. */
  function safeBubble(m, i) {
    try {
      return bubble(m, i);
    } catch (e) {
      console.error("ask: could not render a message", e);
      return bubble({ role: m.role, text: String(m.text || ""), note: true });
    }
  }

  function render() {
    var st = preview.state;
    if (!transcript) return;
    var atBottom = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 40;
    transcript.replaceChildren();
    var conversationEmpty = !restored.length && !st.msgs.length && !st.stream && !st.busy;
    syncSuggested(conversationEmpty);
    if (conversationEmpty) {
      var empty = document.createElement("p");
      empty.className = "ask-empty";
      empty.textContent = "Ask about what you see. Highlight a passage in the document and it rides along with your next question; Select: Pick clicks an element or a chart, Region drags a box around part of the document, Off turns staging off.";
      transcript.appendChild(empty);
    }
    restored.concat(st.msgs).forEach(function (m, i) { transcript.appendChild(safeBubble(m, i)); });
    if (st.busy && !st.question && !st.approval) {
      transcript.appendChild(safeBubble({ role: "assistant", text: st.stream || "Thinking…", busy: true }));
    }
    if (st.question) transcript.appendChild(questionCard(st.question));
    if (st.approval) transcript.appendChild(approvalCard(st.approval));
    if (errorBox) {
      errorBox.replaceChildren();
      errorBox.appendChild(document.createTextNode(st.err || ""));
      if (companionClosed(st)) {
        errorBox.appendChild(document.createTextNode(" "));
        errorBox.appendChild(button("Start a new conversation", "btn-primary ask-start-over", startOver));
      }
      errorBox.hidden = !st.err;
    }
    if (sendBtn) sendBtn.disabled = !!st.busy;
    if (composer) composer.disabled = !!st.busy;
    /* Offered once there is a conversation to carry over. */
    if (openFullSlot) openFullSlot.hidden = !(st.session && st.session.id);
    if (openFullBtn) openFullBtn.disabled = !!st.busy;
    /* Starting over needs a conversation to leave and no answer in flight. */
    if (newConversationBtn) newConversationBtn.disabled = !(st.session && st.session.id) || !!st.busy;
    if (atBottom) transcript.scrollTop = transcript.scrollHeight;
  }

  if (form) {
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var text = composer ? composer.value.trim() : "";
      if (!text || preview.state.busy) return;
      var sel = panel.staged();
      var payload = panel.payload();
      /* The draft stays in the composer until the turn is on the socket:
         a session that fails to start (a refused creation, a ticket that
         could not be minted) must not eat the question or its chip. */
      preview.send(text, payload ? { selection: payload } : undefined).then(function (ok) {
        if (!ok) return;
        quotes[restored.length + preview.state.msgs.length - 1] = sel;
        if (composer) composer.value = "";
        clearStaged();
        render();
      }, function () {
        /* The pane state already says what happened; the draft and the
           staged chip are exactly where the reader left them. */
        if (composer && !composer.value) composer.value = text;
        if (sel && !panel.staged()) stage(sel);
      });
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

  /* The whole transcript, oldest first, through the PAGED route: the bare
     route answers the OLDEST rows of a long conversation and stops, so a
     companion past that bound restored its beginning and lost its tail.
     Keyset paging (`limit` + `next_cursor`), one page per request, bounded
     by MAX_RESTORE_PAGES; a transcript longer than that keeps its newest
     pages and says so. */
  var RESTORE_PAGE = 500;
  var MAX_RESTORE_PAGES = 20;

  function fetchMessages(sid) {
    var base = "/api/chat/sessions/" + encodeURIComponent(sid) + "/messages?limit=" + RESTORE_PAGE;
    var all = [];
    function page(cursor, n) {
      var url = cursor ? base + "&cursor=" + encodeURIComponent(cursor) : base;
      return fetch(url, { credentials: "same-origin" }).then(function (r) {
        if (!r.ok) return null;
        return r.json().then(function (body) {
          var rows = body && Array.isArray(body.messages) ? body.messages : [];
          all = all.concat(rows);
          if (body && body.next_cursor && n + 1 < MAX_RESTORE_PAGES) return page(body.next_cursor, n + 1);
          if (body && body.next_cursor) {
            /* Bounded: keep what was fetched, flag the cut for the transcript. */
            all.truncated = true;
          }
          return all;
        });
      });
    }
    return page(null, 0);
  }

  function restore() {
    /* By subject AND bound version: the finder alone answers the newest
       conversation on the artifact, and a page showing an older version
       wants that version's. A row the server flags `refused` (its binding
       no longer validates — every send would be refused) is not adopted;
       the page starts afresh and the next send binds to the current pin. */
    return fetch("/api/chat/sessions?profile=artifact-companion&subject=" + encodeURIComponent(ref) +
      "&version=" + encodeURIComponent(String(version)), { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : []; })
      .then(function (rows) {
        if (!Array.isArray(rows) || !rows.length) return null;
        var row = rows[0];
        var ctx = row && row.profile_context;
        if (!row || !row.id || !ctx || Number(ctx.version) !== version) return null;
        if (ctx.refused) return null;
        return fetchMessages(row.id).then(function (msgs) {
          if (!Array.isArray(msgs) || preview.state.msgs.length) return;
          var rows_ = [];
          if (msgs.truncated) {
            rows_.push({ role: "assistant", text: "(This conversation is longer than what can be shown here; later messages follow.)", note: true });
          }
          msgs.forEach(function (m) {
            var text = String((m && m.content) || "");
            if (!text || (m.role !== "user" && m.role !== "assistant")) return;
            /* An assistant row carries the server's provenance (`sources`),
               the same field the live frame has. */
            rows_.push(m.role === "user" ? restoredUserRow(text) : { role: m.role, text: text, sources: m.sources || null });
          });
          restored = rows_;
          preview.adopt({ id: row.id });
          render();
          /* Reconnect right away, without sending: an answer still being
             written when the page reloaded (the seat's `ready` says
             `turn_in_flight`) shows as busy and lands when it finishes, and
             a question or approval card parked on the session is replayed
             to the new seat. A failed reconnect is not an error to show —
             the next send re-tickets the same session. */
          preview.connect().catch(function () { /* the next send retries */ });
        });
      })
      .catch(function (err) { console.warn("ask: could not restore the conversation", err); });
  }

  render();
  loadFrame();
  restore();
})();
