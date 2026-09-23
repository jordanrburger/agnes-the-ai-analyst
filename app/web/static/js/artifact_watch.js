/* =====================================================================
 * artifact_watch.js — readers' artifact watches (two pages, one file).
 *
 *   - /artifacts/{id}        — the Notifications panel: "Notify me"
 *                              (#aw-panel: your watches on this artifact and a
 *                              form to watch it through one of your channels,
 *                              or a new one made inline) and, for managers,
 *                              the artifact webhooks' "Send test" before
 *                              saving and "Run my agent instead".
 *   - both pages             — the "Webhook created" guide dialog (#aw-guide),
 *                              exposed as window.AgnesWebhookGuide.open() so
 *                              publications.js opens it for a new webhook.
 *   - /me/artifact-watches   — (#aw-page): your channels (Test, Pause/Resume,
 *                              Remove), everything you watch, a new-channel form.
 *
 * Everything is fetched from the REST API (app/api/artifact_watches.py) with
 * `credentials: "same-origin"`. Server text (names, titles, errors) goes in
 * through textContent only — never innerHTML.
 * ===================================================================== */
(function () {
  "use strict";

  var CHANNELS = "/api/me/artifact-watch-channels";
  var EVENT_LABELS = { version: "new versions", comment: "comments", proposal: "proposals", feedback: "feedback", read: "reads" };
  var SURFACE_LABELS = { agnes: "Agnes (notification + session history)", telegram: "Telegram", slack: "Slack" };

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function button(label, variant) {
    var b = el("button", "btn btn-" + (variant || "secondary") + " btn-sm", label);
    b.type = "button";
    return b;
  }
  function toast(kind, msg) { if (window.appToast) window.appToast({ kind: kind, msg: msg }); }

  async function api(method, url, payload) {
    var opts = { method: method, credentials: "same-origin", headers: {} };
    if (payload !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(payload);
    }
    return fetch(url, opts);
  }
  async function errorOf(res, fallback) {
    try {
      var body = await res.json();
      var d = body && body.detail;
      if (d && typeof d === "object") return (d.message || d.error || fallback) + (d.hint ? " (" + d.hint + ")" : "");
      if (typeof d === "string" && d) return d;
      if (body && body.error) return String(body.error);
    } catch (_) { /* not JSON */ }
    return fallback + " (HTTP " + res.status + ")";
  }
  function showErr(node, msg) { if (node) { node.textContent = msg; node.hidden = !msg; } }

  function describeChannel(c) {
    var target = c.target_kind === "agent"
      ? "runs your agent " + (c.agent_slug || "") + " → " + (SURFACE_LABELS[c.deliver_to] || c.deliver_to)
      : "POSTs to " + (c.url || "your URL");
    var digest = !c.digest_minutes ? "right away" : c.digest_minutes >= 1440 ? "once a day"
      : c.digest_minutes >= 60 ? "every " + Math.round(c.digest_minutes / 60) + " h" : "every " + c.digest_minutes + " min";
    return target + ", " + digest;
  }
  function statusLine(row) {
    if (!row.last_status) return { text: "Nothing delivered yet", failed: false };
    var when = row.last_delivery_at || row.last_event_at;
    var text = "Last: " + row.last_status + (when ? " · " + new Date(when).toLocaleString() : "");
    if (row.last_error) text += " — " + row.last_error;
    return { text: text, failed: row.last_status === "failed" };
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

    function copy(text, btn) {
      if (!navigator.clipboard) return;
      navigator.clipboard.writeText(text).then(function () {
        var label = btn.textContent;
        btn.textContent = "Copied";
        setTimeout(function () { btn.textContent = label; }, 1500);
      });
    }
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
    dlg.querySelector("[data-aw-guide-copy]").addEventListener("click", function (e) { copy(secretInput.value, e.currentTarget); });
    dlg.querySelector("[data-aw-guide-copy-code]").addEventListener("click", function (e) {
      var pane = dlg.querySelector("[data-aw-guide-pane=" + current + "] code");
      copy(pane ? pane.textContent : "", e.currentTarget);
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

  // ── the channel form (shared) ────────────────────────────────────────────
  function channelForm(root, onDone) {
    var mode = root.getAttribute("data-aw-mode");
    var q = function (sel) { return root.querySelector(sel); };
    var channelSel = q("#aw-channel");
    var newBox = q("[data-aw-new]");
    var agentFields = q("[data-aw-agent-fields]");
    var urlFields = q("[data-aw-url-fields]");
    var agentSel = q("#aw-agent");
    var deliverSel = q("#aw-deliver-to");
    var note = q("[data-aw-agent-note]");
    var err = q("[data-aw-err]");
    var submit = q("[data-aw-submit]");
    var agentsOk = false;

    function kind() {
      var r = root.querySelector("input[name=aw-kind]:checked");
      return r ? r.value : "agent";
    }
    function syncKind() {
      var k = kind();
      agentFields.hidden = k !== "agent";
      urlFields.hidden = k !== "url";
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
        agentsOk = rows.length > 0;
        fill(agentSel, rows.length ? rows.map(function (a) {
          // By id: the server resolves your own agent and one shared with you alike.
          return { value: a.id, label: a.name || a.slug || a.id };
        }) : [{ value: "", label: "You have no agents yet" }]);
        if (!rows.length) {
          note.textContent = "Create an agent first (Agents in the menu), or notify a URL instead.";
          note.hidden = false;
        }
      } catch (_) {
        fill(agentSel, [{ value: "", label: "Agents are not available here" }]);
        note.textContent = "Agent profiles are turned off on this instance — notify a URL instead.";
        note.hidden = false;
        var urlRadio = root.querySelector("input[name=aw-kind][value=url]");
        if (urlRadio) { urlRadio.checked = true; syncKind(); }
      }
    }

    function fillSurfaces(surfaces) {
      var items = ["agnes", "telegram", "slack"].filter(function (s) { return surfaces && surfaces[s]; })
        .map(function (s) { return { value: s, label: SURFACE_LABELS[s] }; });
      fill(deliverSel, items.length ? items : [{ value: "agnes", label: SURFACE_LABELS.agnes }]);
    }

    function fillChannels(channels) {
      if (!channelSel) return;
      var items = channels.map(function (c) { return { value: c.id, label: c.name + " — " + describeChannel(c) }; });
      items.push({ value: "__new", label: "New channel…" });
      fill(channelSel, items);
      if (!channels.length) channelSel.value = "__new";
      newBox.hidden = channelSel.value !== "__new";
    }
    if (channelSel) channelSel.addEventListener("change", function () { newBox.hidden = channelSel.value !== "__new"; });

    async function createChannel() {
      var k = kind();
      var payload = {
        name: q("#aw-name").value.trim(),
        target_kind: k,
        digest_minutes: parseInt(q("#aw-digest").value, 10) || 0,
      };
      if (!payload.name) throw new Error("Give the channel a name.");
      if (k === "url") {
        payload.url = q("#aw-url").value.trim();
        if (!payload.url) throw new Error("Enter the receiver's URL.");
      } else {
        payload.agent = agentSel.value;
        payload.instruction = q("#aw-instruction").value.trim();
        payload.deliver_to = deliverSel.value || "agnes";
        if (!payload.agent) throw new Error("Pick one of your agents.");
        if (!payload.instruction) throw new Error("Tell your agent what to do with each change.");
      }
      var res = await api("POST", CHANNELS, payload);
      if (!res.ok) throw new Error(await errorOf(res, "Could not create the channel"));
      var channel = await res.json();
      if (channel.secret && guide) {
        guide.open({ secret: channel.secret, title: "Channel created" });
      } else if (channel.secret && window.alertModal) {
        await window.alertModal({
          title: "Channel created — signing secret shown once",
          message: "This is the signing key: each delivery carries x-agnes-signature = sha256=HMAC-SHA256(secret, raw body). Store it now — it is shown only once:\n" + channel.secret,
        });
      }
      return channel;
    }

    submit.addEventListener("click", async function () {
      showErr(err, "");
      submit.disabled = true;
      try {
        var channelId = channelSel ? channelSel.value : "__new";
        if (channelId === "__new") channelId = (await createChannel()).id;
        if (mode === "watch") {
          var events = Array.prototype.slice.call(root.querySelectorAll("[data-aw-events] input:checked"))
            .map(function (i) { return i.value; });
          if (!events.length) throw new Error("Pick at least one kind of change.");
          var res = await api("POST", root.getAttribute("data-aw-watch-url"), { channel: channelId, events: events });
          if (!res.ok) throw new Error(await errorOf(res, "Could not watch this artifact"));
          toast("success", "You are watching this artifact");
        } else {
          toast("success", "Channel created");
        }
        await onDone();
      } catch (e) {
        showErr(err, e && e.message ? e.message : String(e));
      } finally {
        submit.disabled = false;
      }
    });

    syncKind();
    loadAgents();
    function startAgentChannel() {
      if (channelSel) channelSel.value = "__new";
      newBox.hidden = false;
      var agentRadio = root.querySelector("input[name=aw-kind][value=agent]");
      if (agentRadio) { agentRadio.checked = true; syncKind(); }
      root.scrollIntoView({ behavior: "smooth", block: "center" });
      q("#aw-name").focus();
    }

    return {
      fillChannels: fillChannels,
      fillSurfaces: fillSurfaces,
      startAgentChannel: startAgentChannel,
      agentsOk: function () { return agentsOk; },
    };
  }

  async function loadChannels() {
    var res = await api("GET", CHANNELS);
    if (!res.ok) throw new Error(await errorOf(res, "Could not load your channels"));
    return res.json();
  }

  // ── /artifacts/{id} — the Watch panel ────────────────────────────────────
  (function watchPanel() {
    var panel = document.getElementById("aw-panel");
    if (!panel) return;
    var base = panel.getAttribute("data-watches-url");
    var list = panel.querySelector("[data-aw-list]");
    var formRoot = panel.querySelector("[data-aw-form]");
    formRoot.setAttribute("data-aw-watch-url", base);
    var form = channelForm(formRoot, refresh);
    // A long watch list pages like every other list on the page
    // (js/detail_sections.js, "Show 10 more · Show all").
    function paginate() {
      if (window.AgnesDetailSections && list.id) window.AgnesDetailSections.paginate(list);
    }

    async function refresh() {
      try {
        var channels = await loadChannels();
        form.fillChannels(channels.data || []);
        form.fillSurfaces(channels.surfaces);
        var res = await api("GET", base);
        if (!res.ok) throw new Error(await errorOf(res, "Could not load your watches"));
        var rows = (await res.json()).data || [];
        // The page's Notifications header shows "N watches" (publications.js).
        document.dispatchEvent(new CustomEvent("artifact-watch:count", { detail: { count: rows.length } }));
        list.replaceChildren();
        if (!rows.length) {
          list.appendChild(el("li", "aw-note", "No notifications yet — add a URL or connect your agent."));
          paginate();
          return;
        }
        rows.forEach(function (w) {
          var li = el("li", "aw-item");
          var main = el("div", "aw-item__main");
          main.appendChild(el("span", "aw-item__title", w.channel_name));
          main.appendChild(document.createTextNode(" — " + (w.events || []).map(function (e) { return EVENT_LABELS[e] || e; }).join(", ")));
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
        paginate();
      } catch (e) {
        list.replaceChildren(el("li", "aw-err", e && e.message ? e.message : String(e)));
      }
    }
    var useAgent = document.querySelector("[data-aw-use-agent]");
    if (useAgent) useAgent.addEventListener("click", function () { form.startAgentChannel(); });
    refresh();
  })();

  // ── Artifact webhooks: "Send test" before the webhook is saved ───────────
  (function webhookTestUrl() {
    var btn = document.getElementById("pd-webhook-test-url");
    if (!btn) return;
    var input = document.getElementById("pd-webhook-url");
    var out = document.getElementById("pd-webhook-test-result");
    btn.addEventListener("click", async function () {
      var url = input.value.trim();
      out.className = "aw-result";
      if (!url) { out.classList.add("is-failed"); out.textContent = "Enter the receiver's URL first."; return; }
      btn.disabled = true;
      out.textContent = "Sending a test delivery…";
      try {
        var res = await api("POST", btn.getAttribute("data-test-url"), { url: url });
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

  // ── /me/artifact-watches ─────────────────────────────────────────────────
  (function watchesPage() {
    var page = document.getElementById("aw-page");
    if (!page) return;
    var chList = page.querySelector("[data-aw-channels]");
    var wList = page.querySelector("[data-aw-watches]");
    var form = channelForm(page.querySelector("[data-aw-form]"), refresh);

    function channelItem(c) {
      var li = el("li", "aw-item");
      var main = el("div", "aw-item__main");
      main.appendChild(el("span", "aw-item__title", c.name + (c.active ? "" : " (paused)")));
      main.appendChild(document.createTextNode(" — " + describeChannel(c) + " · " + (c.watch_count || 0) + " watched"));
      var st = statusLine(c);
      main.appendChild(el("span", "aw-item__meta" + (st.failed ? " is-failed" : ""), st.text));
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
            : out.job_id ? "Your agent is running — its answer will reach you like a real one."
            : "Delivered — HTTP " + out.status_code + " in " + out.duration_ms + " ms";
        } catch (e) {
          result.classList.add("is-failed");
          result.textContent = e.message;
        } finally {
          test.disabled = false;
        }
      });
      var toggle = button(c.active ? "Pause" : "Resume");
      toggle.addEventListener("click", async function () {
        var r = await api("PATCH", CHANNELS + "/" + encodeURIComponent(c.id), { active: !c.active });
        if (!r.ok) { toast("error", await errorOf(r, "Could not update the channel")); return; }
        refresh();
      });
      var remove = button("Remove");
      remove.addEventListener("click", async function () {
        var go = window.confirmModal
          ? await window.confirmModal({ title: "Remove this channel?", message: "Every watch that uses it stops too.", confirmText: "Remove" })
          : true;
        if (!go) return;
        var r = await api("DELETE", CHANNELS + "/" + encodeURIComponent(c.id));
        if (!r.ok) { toast("error", await errorOf(r, "Could not remove the channel")); return; }
        toast("success", "Channel removed");
        refresh();
      });
      actions.appendChild(test);
      actions.appendChild(toggle);
      actions.appendChild(remove);
      li.appendChild(actions);
      return li;
    }

    function watchItem(w) {
      var li = el("li", "aw-item");
      var main = el("div", "aw-item__main");
      var link = el("a", "aw-item__title", w.artifact_title || w.publication_id);
      link.href = "/artifacts/" + encodeURIComponent(w.publication_id);
      main.appendChild(link);
      main.appendChild(document.createTextNode(" → " + w.channel_name + " · " + (w.events || []).map(function (e) { return EVENT_LABELS[e] || e; }).join(", ")));
      var st = statusLine(w);
      main.appendChild(el("span", "aw-item__meta" + (w.last_status === "skipped" ? " is-failed" : ""), st.text));
      li.appendChild(main);
      var remove = button("Stop watching");
      remove.addEventListener("click", async function () {
        var r = await api("DELETE", "/api/artifacts/" + encodeURIComponent(w.publication_id) + "/watches/" + encodeURIComponent(w.id));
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
        var channels = await loadChannels();
        form.fillSurfaces(channels.surfaces);
        chList.replaceChildren();
        (channels.data || []).forEach(function (c) { chList.appendChild(channelItem(c)); });
        if (!(channels.data || []).length) chList.appendChild(el("li", "aw-note", "No channels yet — create one below."));
        var res = await api("GET", "/api/me/artifact-watches");
        if (!res.ok) throw new Error(await errorOf(res, "Could not load your watches"));
        var rows = (await res.json()).data || [];
        wList.replaceChildren();
        rows.forEach(function (w) { wList.appendChild(watchItem(w)); });
        if (!rows.length) wList.appendChild(el("li", "aw-note", "You are not watching any artifact. Open one and use its Watch panel."));
      } catch (e) {
        chList.replaceChildren(el("li", "aw-err", e && e.message ? e.message : String(e)));
      }
    }
    refresh();
  })();
})();
