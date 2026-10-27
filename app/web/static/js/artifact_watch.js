/* =====================================================================
 * artifact_watch.js — artifact webhooks and watches (four places, one file).
 *
 *   - /artifacts/{id}, your artifact  — "Webhooks" (#pd-webhooks-part): one
 *                              table of everything this artifact notifies —
 *                              URL webhooks (`/webhooks`) and your agent
 *                              (your own watch through an agent channel,
 *                              `/watches`) — and one "Add a webhook" form
 *                              whose target is "A URL" or "My agent".
 *   - /artifacts/{id}, shared with you — "Watch this artifact" (#aw-panel):
 *                              your watches here and a form to add one
 *                              (new versions and comments — what a reader
 *                              can see).
 *   - /artifacts (the list)   — each row's Watch / Watching toggle
 *                              (#aw-list-dialog): the first watch asks for a
 *                              channel, later ones reuse your default.
 *   - /me/artifact-watches    — (#aw-page): your channels (Test, Make
 *                              default, Pause/Resume, Remove), everything you
 *                              watch, a new-channel form.
 *   - every page with #aw-guide — the "Webhook created" guide dialog,
 *                              exposed as window.AgnesWebhookGuide.open().
 *
 * Everything is fetched from the REST API (app/api/artifact_watches.py,
 * app/api/artifacts.py) with `credentials: "same-origin"`. Server text
 * (names, titles, URLs, errors) goes in through textContent only — never
 * innerHTML.
 * ===================================================================== */
(function () {
  "use strict";

  var CHANNELS = "/api/me/artifact-watch-channels";
  var EVENT_LABELS = { version: "New version", comment: "Comment", read: "Read" };
  var SURFACE_LABELS = { agnes: "Agnes", telegram: "Telegram", slack: "Slack" };
  var DIGEST_LABELS = { 0: "immediately", 15: "a summary every 15 minutes", 60: "hourly", 1440: "daily" };
  // Where to connect a surface that is set up on the instance but not linked
  // for this user. Telegram links on the profile page; Slack is bound from
  // Slack itself (`/agnes link`), so the note says so rather than linking.
  var SURFACE_NOT_LINKED = {
    telegram: { text: "Connect Telegram in Settings", href: "/settings/notifications" },
    slack: { text: "Connect Slack: run /agnes link in Slack", href: null },
  };
  var SURFACE_NOT_CONFIGURED = {
    telegram: "Telegram isn't set up on this instance.",
    slack: "Slack isn't set up on this instance.",
  };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function mark(tone, color, word) {
    var n = el("span", "status-mark");
    n.setAttribute("data-tone", tone);
    n.setAttribute("data-color", color);
    n.appendChild(el("span", "status-mark__label", word));
    return n;
  }
  function button(label, variant) {
    var b = el("button", "btn btn-" + (variant || "secondary") + " btn-sm", label);
    b.type = "button";
    return b;
  }
  function toast(kind, msg) { if (window.appToast) window.appToast({ kind: kind, msg: msg }); }
  function setStatus(id, text) { if (window.AgnesDetailSections) window.AgnesDetailSections.setStatus(id, text); }
  function paginate(parent) { if (window.AgnesDetailSections) window.AgnesDetailSections.paginate(parent); }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }
  function copyText(text, btn) {
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(text).then(function () {
      var label = btn.textContent;
      btn.textContent = "Copied";
      setTimeout(function () { btn.textContent = label; }, 1500);
    });
  }

  async function api(method, url, payload) {
    var opts = { method: method, credentials: "same-origin", headers: {} };
    if (payload !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(payload);
    }
    return fetch(url, opts);
  }
  async function errorBody(res) {
    try { return await res.json(); } catch (_) { return null; }
  }
  function errorText(body, res, fallback) {
    var d = body && body.detail;
    if (d && typeof d === "object") return (d.message || d.error || fallback) + (d.hint ? " (" + d.hint + ")" : "");
    if (typeof d === "string" && d) return d;
    if (body && body.error) return String(body.error);
    return fallback + " (HTTP " + res.status + ")";
  }
  async function errorOf(res, fallback) { return errorText(await errorBody(res), res, fallback); }
  function readAuthHeader(scope) {
    var nameInput = scope ? scope.querySelector("[data-aw-header-name]") : null;
    var valueInput = scope ? scope.querySelector("[data-aw-header-value]") : null;
    if (!nameInput || !valueInput) return null;
    var name = nameInput.value.trim();
    var value = valueInput.value;
    if (!name && !value.trim()) return null;
    if (!name || !value.trim()) throw new Error("Fill in both the auth header name and its value, or leave both empty.");
    return { name: name, value: value };
  }
  function clearAuthHeader(scope) {
    if (!scope) return;
    scope.querySelectorAll("[data-aw-header-name], [data-aw-header-value]").forEach(function (i) { i.value = ""; });
  }
  function showErr(node, msg) { if (node) { node.textContent = msg; node.hidden = !msg; } }
  function confirmed(opts) { return window.confirmModal ? window.confirmModal(opts) : Promise.resolve(true); }

  function digestLabel(minutes) {
    return DIGEST_LABELS[minutes || 0] || "every " + minutes + " min";
  }
  var agentNames = {};
  function agentLabel(row) {
    var name = agentNames[row.agent_id];
    if (name) return name;
    var slug = String(row.agent_slug || "").replace(/[-_]+/g, " ").trim();
    return slug ? slug.charAt(0).toUpperCase() + slug.slice(1) : "your agent";
  }
  function describeChannel(c) {
    var target = c.target_kind === "agent"
      ? agentLabel(c) + " → " + (SURFACE_LABELS[c.deliver_to] || c.deliver_to)
      : "a signed POST to " + (c.url || "your URL");
    var header = c.auth_header_set && c.auth_header_name ? ", auth header " + c.auth_header_name : "";
    return target + header + ", " + digestLabel(c.digest_minutes);
  }
  function eventList(events) {
    return (events || []).map(function (e) { return EVENT_LABELS[e] || e; }).join(", ");
  }
  function ago(iso) {
    return document.documentElement.dataset.look === "next" && window.AgnesTime && window.AgnesTime.formatRelative ? window.AgnesTime.formatRelative(iso) : new Date(iso).toLocaleString();
  }
  function statusLine(row) {
    if (!row.last_status) return { text: "Nothing delivered yet", failed: false };
    var when = row.last_delivery_at || row.last_event_at;
    var text = "Last: " + row.last_status + (when ? " · " + ago(when) : "");
    if (row.last_error) text += " — " + row.last_error;
    return { text: text, failed: row.last_status === "failed" };
  }

  async function loadChannels() {
    try {
      var agents = await api("GET", "/api/v1/agents");
      if (agents.ok) ((await agents.json()).data || []).forEach(function (a) { if (a.name) agentNames[a.id] = a.name; });
    } catch (_) { }
    var res = await api("GET", CHANNELS);
    if (!res.ok) throw new Error(await errorOf(res, "Could not load your channels"));
    return res.json();
  }

  // ── the "Webhook created" guide ──────────────────────────────────────────
  var guide = (function () {
    var dlg = document.getElementById("aw-guide");
    if (!dlg) return null;
    var title = dlg.querySelector("#aw-guide-title");
    var secretBox = dlg.querySelector("[data-aw-guide-secret]");
    var secretInput = dlg.querySelector("#aw-guide-secret-value");
    var panes = dlg.querySelectorAll("[data-aw-guide-pane]");
    var tabs = dlg.querySelectorAll(".tab-strip__item[data-tab]");
    var current = "python";

    function show(tab) {
      current = tab;
      tabs.forEach(function (t) {
        var on = t.getAttribute("data-tab") === tab;
        t.classList.toggle("is-active", on);
        t.setAttribute("aria-selected", on ? "true" : "false");
      });
      panes.forEach(function (p) { p.hidden = p.getAttribute("data-aw-guide-pane") !== tab; });
    }
    tabs.forEach(function (t) { t.addEventListener("click", function () { show(t.getAttribute("data-tab")); }); });
    dlg.querySelector("[data-aw-guide-copy]").addEventListener("click", function (e) { copyText(secretInput.value, e.currentTarget); });
    dlg.querySelector("[data-aw-guide-copy-code]").addEventListener("click", function (e) {
      var pane = dlg.querySelector("[data-aw-guide-pane=" + current + "] code");
      copyText(pane ? pane.textContent : "", e.currentTarget);
    });
    dlg.querySelector("[data-aw-guide-close]").addEventListener("click", function () { dlg.classList.remove("is-open"); });
    dlg.addEventListener("click", function (e) { if (e.target === dlg) dlg.classList.remove("is-open"); });

    return {
      /** opts.secret — show it (once, right after creation); omitted = just the guide. */
      open: function (opts) {
        var secret = opts && opts.secret;
        title.textContent = secret ? (opts.title || "Webhook created") : "How to verify deliveries";
        secretBox.hidden = !secret;
        secretInput.value = secret || "";
        show("python");
        dlg.classList.add("is-open");
      },
    };
  })();
  window.AgnesWebhookGuide = guide;

  async function showSecret(secret, titleText) {
    if (guide) { guide.open({ secret: secret, title: titleText }); return; }
    if (window.alertModal) {
      await window.alertModal({
        title: titleText + " — signing secret shown once",
        message: "Each delivery carries x-agnes-signature = sha256=HMAC-SHA256(secret, raw body). Store it now:\n" + secret,
      });
    }
  }

  // ── the channel form (templates/_artifact_watch_form.html) ───────────────
  function channelForm(root, onDone) {
    var mode = root.getAttribute("data-aw-mode");
    var q = function (sel) { return root.querySelector(sel); };
    var channelSel = q("#aw-channel");
    var newBox = q("[data-aw-new]");
    var agentFields = q("[data-aw-agent-fields]");
    var urlFields = q("[data-aw-url-fields]");
    var agentPick = q("[data-aw-agent-pick]");
    var agentSel = q("#aw-agent");
    var cta = q("[data-aw-agent-cta]");
    var nameInput = q("#aw-name");
    var err = q("[data-aw-err]");
    var submit = q("[data-aw-submit]");
    var known = [];
    var nameTouched = false;

    function kind() {
      if (mode === "agent") return "agent";
      var r = root.querySelector("input[name=aw-kind]:checked");
      return r ? r.value : "agent";
    }
    // A name the user did not type follows the kind and never clashes.
    function suggestName() {
      if (nameTouched || !nameInput) return;
      var base = kind() === "agent" ? "Artifact watcher" : "My URL";
      var names = known.map(function (c) { return c.name; });
      var name = base;
      for (var i = 2; names.indexOf(name) !== -1; i++) name = base + " " + i;
      nameInput.value = name;
    }
    if (nameInput) nameInput.addEventListener("input", function () { nameTouched = true; });
    function syncKind() {
      var k = kind();
      agentFields.hidden = k !== "agent";
      urlFields.hidden = k !== "url";
      suggestName();
    }
    root.querySelectorAll("input[name=aw-kind]").forEach(function (r) { r.addEventListener("change", syncKind); });

    function fill(select, items) {
      select.replaceChildren();
      items.forEach(function (it) {
        var o = el("option", "", it.label);
        o.value = it.value;
        select.appendChild(o);
      });
    }

    async function loadAgents() {
      try {
        var res = await api("GET", "/api/v1/agents?runnable=true");
        if (!res.ok) throw new Error("HTTP " + res.status);
        var body = await res.json();
        var rows = (body.data || []).filter(function (a) { return a.status !== "scratch"; });
        // By id: the server resolves your own agent and one shared with you alike.
        fill(agentSel, rows.map(function (a) { return { value: a.id, label: a.name || a.slug || a.id }; }));
        agentPick.hidden = !rows.length;
        cta.hidden = rows.length > 0;
      } catch (_) {
        agentPick.hidden = true;
        cta.hidden = false;
        cta.querySelector(".aw-cta__title").textContent = "Agents are turned off here";
        cta.querySelector(".aw-cta__text").textContent = "Agent profiles are off on this instance, so a change cannot run an agent. Use a URL instead, or ask an admin.";
        cta.querySelectorAll("[data-aw-create-agent], [data-aw-copy-instruction], [data-aw-cta-text]").forEach(function (n) { n.hidden = true; });
        var urlRadio = root.querySelector("input[name=aw-kind][value=url]");
        if (urlRadio) { urlRadio.checked = true; syncKind(); }
      }
    }
    root.querySelectorAll("[data-aw-refresh-agents]").forEach(function (b) {
      b.addEventListener("click", async function () {
        b.disabled = true;
        try { await loadAgents(); } finally { b.disabled = false; }
      });
    });
    var createBtn = q("[data-aw-create-agent]");
    if (createBtn) createBtn.addEventListener("click", async function () {
      var out = q("[data-aw-create-result]");
      var instruction = (q("[data-aw-cta-text]").textContent || "").trim();
      createBtn.disabled = true;
      try {
        var created = null;
        // The slug follows the name; a second watcher gets a numbered name.
        for (var i = 1; i <= 5 && !created; i++) {
          var name = i === 1 ? "Artifact watcher" : "Artifact watcher " + i;
          var res = await api("POST", "/api/v1/agents", {
            name: name, role: "Watches the artifacts I follow and tells me what changed.",
            instructions: instruction, tone: "concise", status: "ready"
          });
          if (res.ok) { created = await res.json(); break; }
          var body = await errorBody(res);
          var code = body && body.detail && body.detail.error;
          if (res.status !== 409 || code !== "slug_taken") throw new Error(errorText(body, res, "Could not create the agent"));
        }
        if (!created) throw new Error("Could not find a free name for the agent.");
        await loadAgents();
        if (agentSel) agentSel.value = created.id;
        if (out) {
          out.textContent = "";
          out.appendChild(document.createTextNode("Created " + (created.name || "Artifact watcher") + " and selected it. "));
          var a = el("a", "", "Review it in the agent builder ↗");
          a.href = "/agents?open=" + encodeURIComponent(created.id); a.target = "_blank"; a.rel = "noopener";
          out.appendChild(a);
          out.hidden = false;
        }
      } catch (e) {
        showErr(out, e.message || String(e));
      } finally {
        createBtn.disabled = false;
      }
    });
    var copyBtn = q("[data-aw-copy-instruction]");
    if (copyBtn) copyBtn.addEventListener("click", function () { copyText(q("[data-aw-cta-text]").textContent.trim(), copyBtn); });

    /** status: {agnes, telegram, slack} → "ready" | "not_linked" | "not_configured". */
    function fillSurfaces(status) {
      ["telegram", "slack"].forEach(function (s) {
        var card = q("[data-aw-surface=" + s + "]");
        if (!card) return;
        var input = card.querySelector("input");
        var note = card.querySelector("[data-aw-surface-note]");
        var state = (status && status[s]) || "not_configured";
        input.disabled = state !== "ready";
        card.classList.toggle("is-disabled", state !== "ready");
        if (state !== "ready" && input.checked) q("input[name=aw-deliver-to][value=agnes]").checked = true;
        note.replaceChildren();
        if (state === "ready") {
          note.textContent = s === "telegram" ? "A message from the Agnes bot." : "A direct message from the Agnes app.";
        } else if (state === "not_linked") {
          var hint = SURFACE_NOT_LINKED[s];
          if (hint.href) {
            var a = el("a", "", hint.text);
            a.href = hint.href;
            a.target = "_blank";
            a.rel = "noopener";
            note.appendChild(a);
          } else {
            note.textContent = hint.text;
          }
        } else {
          note.textContent = SURFACE_NOT_CONFIGURED[s];
        }
      });
    }

    function fillChannels(channels, defaultId) {
      known = channels || [];
      suggestName();
      if (!channelSel) return;
      var usable = mode === "agent" ? known.filter(function (c) { return c.target_kind === "agent"; }) : known;
      var items = usable.map(function (c) {
        return { value: c.id, label: c.name + (c.id === defaultId ? " (default)" : "") + " — " + describeChannel(c) };
      });
      items.push({ value: "__new", label: mode === "agent" ? "Set up my agent…" : "Set up a new one…" });
      var before = channelSel.value;
      fill(channelSel, items);
      if (usable.some(function (c) { return c.id === before; })) channelSel.value = before;
      else if (usable.some(function (c) { return c.id === defaultId; })) channelSel.value = defaultId;
      else if (!usable.length) channelSel.value = "__new";
      newBox.hidden = channelSel.value !== "__new";
    }
    if (channelSel) channelSel.addEventListener("change", function () { newBox.hidden = channelSel.value !== "__new"; });

    async function createChannel() {
      var k = kind();
      var payload = {
        name: nameInput.value.trim(),
        target_kind: k,
        digest_minutes: parseInt(q("#aw-digest").value, 10) || 0,
      };
      if (!payload.name) throw new Error("Give it a name, so you can pick it again.");
      if (k === "url") {
        payload.url = q("#aw-url").value.trim();
        if (!payload.url) throw new Error("Enter the receiver's URL.");
        var header = readAuthHeader(urlFields);
        if (header) payload.auth_header = header;
      } else {
        payload.agent = agentSel.value;
        payload.instruction = q("#aw-instruction").value.trim();
        var deliver = root.querySelector("input[name=aw-deliver-to]:checked");
        payload.deliver_to = deliver ? deliver.value : "agnes";
        if (!payload.agent || agentPick.hidden) throw new Error("Create a watcher agent first, then refresh the list.");
        if (!payload.instruction) throw new Error("Tell your agent what to do with each change.");
      }
      var res = await api("POST", CHANNELS, payload);
      if (!res.ok) throw new Error(await errorOf(res, "Could not set it up"));
      var channel = await res.json();
      clearAuthHeader(urlFields);
      if (channel.secret) await showSecret(channel.secret, "Channel created");
      return channel;
    }

    /** The channel to use: the one picked, or a new one made from the fields. */
    async function resolveChannel() {
      var picked = channelSel ? channelSel.value : "__new";
      if (picked && picked !== "__new") return picked;
      return (await createChannel()).id;
    }

    if (submit) {
      submit.addEventListener("click", async function () {
        showErr(err, "");
        submit.disabled = true;
        try {
          var channelId = await resolveChannel();
          if (mode === "watch") {
            var events = Array.prototype.slice.call(root.querySelectorAll("[data-aw-events] input:checked"))
              .map(function (i) { return i.value; });
            if (!events.length) throw new Error("Pick at least one kind of change.");
            var res = await api("POST", root.getAttribute("data-aw-watch-url"), { channel: channelId, events: events });
            if (!res.ok) throw new Error(await errorOf(res, "Could not watch this artifact"));
            toast("success", "You are watching this artifact");
            await onDone(channelId);
          } else {
            toast("success", "Channel created");
            await onDone(channelId);
          }
        } catch (e) {
          showErr(err, e && e.message ? e.message : String(e));
        } finally {
          submit.disabled = false;
        }
      });
    }

    syncKind();
    loadAgents();
    return {
      fillChannels: fillChannels,
      fillSurfaces: fillSurfaces,
      resolveChannel: resolveChannel,
      showErr: function (msg) { showErr(err, msg); },
    };
  }

  async function refreshForm(form) {
    var channels = await loadChannels();
    form.fillChannels(channels.data || [], channels.default_channel_id);
    form.fillSurfaces(channels.surface_status);
    return channels;
  }

  // ── /artifacts/{id}, your artifact — "Webhooks" ─────────────────────────
  (function ownerPanel() {
    var part = document.getElementById("pd-webhooks-part");
    if (!part) return;
    var hooksUrl = part.getAttribute("data-webhooks-url");
    var watchesUrl = part.getAttribute("data-watches-url");
    var tbody = document.getElementById("pd-webhooks-tbody");
    var formBox = document.getElementById("pd-webhook-form");
    var formRoot = formBox ? formBox.querySelector("[data-aw-form]") : null;
    var form = formRoot ? channelForm(formRoot, function () { return refresh(); }) : null;

    function td(content, cls) {
      var c = el("td", cls || "");
      if (typeof content === "string") c.textContent = content; else if (content) c.appendChild(content);
      return c;
    }
    function messageRow(text) {
      var tr = el("tr");
      var c = td(text);
      c.colSpan = 4;
      tr.appendChild(c);
      tbody.replaceChildren(tr);
    }

    async function sendTest(btn, resultEl, url) {
      btn.disabled = true;
      resultEl.className = "aw-result";
      resultEl.textContent = "Sending a test…";
      try {
        var res = await api("POST", url, {});
        if (!res.ok) throw new Error(await errorOf(res, "Could not send the test"));
        var r = await res.json();
        resultEl.classList.add(r.ok ? "is-ok" : "is-failed");
        resultEl.textContent = !r.ok ? "Test failed — " + (r.error || "HTTP " + r.status_code)
          : r.job_id ? "Your agent is running — its answer reaches you like a real one."
          : "Test delivered — HTTP " + r.status_code + " in " + r.duration_ms + " ms";
      } catch (e) {
        resultEl.classList.add("is-failed");
        resultEl.textContent = e && e.message ? e.message : String(e);
      } finally {
        btn.disabled = false;
      }
    }

    function hookRow(w) {
      var tr = el("tr");
      tr.dataset.webhookId = w.id;
      var target = el("span");
      target.appendChild(el("span", "aw-kind", "URL"));
      target.appendChild(el("span", "aw-mono", w.url));
      if (w.auth_header_set && w.auth_header_name) target.appendChild(el("span", "aw-sub", "Auth header: " + w.auth_header_name));
      var result = el("span", "aw-result", "");
      target.appendChild(result);
      tr.appendChild(td(target));
      tr.appendChild(td(eventList(w.events)));
      var status = el("span");
      status.appendChild(w.active ? mark("ready", "success", "Active") : mark("stopped", "neutral", "Disabled"));
      if (w.failures) status.appendChild(el("span", "aw-sub", w.failures + " failed deliver" + (w.failures === 1 ? "y" : "ies") + " in a row"));
      tr.appendChild(td(status));
      var actions = td(null, "aw-row-actions");
      var test = button("Send test");
      test.addEventListener("click", function () { sendTest(test, result, hooksUrl + "/" + encodeURIComponent(w.id) + "/test"); });
      var how = button("How to verify");
      how.addEventListener("click", function () { if (guide) guide.open({}); });
      var remove = button("Remove");
      remove.addEventListener("click", async function () {
        if (!(await confirmed({ title: "Remove this webhook?", message: "It stops receiving change notifications.", confirmText: "Remove" }))) return;
        var r = await api("DELETE", hooksUrl + "/" + encodeURIComponent(w.id));
        if (!r.ok) { toast("error", await errorOf(r, "Could not remove the webhook")); return; }
        toast("success", "Webhook removed");
        refresh();
      });
      actions.append(test, how, remove);
      tr.appendChild(actions);
      return tr;
    }

    function agentRow(w) {
      var tr = el("tr");
      tr.dataset.watchId = w.id;
      var target = el("span");
      target.appendChild(el("span", "aw-kind", w.target_kind === "agent" ? "My agent" : "My URL"));
      target.appendChild(el("span", "", w.channel_name));
      var detail = w.target_kind === "agent"
        ? agentLabel(w) + " → " + (SURFACE_LABELS[w.deliver_to] || w.deliver_to || "Agnes") + ", " + digestLabel(w.digest_minutes)
        : digestLabel(w.digest_minutes);
      target.appendChild(el("span", "aw-sub", detail));
      var result = el("span", "aw-result", "");
      target.appendChild(result);
      tr.appendChild(td(target));
      tr.appendChild(td(eventList(w.events)));
      var st = statusLine(w.last_status ? w : { last_status: w.channel_last_status, last_error: w.channel_last_error, last_delivery_at: w.channel_last_delivery_at });
      var status = el("span");
      status.appendChild(w.channel_active === false ? mark("paused", "neutral", "Paused") : mark("ready", "success", "Active"));
      status.appendChild(el("span", "aw-sub" + (st.failed ? " is-failed" : ""), st.text));
      tr.appendChild(td(status));
      var actions = td(null, "aw-row-actions");
      var test = button("Send test");
      test.addEventListener("click", function () { sendTest(test, result, CHANNELS + "/" + encodeURIComponent(w.channel_id) + "/test"); });
      var remove = button("Remove");
      remove.addEventListener("click", async function () {
        if (!(await confirmed({ title: "Stop sending to your agent?", message: "Your agent setup stays; only this artifact stops using it.", confirmText: "Remove" }))) return;
        var r = await api("DELETE", watchesUrl + "/" + encodeURIComponent(w.id));
        if (!r.ok) { toast("error", await errorOf(r, "Could not remove it")); return; }
        toast("success", "Removed");
        refresh();
      });
      actions.append(test, remove);
      tr.appendChild(actions);
      return tr;
    }

    async function refresh() {
      try {
        var responses = await Promise.all([api("GET", hooksUrl), api("GET", watchesUrl)]);
        if (!responses[0].ok) throw new Error(await errorOf(responses[0], "Could not load webhooks"));
        var hooks = (await responses[0].json()).data || [];
        var watches = responses[1].ok ? ((await responses[1].json()).data || []) : [];
        setStatus("pd-notifications", hooks.length + watches.length ? plural(hooks.length + watches.length, "webhook", "webhooks") : "");
        if (!hooks.length && !watches.length) {
          messageRow("Nothing yet — send changes to a URL or to your agent below.");
        } else {
          tbody.replaceChildren();
          hooks.forEach(function (w) { tbody.appendChild(hookRow(w)); });
          watches.forEach(function (w) { tbody.appendChild(agentRow(w)); });
        }
        paginate(tbody);
        if (form) await refreshForm(form);
      } catch (e) {
        messageRow(e && e.message ? e.message : String(e));
      }
    }

    if (formBox) {
      var urlBox = formBox.querySelector("[data-aw-target-url]");
      var agentBox = formBox.querySelector("[data-aw-target-agent]");
      var urlInput = document.getElementById("pd-webhook-url");
      var errEl = document.getElementById("pd-webhook-err");
      var addBtn = document.getElementById("pd-webhook-add");
      function target() {
        var r = formBox.querySelector("input[name=pd-webhook-target]:checked");
        return r ? r.value : "url";
      }
      function syncTarget() {
        urlBox.hidden = target() !== "url";
        if (agentBox) agentBox.hidden = target() !== "agent";
      }
      formBox.querySelectorAll("input[name=pd-webhook-target]").forEach(function (r) { r.addEventListener("change", syncTarget); });
      syncTarget();

      addBtn.addEventListener("click", async function () {
        showErr(errEl, "");
        var events = Array.prototype.slice.call(formBox.querySelectorAll("#pd-webhook-events input:checked"))
          .map(function (i) { return i.value; });
        if (!events.length) { showErr(errEl, "Pick at least one event."); return; }
        addBtn.disabled = true;
        try {
          if (target() === "url") {
            var url = urlInput.value.trim();
            if (!url) throw new Error("Enter the receiver's URL.");
            var payload = { url: url, events: events };
            var header = readAuthHeader(urlBox);
            if (header) payload.auth_header = header;
            var res = await api("POST", hooksUrl, payload);
            if (!res.ok) throw new Error(await errorOf(res, "Could not create the webhook"));
            var webhook = await res.json();
            await showSecret(webhook.secret, "Webhook created");
            urlInput.value = "";
            clearAuthHeader(urlBox);
          } else {
            var channelId = await form.resolveChannel();
            /* A watch carries versions and comments; reads and expiry reach URL webhooks only. */
            var watchEvents = events.filter(function (e) { return e !== "read" && e !== "expiry"; });
            if (!watchEvents.length) throw new Error("Your agent hears about new versions and comments — pick one of those.");
            var made = await api("POST", watchesUrl, { channel: channelId, events: watchEvents });
            if (!made.ok) throw new Error(await errorOf(made, "Could not connect your agent"));
            toast("success", "Your agent now hears about this artifact");
          }
          await refresh();
        } catch (e) {
          showErr(errEl, e && e.message ? e.message : String(e));
        } finally {
          addBtn.disabled = false;
        }
      });
    }
    refresh();
  })();

  // ── /artifacts/{id}, shared with you — "Watch this artifact" ────────────
  (function watchPanel() {
    var panel = document.getElementById("aw-panel");
    if (!panel) return;
    var base = panel.getAttribute("data-watches-url");
    var list = panel.querySelector("[data-aw-list]");
    var formRoot = panel.querySelector("[data-aw-form]");
    formRoot.setAttribute("data-aw-watch-url", base);
    var form = channelForm(formRoot, function () { return refresh(); });

    async function refresh() {
      try {
        await refreshForm(form);
        var res = await api("GET", base);
        if (!res.ok) throw new Error(await errorOf(res, "Could not load your watches"));
        var rows = (await res.json()).data || [];
        setStatus("pd-notifications", rows.length ? "Watching" : "");
        list.replaceChildren();
        if (!rows.length) {
          list.appendChild(el("li", "aw-note", "You are not watching this artifact yet."));
          paginate(list);
          return;
        }
        rows.forEach(function (w) {
          var li = el("li", "aw-item");
          var main = el("div", "aw-item__main");
          main.appendChild(el("span", "aw-item__title", w.channel_name));
          main.appendChild(document.createTextNode(" — " + eventList(w.events)));
          var st = statusLine(w.last_status ? w : { last_status: w.channel_last_status, last_error: w.channel_last_error, last_delivery_at: w.channel_last_delivery_at });
          main.appendChild(el("span", "aw-item__meta" + (st.failed ? " is-failed" : ""), st.text));
          li.appendChild(main);
          var remove = button("Stop watching");
          remove.addEventListener("click", async function () {
            var r = await api("DELETE", base + "/" + encodeURIComponent(w.id));
            if (!r.ok) { toast("error", await errorOf(r, "Could not stop watching")); return; }
            toast("success", "Stopped watching");
            refresh();
          });
          var actions = el("span", "aw-item__actions");
          actions.appendChild(remove);
          li.appendChild(actions);
          list.appendChild(li);
        });
        // A long watch list pages like every other list on the page.
        if (list.id && window.AgnesDetailSections) window.AgnesDetailSections.paginate(list);
      } catch (e) {
        list.replaceChildren(el("li", "aw-err", e && e.message ? e.message : String(e)));
      }
    }
    refresh();
  })();

  // ── "Send test" before a URL webhook is saved ────────────────────────────
  (function webhookTestUrl() {
    var btn = document.getElementById("pd-webhook-test-url");
    if (!btn) return;
    var input = document.getElementById("pd-webhook-url");
    var out = document.getElementById("pd-webhook-test-result");
    btn.addEventListener("click", async function () {
      var url = input.value.trim();
      out.className = "aw-result aw-full";
      if (!url) { out.classList.add("is-failed"); out.textContent = "Enter the receiver's URL first."; return; }
      btn.disabled = true;
      out.textContent = "Sending a test delivery…";
      try {
        var testBody = { url: url };
        var testHeader = readAuthHeader(input.closest("[data-aw-target-url]"));
        if (testHeader) testBody.auth_header = testHeader;
        var res = await api("POST", btn.getAttribute("data-test-url"), testBody);
        if (!res.ok) throw new Error(await errorOf(res, "Could not send the test"));
        var r = await res.json();
        out.classList.add(r.ok ? "is-ok" : "is-failed");
        out.textContent = r.ok
          ? "Test delivered — HTTP " + r.status_code + " in " + r.duration_ms + " ms"
          : "Test failed — " + (r.error || "HTTP " + r.status_code) + " (" + r.duration_ms + " ms)";
      } catch (e) {
        out.classList.add("is-failed");
        out.textContent = e && e.message ? e.message : String(e);
      } finally {
        btn.disabled = false;
      }
    });
  })();

  // ── /artifacts — each row's Watch / Watching toggle ──────────────────────
  (function listToggles() {
    var toggles = document.querySelectorAll("[data-watch-toggle]");
    var dlg = document.getElementById("aw-list-dialog");
    if (!toggles.length || !dlg) return;
    var formRoot = dlg.querySelector("[data-aw-form]");
    var titleEl = dlg.querySelector("[data-aw-dialog-artifact]");
    var pending = null; // the toggle waiting for the dialog
    var form = channelForm(formRoot, async function (channelId) {
      // The channel picked for a first watch becomes the one later ones reuse.
      await api("PATCH", CHANNELS + "/" + encodeURIComponent(channelId), { is_default: true });
      close();
      if (pending) setState(pending, true);
      pending = null;
    });
    var loaded = false;

    function watchesUrl(id) { return "/api/artifacts/" + encodeURIComponent(id) + "/watches"; }
    function setState(btn, on) {
      // Every listing of the artifact (it can sit under several groups).
      document.querySelectorAll('[data-watch-toggle="' + CSS.escape(btn.dataset.watchToggle) + '"]').forEach(function (b) {
        b.setAttribute("aria-pressed", on ? "true" : "false");
        b.classList.toggle("is-on", on);
        b.textContent = on ? "Watching ✓" : "Watch";
        b.title = on ? "You hear about new versions and comments — click to stop" : "Hear about new versions and comments";
      });
    }
    function close() { dlg.classList.remove("is-open"); }
    dlg.querySelectorAll("[data-aw-dialog-close]").forEach(function (b) { b.addEventListener("click", close); });
    dlg.addEventListener("click", function (e) { if (e.target === dlg) close(); });
    document.addEventListener("keydown", function (e) { if (e.key === "Escape" && dlg.classList.contains("is-open")) close(); });

    async function ask(btn) {
      pending = btn;
      formRoot.setAttribute("data-aw-watch-url", watchesUrl(btn.dataset.watchToggle));
      titleEl.textContent = btn.dataset.watchTitle || "";
      form.showErr("");
      dlg.classList.add("is-open");
      if (!loaded) {
        try { await refreshForm(form); loaded = true; } catch (e) { form.showErr(e.message); }
      }
    }

    async function toggle(btn) {
      var id = btn.dataset.watchToggle;
      btn.disabled = true;
      try {
        if (btn.getAttribute("aria-pressed") === "true") {
          var res = await api("GET", watchesUrl(id));
          if (!res.ok) throw new Error(await errorOf(res, "Could not stop watching"));
          var rows = (await res.json()).data || [];
          for (var i = 0; i < rows.length; i++) {
            var r = await api("DELETE", watchesUrl(id) + "/" + encodeURIComponent(rows[i].id));
            if (!r.ok && r.status !== 404) throw new Error(await errorOf(r, "Could not stop watching"));
          }
          setState(btn, false);
          toast("success", "Stopped watching");
          return;
        }
        // No channel named: the server uses your default one.
        var made = await api("POST", watchesUrl(id), { events: ["version", "comment"] });
        if (made.ok) { setState(btn, true); toast("success", "Watching — new versions and comments"); return; }
        var body = await errorBody(made);
        var code = body && body.detail && body.detail.error;
        if (made.status === 409 && code === "no_default_channel") { ask(btn); return; }
        if (made.status === 409 && code === "watch_exists") { setState(btn, true); return; }
        throw new Error(errorText(body, made, "Could not watch this artifact"));
      } catch (e) {
        toast("error", e && e.message ? e.message : String(e));
      } finally {
        btn.disabled = false;
      }
    }
    toggles.forEach(function (btn) { btn.addEventListener("click", function () { toggle(btn); }); });
  })();

  // ── /me/artifact-watches ─────────────────────────────────────────────────
  (function watchesPage() {
    var page = document.getElementById("aw-page");
    if (!page) return;
    var chList = page.querySelector("[data-aw-channels]");
    var wList = page.querySelector("[data-aw-watches]");
    var form = channelForm(page.querySelector("[data-aw-form]"), function () { return refresh(); });

    // An agent channel's delivery is a run of the agent: "dispatched" only
    // says it was queued. Its last run says how it went and links the
    // conversation holding the agent's answer (the in-app notification it
    // also sends has no web surface) — or says plainly why nothing can run.
    var RUN_LABELS = { queued: "waiting to run", running: "running", succeeded: "answered", failed: "failed", needs_input: "needs your input", cancelled: "cancelled", expired: "expired" };
    function runLine(c, agentsAvailable) {
      if (c.target_kind !== "agent") return null;
      var line = el("span", "aw-item__meta");
      if (!agentsAvailable) {
        line.className += " is-failed";
        line.textContent = "Your agent cannot run here: chat is turned off on this instance, so changes are not delivered. Ask an admin to turn chat on.";
        return line;
      }
      var run = c.last_run;
      if (!run) return null;
      var when = run.finished_at || run.started_at;
      line.textContent = "Last run: " + (RUN_LABELS[run.status] || run.status) + (when ? " · " + ago(when) : "");
      if (run.status === "failed" || run.status === "expired" || run.status === "cancelled") {
        line.className += " is-failed";
        if (run.error_message) line.textContent += " — " + run.error_message;
      }
      if (run.session_id) {
        line.appendChild(document.createTextNode(" · "));
        var open = el("a", "", "Open the agent's answer");
        open.href = "/chat?session=" + encodeURIComponent(run.session_id);
        line.appendChild(open);
      }
      return line;
    }

    function channelItem(c, agentsAvailable) {
      var li = el("li", "aw-item");
      var main = el("div", "aw-item__main");
      main.appendChild(el("span", "aw-item__title", c.name + (c.active ? "" : " (paused)")));
      if (c.is_default) {
        var badge = el("span", "badge badge--info aw-default", "Default");
        badge.title = "Watch on the artifacts list uses this one";
        main.appendChild(badge);
      }
      main.appendChild(document.createTextNode(" — " + describeChannel(c) + " · " + (c.watch_count || 0) + " watched"));
      var st = statusLine(c);
      main.appendChild(el("span", "aw-item__meta" + (st.failed ? " is-failed" : ""), st.text));
      var run = runLine(c, agentsAvailable);
      if (run) main.appendChild(run);
      var result = el("span", "aw-result", "");
      main.appendChild(result);
      li.appendChild(main);
      var actions = el("span", "aw-item__actions");
      var test = button("Test");
      test.addEventListener("click", async function () {
        test.disabled = true;
        result.className = "aw-result";
        result.textContent = "Sending a test…";
        try {
          var r = await api("POST", CHANNELS + "/" + encodeURIComponent(c.id) + "/test", {});
          if (!r.ok) throw new Error(await errorOf(r, "Could not send the test"));
          var out = await r.json();
          result.classList.add(out.ok ? "is-ok" : "is-failed");
          result.textContent = !out.ok ? "Test failed — " + (out.error || "no answer")
            : out.job_id ? "Your agent is running — its last run below links its answer once it finishes."
            : "Delivered — HTTP " + out.status_code + " in " + out.duration_ms + " ms";
        } catch (e) {
          result.classList.add("is-failed");
          result.textContent = e.message;
        } finally {
          test.disabled = false;
        }
      });
      actions.appendChild(test);
      if (!c.is_default) {
        var makeDefault = button("Make default");
        makeDefault.addEventListener("click", async function () {
          var r = await api("PATCH", CHANNELS + "/" + encodeURIComponent(c.id), { is_default: true });
          if (!r.ok) { toast("error", await errorOf(r, "Could not update the channel")); return; }
          refresh();
        });
        actions.appendChild(makeDefault);
      }
      var toggle = button(c.active ? "Pause" : "Resume");
      toggle.addEventListener("click", async function () {
        var r = await api("PATCH", CHANNELS + "/" + encodeURIComponent(c.id), { active: !c.active });
        if (!r.ok) { toast("error", await errorOf(r, "Could not update the channel")); return; }
        refresh();
      });
      var remove = button("Remove");
      remove.addEventListener("click", async function () {
        if (!(await confirmed({ title: "Remove this channel?", message: "Every watch that uses it stops too.", confirmText: "Remove" }))) return;
        var r = await api("DELETE", CHANNELS + "/" + encodeURIComponent(c.id));
        if (!r.ok) { toast("error", await errorOf(r, "Could not remove the channel")); return; }
        toast("success", "Channel removed");
        refresh();
      });
      actions.appendChild(toggle);
      actions.appendChild(remove);
      li.appendChild(actions);
      return li;
    }

    function watchItem(w) {
      var li = el("li", "aw-item");
      var main = el("div", "aw-item__main");
      var link = el("a", "aw-item__title", w.artifact_title || w.artifact_id);
      link.href = "/artifacts/" + encodeURIComponent(w.artifact_id);
      main.appendChild(link);
      main.appendChild(document.createTextNode(" → " + w.channel_name + (w.channel_is_default ? " (default)" : "") + " · " + eventList(w.events)));
      var st = statusLine(w);
      main.appendChild(el("span", "aw-item__meta" + (w.last_status === "skipped" ? " is-failed" : ""), st.text));
      li.appendChild(main);
      var remove = button("Stop watching");
      remove.addEventListener("click", async function () {
        var r = await api("DELETE", "/api/artifacts/" + encodeURIComponent(w.artifact_id) + "/watches/" + encodeURIComponent(w.id));
        if (!r.ok) { toast("error", await errorOf(r, "Could not stop watching")); return; }
        refresh();
      });
      var actions = el("span", "aw-item__actions");
      actions.appendChild(remove);
      li.appendChild(actions);
      return li;
    }

    async function refresh() {
      try {
        var channels = await refreshForm(form);
        chList.replaceChildren();
        var agentsAvailable = channels.agent_runs_available !== false;
        (channels.data || []).forEach(function (c) { chList.appendChild(channelItem(c, agentsAvailable)); });
        if (!(channels.data || []).length) chList.appendChild(el("li", "aw-note", "No channels yet — create one below."));
        var res = await api("GET", "/api/me/artifact-watches");
        if (!res.ok) throw new Error(await errorOf(res, "Could not load your watches"));
        var rows = (await res.json()).data || [];
        wList.replaceChildren();
        rows.forEach(function (w) { wList.appendChild(watchItem(w)); });
        if (!rows.length) {
          var empty = el("li", "aw-note", "You are not watching any artifact. Use the eye on its row at ");
          var a = el("a", "", "Artifacts");
          a.href = "/artifacts";
          empty.appendChild(a);
          empty.appendChild(document.createTextNode("."));
          wList.appendChild(empty);
        }
      } catch (e) {
        chList.replaceChildren(el("li", "aw-err", e && e.message ? e.message : String(e)));
      }
    }
    refresh();
  })();
})();
