(function () {
  "use strict";

  const view = document.getElementById("channel-view");
  if (!view) return;

  const params = new URLSearchParams(window.location.search);
  const threadParam = params.get("channel_thread");
  const channelParam = params.get("channel");
  const PAGE = 100;
  const FETCH_LIMIT = 200;
  const NEW_HIGHLIGHT_MS = 3000;
  const POLL_VISIBLE_MS = 3000;
  const POLL_HIDDEN_MS = 15000;
  const LIST_VISIBLE_MS = 15000;
  const LIST_HIDDEN_MS = 60000;
  const MAX_BACKOFF = 20;
  const MEMBERS_REFRESH_MS = 15000;
  const UNREAD_FROM_KEY = "agnes.channels.unreadFrom";
  const UNREAD_FROM_TTL_MS = 2 * 60 * 1000;
  const PANEL_WAIT_MS = 3000;

  const LOCKED = new Set([
    "channel_not_found",
    "thread_not_found",
    "not_a_member",
    "channel_scope_not_shared",
    "channel_sealed",
    "chat_access_denied",
    "chat_channels_disabled",
  ]);

  const REASONS = {
    channel_not_found: "This channel does not exist, or you are not a member of it.",
    thread_not_found: "This team topic does not exist, or you can no longer open it.",
    not_a_member: "You are not a member of this channel.",
    channel_scope_not_shared:
      "A member lost access to part of this channel's data, and so did you, so it is closed to you until that is fixed.",
    channel_sealed: "A restriction was added to data this channel uses, so its history is hidden from everyone.",
    chat_access_denied: "You no longer have chat access.",
    chat_channels_disabled: "Channels are switched off on this instance.",
    channel_archived: "This channel is archived and read-only.",
    channel_agent_unavailable: "The agent of this channel is not available.",
    agent_not_allowed_in_channels: "The agent's owner does not allow it in channels.",
    mention_requires_agent_access: "Only people who may run this agent can ask it. Ask its owner for access.",
    turn_running: "The agent is answering in this team topic. Mark it done when it has finished.",
    thread_limit_reached: "This channel already has the most open team topics allowed. Mark one done first.",
  };

  const CODE_TEXT = {
    channel_scope_not_shared: "a member lost access to part of the data",
    channel_sealed: "a restriction was added to the data",
    lease_expired: "it took too long",
    stopped: "someone stopped it",
    member_removed: "the person who asked left the channel",
    agent_not_allowed_in_channels: "the agent's owner withdrew permission",
    channel_archived: "the channel was archived",
    channel_deleted: "the channel was deleted",
    context_epoch_changed: "the rules for the channel's data changed while it was working",
    channel_agent_unavailable: "the agent became unavailable",
    mention_requires_agent_access: "the person who asked may no longer run the agent",
    chat_access_denied: "the person who asked lost chat access",
    chat_channels_disabled: "channels were switched off",
  };

  const NOTE_TEXT = {
    answer_withheld: "The agent's answer was withheld",
    turn_failed: "The agent could not finish its answer",
    turn_cancelled: "The agent's answer was cancelled",
    turn_refused: "The agent's answer was not published",
  };

  const POST_ERRORS = {
    channel_thread_busy: "The agent is answering another question in this team topic. Ask again when it has finished.",
    mention_requires_agent_access: "Only people who may run this agent can ask it. Ask its owner for access.",
    channel_scope_not_shared: "The agent is paused: a member lost access to part of this channel's data.",
    channel_sealed: "The agent is paused: a restriction was added to the channel's data.",
    agent_not_allowed_in_channels: "The agent's owner does not allow it in channels.",
    channel_agent_unavailable: "The agent of this channel is not available.",
    channel_archived: "This channel is archived and read-only.",
    thread_closed: "This team topic is done. Reopen it to post.",
    concurrency_cap: "You have too many agent runs going at once. Try again when one finishes.",
    chat_disabled: "This server cannot run agents right now.",
    channel_engine_unsupported: "This instance's chat engine cannot run agents in channels.",
    channel_tools_unavailable: "The tools agents use in channels are switched off on this instance.",
    message_too_long: "That message is too long.",
    message_empty: "Write a message first.",
  };

  const el = (id) => document.getElementById(id);
  const shell = view.closest(".cloud-chat-shell");
  const enc = encodeURIComponent;

  const S = {
    channelGen: 0,
    channelReady: null,
    threadGen: 0,
    channelId: null,
    channel: null,
    threads: [],
    closedThreads: null,
    closedOpen: false,
    threadId: null,
    thread: null,
    bySeq: new Map(),
    firstSeq: 0,
    fetchedTo: 0,
    seenTo: 0,
    observer: null,
    readSeq: 0,
    markedSeq: 0,
    newHighlightTimer: null,
    newFrom: null,
    newHighlight: false,
    marking: null,
    turn: null,
    threadClosed: false,
    locked: false,
    sending: null,
    pollingFor: null,
    pollFailures: 0,
    listFailures: 0,
    pollTimer: null,
    listTimer: null,
    railTimer: null,
    stopping: false,
    members: [],
    membersGen: -1,
    membersAt: 0,
    membersLoading: false,
    membersOpen: false,
    panelAgentId: null,
    panelAllowed: false,
    menu: { open: false, items: [], selected: 0, start: 0 },
  };

  class ApiFailure extends Error {
    constructor(status, code, detail) {
      super(code || "request_failed");
      this.status = status;
      this.code = code || "";
      this.detail = detail || {};
    }
  }

  async function api(method, path, body) {
    const init = { method, credentials: "same-origin", headers: { Accept: "application/json" } };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const response = await fetch(path, init);
    if (response.status === 204) return null;
    let payload = null;
    try {
      payload = await response.json();
    } catch (_) {
      payload = null;
    }
    if (!response.ok) {
      const detail = payload && payload.detail && typeof payload.detail === "object" ? payload.detail : {};
      throw new ApiFailure(response.status, detail.code || "", detail);
    }
    return payload;
  }

  function token() {
    return { c: S.channelGen, t: S.threadGen };
  }

  function freshChannel(tok) {
    return tok.c === S.channelGen;
  }

  function fresh(tok) {
    return tok.c === S.channelGen && tok.t === S.threadGen;
  }

  function agentName() {
    return (S.channel && (S.channel.agent_name || S.channel.agent_slug)) || "the agent";
  }

  function viewerId() {
    return (S.channel && S.channel.viewer_user_id) || null;
  }

  function isManager() {
    return !!S.channel && (S.channel.role === "owner" || S.channel.role === "manager");
  }

  function show(node, on) {
    node.hidden = !on;
  }

  function setText(node, text) {
    node.textContent = text || "";
    node.hidden = !text;
  }

  function clearChildren(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function reasonText(code, fallback) {
    return REASONS[code] || fallback || "Something went wrong. Try again.";
  }

  function formatTime(iso) {
    if (!iso) return "";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    const today = new Date();
    const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    if (date.toDateString() === today.toDateString()) return time;
    return `${date.toLocaleDateString([], { day: "numeric", month: "short" })} ${time}`;
  }

  function systemText(body) {
    const sep = String(body).indexOf(":");
    const kind = sep === -1 ? String(body) : String(body).slice(0, sep);
    const code = sep === -1 ? "" : String(body).slice(sep + 1);
    const lead = NOTE_TEXT[kind];
    if (!lead) return "The agent's answer was not published.";
    const why = CODE_TEXT[code];
    return why ? `${lead}: ${why}.` : `${lead}.`;
  }

  function stopTimers() {
    clearTimeout(S.pollTimer);
    clearTimeout(S.listTimer);
    clearTimeout(S.railTimer);
    S.pollTimer = null;
    S.listTimer = null;
    S.railTimer = null;
  }

  function makeObserver() {
    if (typeof IntersectionObserver !== "function") return null;
    const steps = [];
    for (let i = 0; i <= 20; i += 1) steps.push(i / 20);
    return new IntersectionObserver(
      (entries) => {
        let moved = false;
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const reachedEnd = entry.intersectionRect.bottom >= entry.boundingClientRect.bottom - 2;
          if (entry.intersectionRatio < 0.5 && !reachedEnd) continue;
          const seq = Number(entry.target.dataset.seq);
          if (seq > S.seenTo) {
            S.seenTo = seq;
            moved = true;
          }
        }
        if (moved) maybeMarkRead();
      },
      { root: el("cc-scroll"), threshold: steps }
    );
  }

  function resetThreadState() {
    S.threadGen += 1;
    clearTimeout(S.pollTimer);
    S.pollTimer = null;
    if (S.observer) S.observer.disconnect();
    S.observer = makeObserver();
    S.threadId = null;
    S.thread = null;
    S.bySeq = new Map();
    S.firstSeq = 0;
    S.fetchedTo = 0;
    S.seenTo = 0;
    S.readSeq = 0;
    S.markedSeq = 0;
    clearTimeout(S.newHighlightTimer);
    S.newHighlightTimer = null;
    S.newFrom = null;
    S.newHighlight = false;
    S.turn = null;
    S.threadClosed = false;
    S.pollFailures = 0;
    clearChildren(el("cc-messages"));
    show(el("cc-earlier"), false);
    show(el("cc-thread-head"), false);
    show(el("cc-composer"), false);
    show(el("cc-working"), false);
    setText(el("cc-error"), "");
    el("cc-input").value = "";
    closeMenu();
    el("cc-rename-input").value = "";
    closeRename();
  }

  function exitChannelMode() {
    if (!shell.classList.contains("is-channel") && view.hidden) return;
    S.channelGen += 1;
    S.locked = false;
    stopTimers();
    resetThreadState();
    S.channelId = null;
    S.channel = null;
    S.threads = [];
    S.closedThreads = null;
    S.closedOpen = false;
    S.listFailures = 0;
    S.sending = null;
    S.stopping = false;
    clearChildren(el("cc-thread-list"));
    clearChildren(el("cc-closed-list"));
    el("cc-empty").hidden = true;
    setText(el("cc-status"), "");
    setText(el("cc-thread-error"), "");
    shell.classList.remove("is-channel");
    view.hidden = true;
    if (window.railAgents && typeof window.railAgents.markActiveChannel === "function") {
      window.railAgents.markActiveChannel(null);
    }
    const settings = el("cc-settings");
    settings.hidden = true;
    settings.removeAttribute("href");
    syncUrl();
  }

  window.agnesChannels = { exit: exitChannelMode };

  function lock(code) {
    S.locked = true;
    S.channelGen += 1;
    S.threadGen += 1;
    stopTimers();
    S.threads = [];
    S.closedThreads = null;
    S.thread = null;
    S.threadId = null;
    S.bySeq = new Map();
    if (S.observer) S.observer.disconnect();
    clearChildren(el("cc-messages"));
    clearChildren(el("cc-thread-list"));
    clearChildren(el("cc-closed-list"));
    show(el("cc-earlier"), false);
    show(el("cc-thread-head"), false);
    show(el("cc-composer"), false);
    show(el("cc-working"), false);
    show(el("cc-new-thread"), false);
    show(el("cc-closed-toggle"), false);
    show(el("cc-settings"), code !== "channel_not_found" && code !== "not_a_member" && !!S.channelId);
    el("cc-input").value = "";
    setText(el("cc-error"), "");
    setText(el("cc-thread-error"), "");
    const empty = el("cc-empty");
    empty.textContent = reasonText(code);
    empty.hidden = false;
    setText(el("cc-status"), "");
    refreshRailSoon();
  }

  function handleLock(err) {
    if (err instanceof ApiFailure && LOCKED.has(err.code) && !(err.detail && err.detail.message)) {
      lock(err.code);
      return true;
    }
    return false;
  }

  function showFailure(err) {
    if (handleLock(err)) return;
    setText(el("cc-error"), reasonText(err instanceof ApiFailure ? err.code : "", "Could not load this channel. Try again."));
  }

  function refreshRail() {
    if (window.railAgents && typeof window.railAgents.reloadChannels === "function") {
      window.railAgents.reloadChannels();
    }
  }

  function refreshRailSoon() {
    clearTimeout(S.railTimer);
    S.railTimer = setTimeout(refreshRail, 400);
  }

  function paintStatus() {
    const channel = S.channel;
    const banner = el("cc-status");
    banner.classList.remove("is-sealed");
    if (!channel) return setText(banner, "");
    let text = "";
    if (channel.status === "sealed") {
      text = "A restriction was added to data this channel uses. Its history is hidden from everyone and the agent is paused.";
      banner.classList.add("is-sealed");
      if (isManager() && channel.sealed_items && channel.sealed_items.length) {
        text += ` Restricted: ${channel.sealed_items.join(", ")}.`;
      }
    } else if (channel.status === "blocked") {
      text = "A member lost access to part of this channel's data, so the agent is paused for everyone.";
      if (isManager() && channel.problems && channel.problems.length) {
        const who = channel.problems.map((p) => `${p.email || p.user_id}${p.items && p.items.length ? ` (${p.items.join(", ")})` : ""}`);
        text += ` Fix it by restoring access or removing: ${who.join("; ")}.`;
      }
    } else if (channel.status === "agent_unavailable") {
      text = reasonText(channel.ask_agent_refusal, "The agent of this channel is not available.");
    } else if (channel.status === "archived") {
      text = "This channel is archived and read-only.";
    }
    setText(banner, text);
  }

  function agentPanelOn() {
    return !!document.querySelector('[data-agnes-island="agent-panel"]');
  }

  function openAgentPanel(agentId) {
    const send = () => document.dispatchEvent(new CustomEvent("agnes:agent-panel-open", { detail: { agentId } }));
    const ready = () => !!document.querySelector('[data-agnes-island="agent-panel"][data-ready]');
    if (ready()) return send();
    let waited = 0;
    const timer = setInterval(() => {
      waited += 100;
      if (ready() || waited >= PANEL_WAIT_MS) {
        clearInterval(timer);
        send();
      }
    }, 100);
  }

  function paintAgentLabel() {
    const node = el("cc-agent");
    clearChildren(node);
    const channel = S.channel;
    if (!channel) {
      node.hidden = true;
      return;
    }
    node.appendChild(document.createTextNode("Channel with "));
    if (agentPanelOn() && S.panelAllowed && S.panelAgentId === channel.agent_id) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "cc-agent-link";
      button.textContent = agentName();
      button.addEventListener("click", () => openAgentPanel(channel.agent_id));
      node.appendChild(button);
    } else {
      const name = document.createElement("span");
      name.title = "Agent in this channel";
      name.textContent = agentName();
      node.appendChild(name);
    }
    node.hidden = false;
  }

  async function probeAgentPanel(tok) {
    const agentId = S.channel && S.channel.agent_id;
    if (!agentId || !agentPanelOn()) return;
    let allowed = false;
    try {
      await api("GET", `/api/v1/agents/${enc(agentId)}/panel`);
      allowed = true;
    } catch (_) {
      allowed = false;
    }
    if (!freshChannel(tok)) return;
    S.panelAgentId = agentId;
    S.panelAllowed = allowed;
    paintAgentLabel();
  }

  function memberName(member) {
    return member.name || localPart(member.email) || "Member";
  }

  function personInitials(name) {
    const words = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!words.length) return "?";
    const letters = words.length === 1 ? [...words[0]].slice(0, 2) : [[...words[0]][0], [...words[words.length - 1]][0]];
    return letters.join("").toUpperCase();
  }

  function avatarNode(name, agent) {
    const node = document.createElement("span");
    node.className = agent ? "cc-av is-agent" : "cc-av";
    node.setAttribute("aria-hidden", "true");
    node.textContent = personInitials(name);
    return node;
  }

  function closeMembers() {
    S.membersOpen = false;
    show(el("cc-members-pop"), false);
    el("cc-members").setAttribute("aria-expanded", "false");
  }

  function paintMembers() {
    const button = el("cc-members");
    const people = S.members;
    if (!S.channel || S.membersGen !== S.channelGen || !people.length) {
      show(button, false);
      closeMembers();
      return;
    }
    const me = viewerId();
    const ordered = [...people].sort((a, b) => (b.user_id === me) - (a.user_id === me));
    const names = ordered.map((m) => (m.user_id === me ? "You" : memberName(m)));
    const alone = people.length <= 1;
    clearChildren(button);
    ordered.slice(0, 4).forEach((m, i) => button.appendChild(avatarNode(names[i], false)));
    const label = document.createElement("span");
    label.className = "cc-members-label";
    label.textContent = alone
      ? "Only you so far"
      : `${names.slice(0, 3).join(", ")}${names.length > 3 ? ` +${names.length - 3}` : ""} · ${names.length} people`;
    button.appendChild(label);
    button.setAttribute("aria-label", `People in this channel: ${names.join(", ")}`);
    show(button, true);
    const list = el("cc-members-list");
    clearChildren(list);
    ordered.forEach((m, i) => {
      const li = document.createElement("li");
      li.className = "cc-members-row";
      li.dataset.search = foldText(`${names[i]} ${memberName(m)} ${m.email || ""} ${m.role || ""}`);
      li.appendChild(avatarNode(names[i], false));
      const text = document.createElement("span");
      text.className = "cc-members-text";
      const name = document.createElement("span");
      name.className = "cc-members-name";
      name.textContent = names[i] === "You" ? `You (${memberName(m)})` : names[i];
      text.appendChild(name);
      const detail = document.createElement("span");
      detail.className = "cc-members-detail";
      detail.textContent = [m.email, m.role].filter(Boolean).join(" · ");
      text.appendChild(detail);
      li.appendChild(text);
      list.appendChild(li);
    });
    const filter = el("cc-members-filter");
    show(filter, people.length > 6);
    if (people.length <= 6) filter.value = "";
    applyMembersFilter();
    const add = el("cc-members-add");
    add.href = `/channels/${enc(S.channel.id)}/settings`;
    show(add, alone && isManager());
  }

  function applyMembersFilter() {
    const terms = foldText(el("cc-members-filter").value).split(/\s+/).filter(Boolean);
    for (const row of el("cc-members-list").children) {
      row.hidden = !terms.every((term) => (row.dataset.search || "").includes(term));
    }
  }

  function toggleMembers() {
    if (S.membersOpen) return closeMembers();
    S.membersOpen = true;
    show(el("cc-members-pop"), true);
    loadMembers(token());
    el("cc-members").setAttribute("aria-expanded", "true");
  }

  function paintHeader() {
    const channel = S.channel;
    paintAgentLabel();
    paintMembers();
    el("cc-title").textContent = channel ? channel.name : "";
    const settings = el("cc-settings");
    if (channel) {
      settings.href = `/channels/${enc(channel.id)}/settings`;
      settings.hidden = false;
    } else {
      settings.hidden = true;
    }
    paintStatus();
  }

  function unreadOf(thread) {
    return thread.id !== S.threadId && thread.unread > 0;
  }

  function threadButton(thread) {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "cc-thread-row";
    button.dataset.threadId = thread.id;
    const label = document.createElement("span");
    label.className = "cc-thread-label";
    label.textContent = thread.title;
    button.appendChild(label);
    const unread = unreadOf(thread);
    if (unread) {
      const dot = document.createElement("span");
      dot.className = "cc-dot";
      dot.setAttribute("aria-hidden", "true");
      button.appendChild(dot);
    }
    const busy = thread.turn && thread.turn.status === "running";
    button.setAttribute(
      "aria-label",
      `${thread.title}${unread ? ", unread messages" : ""}${busy ? ", the agent is answering" : ""}`
    );
    if (thread.id === S.threadId) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => selectThread(thread.id));
    li.appendChild(button);
    return li;
  }

  function paintThreads() {
    const list = el("cc-thread-list");
    clearChildren(list);
    for (const thread of S.threads) list.appendChild(threadButton(thread));
    const closedList = el("cc-closed-list");
    clearChildren(closedList);
    if (S.closedOpen && S.closedThreads) {
      for (const thread of S.closedThreads) closedList.appendChild(threadButton(thread));
      if (!S.closedThreads.length) {
        const none = document.createElement("li");
        none.className = "cc-help";
        none.textContent = "No done team topics.";
        closedList.appendChild(none);
      }
    }
    closedList.hidden = !S.closedOpen;
    el("cc-closed-toggle").setAttribute("aria-expanded", S.closedOpen ? "true" : "false");
  }

  async function loadThreads(tok) {
    const open = await api("GET", `/api/v1/chat-channels/${enc(S.channelId)}/threads?include_closed=false`);
    if (!freshChannel(tok)) return false;
    S.threads = open.data || [];
    if (S.closedOpen) {
      const all = await api("GET", `/api/v1/chat-channels/${enc(S.channelId)}/threads?include_closed=true`);
      if (!freshChannel(tok)) return false;
      S.closedThreads = (all.data || []).filter((t) => t.closed_at);
    }
    setText(el("cc-thread-error"), "");
    paintThreads();
    return true;
  }

  async function refreshChannelAndThreads() {
    const tok = token();
    const channel = await api("GET", `/api/v1/chat-channels/${enc(S.channelId)}`);
    if (!freshChannel(tok)) return;
    S.channel = channel;
    paintHeader();
    paintComposer();
    if (S.membersOpen || (typeof channel.member_count === "number" && channel.member_count !== S.members.length)) {
      loadMembers(tok);
    }
    const loaded = await loadThreads(tok);
    if (loaded && !S.threadId && S.threads.length && !S.locked) await selectThread(S.threads[0].id, false);
  }

  function listDelay() {
    const base = document.visibilityState === "visible" ? LIST_VISIBLE_MS : LIST_HIDDEN_MS;
    const factor = S.listFailures ? Math.min(2 ** S.listFailures, MAX_BACKOFF) : 1;
    return Math.round(base * factor * (0.8 + Math.random() * 0.4));
  }

  function scheduleList() {
    clearTimeout(S.listTimer);
    if (S.locked || !S.channelId) return;
    const tok = token();
    S.listTimer = setTimeout(async () => {
      if (!freshChannel(tok)) return;
      try {
        await refreshChannelAndThreads();
        S.listFailures = 0;
      } catch (err) {
        if (!freshChannel(tok)) return;
        if (handleLock(err)) return;
        S.listFailures += 1;
      }
      if (freshChannel(tok)) scheduleList();
    }, listDelay());
  }

  function pollDelay() {
    const base = document.visibilityState === "visible" ? POLL_VISIBLE_MS : POLL_HIDDEN_MS;
    const factor = S.pollFailures ? Math.min(2 ** S.pollFailures, MAX_BACKOFF) : 1;
    return Math.round(base * factor * (0.8 + Math.random() * 0.4));
  }

  function schedulePoll() {
    clearTimeout(S.pollTimer);
    if (S.locked || !S.threadId) return;
    S.pollTimer = setTimeout(poll, pollDelay());
  }

  function turnKey(turn) {
    return turn ? `${turn.id}:${turn.status}` : "";
  }

  function stateMoved(state) {
    return (
      Number(state.last_seq || 0) > S.fetchedTo ||
      !!state.thread_closed !== S.threadClosed ||
      turnKey(state.turn) !== turnKey(S.turn)
    );
  }

  function advanceFetched(page) {
    const rows = page.data || [];
    for (const row of rows) S.fetchedTo = Math.max(S.fetchedTo, Number(row.seq));
    if (!page.has_more) S.fetchedTo = Math.max(S.fetchedTo, Number(page.last_seq || 0));
  }

  async function fetchNew(tok) {
    let more = true;
    while (more) {
      const page = await api(
        "GET",
        `/api/v1/chat-channel-threads/${enc(S.threadId)}/messages?after_seq=${S.fetchedTo}&limit=${FETCH_LIMIT}`
      );
      if (!fresh(tok)) return false;
      if (S.channelReady) await S.channelReady;
      if (!fresh(tok)) return false;
      applyPage(page);
      advanceFetched(page);
      more = !!page.has_more;
    }
    return true;
  }

  async function poll() {
    if (S.locked || !S.threadId) return;
    const tok = token();
    if (S.pollingFor === tok.t) return;
    S.pollingFor = tok.t;
    try {
      const state = await api("GET", `/api/v1/chat-channel-threads/${enc(S.threadId)}/state`);
      if (!fresh(tok)) return;
      if (stateMoved(state)) {
        if (!(await fetchNew(tok))) return;
      } else {
        S.readSeq = Math.max(S.readSeq, state.read_seq || 0);
      }
      S.pollFailures = 0;
    } catch (err) {
      if (!fresh(tok)) return;
      if (handleLock(err)) return;
      S.pollFailures += 1;
    } finally {
      if (S.pollingFor === tok.t) S.pollingFor = null;
      if (fresh(tok)) schedulePoll();
    }
    maybeMarkRead();
  }

  function pollSoon() {
    clearTimeout(S.pollTimer);
    S.pollTimer = setTimeout(poll, 150);
  }

  function nearBottom() {
    const box = el("cc-scroll");
    return box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  }

  function scrollToBottom() {
    const box = el("cc-scroll");
    box.scrollTop = box.scrollHeight;
  }

  const MENTION_IN_TEXT =
    /(?<![\p{L}\p{N}_@.])@((?:[\p{L}\p{N}_.+-]|(?<=[\p{L}\p{N}_])'(?=[\p{L}\p{N}_]))+(?:@[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)+)?)(?![\p{L}\p{N}_@＠+-]|\.[\p{L}\p{N}_]|'[\p{L}\p{N}_])/gu;

  function mentionTargets() {
    const targets = new Map();
    const counts = new Map();
    S.members.forEach((m) => {
      const key = localPart(m.email);
      counts.set(key, (counts.get(key) || 0) + 1);
    });
    S.members.forEach((m) => {
      if (!m.email) return;
      targets.set(String(m.email).toLowerCase(), "person");
      const local = localPart(m.email);
      if (counts.get(local) === 1) targets.set(local, "person");
    });
    const slug = S.channel && S.channel.agent_slug;
    if (slug) targets.set(String(slug).toLowerCase(), "agent");
    return targets;
  }

  function fillPersonBody(body, text) {
    clearChildren(body);
    const targets = mentionTargets();
    let last = 0;
    for (const found of String(text).matchAll(MENTION_IN_TEXT)) {
      const handle = found[1].replace(/\.+$/u, "");
      const kind = handle ? targets.get(handle.toLowerCase()) : undefined;
      if (!kind) continue;
      const start = found.index;
      if (start > last) body.appendChild(document.createTextNode(text.slice(last, start)));
      const chip = document.createElement("span");
      chip.className = `cc-mention is-${kind}`;
      chip.title = kind === "agent" ? "Agent" : "Person";
      chip.textContent = `@${handle}`;
      body.appendChild(chip);
      last = start + 1 + handle.length;
    }
    if (last < text.length) body.appendChild(document.createTextNode(text.slice(last)));
  }

  function repaintMentions() {
    for (const node of el("cc-messages").querySelectorAll(".cc-msg.is-person")) {
      const message = S.bySeq.get(Number(node.dataset.seq));
      const body = node.querySelector(".cc-msg-body");
      if (message && body) fillPersonBody(body, message.body);
    }
  }

  function renderMessage(message) {
    const li = document.createElement("li");
    li.dataset.seq = String(message.seq);
    const kind = message.author_kind;
    li.className = `cc-msg is-${kind}`;
    if (kind === "system") {
      const note = document.createElement("div");
      note.className = "cc-msg-body";
      note.textContent = systemText(message.body);
      li.appendChild(note);
      return li;
    }
    const meta = document.createElement("div");
    meta.className = "cc-msg-meta";
    const author = document.createElement("span");
    author.className = "cc-msg-author";
    if (kind === "agent") author.textContent = message.agent_name || agentName();
    else if (message.author_user_id && message.author_user_id === viewerId()) author.textContent = "You";
    else author.textContent = message.author_name || "Someone";
    meta.appendChild(author);
    const time = document.createElement("span");
    time.textContent = formatTime(message.created_at);
    meta.appendChild(time);
    li.appendChild(meta);
    const body = document.createElement("div");
    body.className = kind === "agent" ? "cc-msg-body msg-body" : "cc-msg-body";
    if (kind === "agent" && window.AgnesMarkdown) body.innerHTML = window.AgnesMarkdown.render(message.body);
    else fillPersonBody(body, message.body);
    li.appendChild(body);
    return li;
  }

  function markNewMessages(fromSeq) {
    if (fromSeq !== undefined) {
      S.newFrom = fromSeq;
      S.newHighlight = true;
      clearTimeout(S.newHighlightTimer);
      S.newHighlightTimer = setTimeout(() => {
        S.newHighlight = false;
        for (const node of el("cc-messages").querySelectorAll(".cc-msg.is-new")) node.classList.remove("is-new");
      }, NEW_HIGHLIGHT_MS);
    }
    if (S.newFrom === null) return;
    const list = el("cc-messages");
    const mine = viewerId();
    for (const old of list.querySelectorAll(".cc-new-divider")) old.remove();
    let first = null;
    for (const node of list.children) {
      const seq = Number(node.dataset.seq);
      const message = S.bySeq.get(seq);
      if (!message || seq <= S.newFrom || message.author_kind === "system") continue;
      if (message.author_user_id && message.author_user_id === mine) continue;
      if (S.newHighlight) node.classList.add("is-new");
      if (!first) first = node;
    }
    if (!first) return;
    const divider = document.createElement("li");
    divider.className = "cc-new-divider";
    divider.setAttribute("role", "separator");
    const boundaryLoaded = S.firstSeq <= S.newFrom + 1;
    const firstMessage = S.bySeq.get(Number(first.dataset.seq));
    const since = firstMessage ? formatTime(firstMessage.created_at) : "";
    divider.textContent = boundaryLoaded ? (since ? `New since ${since}` : "New") : "New · more unread above";
    list.insertBefore(divider, boundaryLoaded ? first : list.firstElementChild);
  }

  function addMessages(incoming) {
    const list = el("cc-messages");
    const stick = nearBottom();
    const fresh_ = incoming
      .filter((m) => !S.bySeq.has(m.seq))
      .sort((a, b) => a.seq - b.seq);
    if (!fresh_.length) return false;
    for (const message of fresh_) {
      S.bySeq.set(message.seq, message);
      const node = renderMessage(message);
      let before = null;
      for (const child of list.children) {
        if (Number(child.dataset.seq) > message.seq) {
          before = child;
          break;
        }
      }
      list.insertBefore(node, before);
      if (S.observer) S.observer.observe(node);
    }
    const seqs = [...S.bySeq.keys()];
    S.firstSeq = Math.min(...seqs);
    if (!S.observer) S.seenTo = Math.max(...seqs);
    paintEarlier();
    if (stick) scrollToBottom();
    return true;
  }

  function paintEarlier() {
    const button = el("cc-earlier");
    if (S.firstSeq <= 1) return show(button, false);
    const gap = S.readSeq + 1 < S.firstSeq ? S.firstSeq - 1 - S.readSeq : 0;
    button.textContent = gap > 0 ? `Load earlier messages (${gap} unread above)` : "Load earlier messages";
    show(button, true);
  }

  function applyPage(page) {
    S.readSeq = Math.max(S.readSeq, page.read_seq || 0);
    S.threadClosed = !!page.thread_closed;
    S.turn = page.turn && page.turn.status === "running" ? page.turn : null;
    addMessages(page.data || []);
    paintWorking();
    paintComposer();
    paintThreadHead();
  }

  function paintWorking() {
    const box = el("cc-working");
    const turn = S.turn;
    if (!turn) return show(box, false);
    const who = turn.actor_user_id === viewerId() ? "You" : turn.actor_name || "A member";
    el("cc-working-text").textContent = `${who} asked ${agentName()}. It is working on an answer and will post it here when it is finished.`;
    const canStop = turn.actor_user_id === viewerId() || isManager();
    show(el("cc-stop"), canStop);
    el("cc-stop").disabled = S.stopping;
    show(box, true);
  }

  function paintThreadHead() {
    const thread = S.thread;
    if (!thread) return show(el("cc-thread-head"), false);
    el("cc-thread-title").textContent = thread.title;
    const closeButton = el("cc-close-thread");
    closeButton.textContent = S.threadClosed ? "Reopen" : "Mark done";
    const archived = S.channel && S.channel.status === "archived";
    closeButton.disabled = !!archived;
    el("cc-rename-open").disabled = !!archived;
    show(el("cc-thread-head"), true);
  }

  function askState() {
    const channel = S.channel;
    if (!channel) return { allowed: false, reason: "" };
    if (S.turn) return { allowed: false, reason: "The agent is answering in this team topic." };
    if (S.threadClosed) return { allowed: false, reason: "This team topic is done." };
    if (channel.can_ask_agent === false) {
      const code = channel.ask_agent_refusal;
      if (code === "channel_scope_not_shared") {
        return { allowed: false, reason: "The agent is paused: a member lost access to part of this channel's data." };
      }
      if (code === "channel_sealed") {
        return { allowed: false, reason: "The agent is paused: a restriction was added to the channel's data." };
      }
      return { allowed: false, reason: reasonText(code, "You cannot ask the agent right now.") };
    }
    return { allowed: true, reason: "" };
  }

  function paintComposer() {
    const composer = el("cc-composer");
    const channel = S.channel;
    if (!channel || !S.thread || S.locked) return show(composer, false);
    const archived = channel.status === "archived";
    const input = el("cc-input");
    input.disabled = archived || S.threadClosed;
    input.placeholder = archived
      ? "This channel is archived."
      : S.threadClosed
        ? "This team topic is done. Reopen it to post."
        : "Write a message";
    const state = askState();
    const slug = channel.agent_slug;
    el("cc-ask-help").textContent = state.allowed
      ? slug
        ? `Type @ to ask ${agentName()} or to mention a teammate.`
        : "Type @ to mention a teammate."
      : state.reason;
    el("cc-send").disabled = !!S.sending || archived || S.threadClosed;
    show(composer, true);
  }

  function markTarget() {
    if (S.firstSeq > S.readSeq + 1) return 0;
    let contiguous = S.firstSeq;
    while (S.bySeq.has(contiguous + 1)) contiguous += 1;
    return Math.min(contiguous, S.seenTo);
  }

  async function markRead(target) {
    if (S.marking) return;
    const tok = token();
    S.marking = tok.t;
    let marked = false;
    try {
      const result = await api("POST", `/api/v1/chat-channel-threads/${enc(S.threadId)}/read`, { seq: target });
      if (!fresh(tok)) return;
      marked = true;
      if (window.top === window) clearUnreadFrom(S.threadId);
      S.readSeq = Math.max(S.readSeq, result.read_seq);
      S.markedSeq = Math.max(S.markedSeq, target);
      for (const list of [S.threads, S.closedThreads || []]) {
        for (const thread of list) {
          if (thread.id === S.threadId) thread.unread = result.unread;
        }
      }
      paintThreads();
      paintEarlier();
      refreshRailSoon();
    } catch (err) {
      if (!fresh(tok)) return;
      handleLock(err);
    } finally {
      if (S.marking === tok.t) S.marking = null;
    }
    if (marked && fresh(tok)) maybeMarkRead();
  }

  function maybeMarkRead() {
    if (S.locked || !S.threadId || !S.bySeq.size) return;
    if (document.visibilityState !== "visible" || view.hidden) return;
    const target = markTarget();
    if (target <= S.readSeq || target <= S.markedSeq) return;
    markRead(target);
  }

  async function loadEarlier() {
    if (S.locked || !S.threadId || S.firstSeq <= 1) return;
    const tok = token();
    const upto = S.firstSeq - 1;
    const after = Math.max(0, upto - PAGE);
    const button = el("cc-earlier");
    button.disabled = true;
    const box = el("cc-scroll");
    const previousHeight = box.scrollHeight;
    try {
      const page = await api(
        "GET",
        `/api/v1/chat-channel-threads/${enc(S.threadId)}/messages?after_seq=${after}&limit=${upto - after}`
      );
      if (!fresh(tok)) return;
      addMessages(page.data || []);
      markNewMessages();
      box.scrollTop += box.scrollHeight - previousHeight;
      maybeMarkRead();
    } catch (err) {
      if (!fresh(tok)) return;
      if (!handleLock(err)) setText(el("cc-error"), "Could not load earlier messages. Try again.");
    } finally {
      button.disabled = false;
    }
  }

  function syncUrl() {
    try {
      const url = new URL(window.location.href);
      url.searchParams.delete("channel");
      url.searchParams.delete("channel_thread");
      if (S.channelId) url.searchParams.delete("session");
      if (S.threadId) url.searchParams.set("channel_thread", S.threadId);
      else if (S.channelId) url.searchParams.set("channel", S.channelId);
      window.history.replaceState({}, "", url.toString());
    } catch (_) {
      return;
    }
  }

  function unreadFromStore() {
    try {
      const parsed = JSON.parse(window.localStorage.getItem(UNREAD_FROM_KEY) || "{}");
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function freshUnreadFrom(threadId) {
    const entry = unreadFromStore()[threadId];
    if (!entry || typeof entry.from !== "number" || Date.now() - Number(entry.at) > UNREAD_FROM_TTL_MS) return null;
    return entry.from;
  }

  function clearUnreadFrom(threadId) {
    try {
      const store = unreadFromStore();
      if (!(threadId in store)) return;
      delete store[threadId];
      window.localStorage.setItem(UNREAD_FROM_KEY, JSON.stringify(store));
    } catch (_) {
      return;
    }
  }

  function rememberUnreadFrom(threadId, from) {
    try {
      const now = Date.now();
      const kept = {};
      for (const [id, entry] of Object.entries(unreadFromStore())) {
        if (entry && now - Number(entry.at) <= UNREAD_FROM_TTL_MS) kept[id] = entry;
      }
      const existing = kept[threadId];
      if (!existing || existing.from > from) kept[threadId] = { from, at: now };
      window.localStorage.setItem(UNREAD_FROM_KEY, JSON.stringify(kept));
    } catch (_) {
      return;
    }
  }

  async function selectThread(threadId, deepLink = false, prefetched = null) {
    if (S.locked) return;
    resetThreadState();
    S.threadId = threadId;
    el("cc-empty").hidden = true;
    paintThreads();
    syncUrl();
    const tok = token();
    try {
      const thread = prefetched || (await api("GET", `/api/v1/chat-channel-threads/${enc(threadId)}`));
      if (!fresh(tok)) return;
      S.thread = thread;
      S.threadClosed = !!thread.closed_at;
      S.readSeq = thread.read_seq || 0;
      S.fetchedTo = Math.max(0, Number(thread.message_count || 0) - PAGE);
      let unreadFrom = S.readSeq;
      if (Number(thread.message_count || 0) > S.readSeq) rememberUnreadFrom(thread.id, S.readSeq);
      if (deepLink) {
        const remembered = freshUnreadFrom(thread.id);
        if (remembered !== null && remembered < unreadFrom) unreadFrom = remembered;
      }
      if (!(await fetchNew(tok))) return;
      markNewMessages(unreadFrom);
      scrollToBottom();
      paintThreads();
      maybeMarkRead();
      schedulePoll();
    } catch (err) {
      if (!fresh(tok)) return;
      showFailure(err);
    }
  }

  function showNoThreads() {
    const empty = el("cc-empty");
    empty.textContent = "No team topics yet. Start one in the Team topics list to begin talking with your team.";
    empty.hidden = false;
  }

  async function openChannel(channelId, preferThreadId, prefetchedThread = null) {
    S.locked = false;
    document.dispatchEvent(new CustomEvent("agnes:agent-panel-close"));
    S.channelGen += 1;
    S.members = [];
    el("cc-members-filter").value = "";
    S.membersGen = -1;
    S.membersAt = 0;
    S.membersLoading = false;
    S.panelAgentId = null;
    S.panelAllowed = false;
    closeMembers();
    closeMenu();
    stopTimers();
    resetThreadState();
    S.channelId = channelId;
    S.channel = null;
    S.channelReady = null;
    S.threads = [];
    S.closedThreads = null;
    S.closedOpen = false;
    el("cc-empty").hidden = true;
    clearChildren(el("cc-thread-list"));
    clearChildren(el("cc-closed-list"));
    show(el("cc-new-thread"), true);
    show(el("cc-closed-toggle"), true);
    shell.classList.add("is-channel");
    view.hidden = false;
    setText(el("cc-error"), "");
    setText(el("cc-thread-error"), "");
    if (window.railAgents && typeof window.railAgents.markActive === "function") {
      window.railAgents.markActive(null);
    }
    if (window.railAgents && typeof window.railAgents.markActiveChannel === "function") {
      window.railAgents.markActiveChannel(channelId);
    }
    syncUrl();
    paintHeader();
    const tok = token();
    try {
      const channelP = api("GET", `/api/v1/chat-channels/${enc(channelId)}`).then((channel) => {
        if (!freshChannel(tok)) return false;
        S.channel = channel;
        paintHeader();
        paintMembers();
        paintComposer();
        probeAgentPanel(tok);
        return true;
      });
      S.channelReady = channelP;
      let threadsError = null;
      const threadsP = loadThreads(tok).catch((err) => {
        threadsError = err;
        return false;
      });
      const reportThreadsError = () => {
        if (!threadsError || !freshChannel(tok) || handleLock(threadsError)) return;
        setText(el("cc-thread-error"), "Could not load team topics. Try again.");
        scheduleList();
      };
      loadMembers(tok);
      if (preferThreadId) {
        const selectP = selectThread(preferThreadId, true, prefetchedThread);
        const [channelOk, loaded] = await Promise.all([channelP, threadsP, selectP]);
        reportThreadsError();
        if (!channelOk || !loaded) return;
        scheduleList();
        return;
      }
      const [channelOk, loaded] = await Promise.all([channelP, threadsP]);
      reportThreadsError();
      if (!channelOk || !loaded) return;
      scheduleList();
      const pick = S.threads.length ? S.threads[0].id : null;
      if (pick) await selectThread(pick, false);
      else {
        syncUrl();
        showNoThreads();
      }
    } catch (err) {
      if (!freshChannel(tok)) return;
      resetThreadState();
      showFailure(err);
    }
  }

  async function createThread(event) {
    event.preventDefault();
    if (S.locked || !S.channelId) return;
    const input = el("cc-new-thread-title");
    const title = input.value.trim();
    if (!title) return;
    const tok = token();
    setText(el("cc-thread-error"), "");
    try {
      const thread = await api("POST", `/api/v1/chat-channels/${enc(S.channelId)}/threads`, { title });
      if (!freshChannel(tok)) return;
      input.value = "";
      await loadThreads(tok);
      await selectThread(thread.id);
    } catch (err) {
      if (!freshChannel(tok)) return;
      if (handleLock(err)) return;
      setText(
        el("cc-thread-error"),
        reasonText(err instanceof ApiFailure ? err.code : "", "Could not start the team topic. Try again.")
      );
    }
  }

  async function patchThread(payload, failure, threadId = S.threadId) {
    if (S.locked || !threadId || threadId !== S.threadId) return null;
    const tok = token();
    setText(el("cc-error"), "");
    try {
      const updated = await api("PATCH", `/api/v1/chat-channel-threads/${enc(threadId)}`, payload);
      if (!fresh(tok)) return null;
      S.thread = updated;
      S.threadClosed = !!updated.closed_at;
      await loadThreads(tok);
      paintThreadHead();
      paintComposer();
      return updated;
    } catch (err) {
      if (!fresh(tok)) return null;
      if (!handleLock(err)) {
        setText(el("cc-error"), reasonText(err instanceof ApiFailure ? err.code : "", failure));
      }
      return null;
    }
  }

  function postErrorText(err, saved) {
    const code = err instanceof ApiFailure ? err.code : "";
    const base = POST_ERRORS[code] || "The message could not be sent. Try again.";
    return saved ? `Your message was posted. ${base}` : base;
  }

  function savedMessage(raw) {
    return {
      id: raw.id,
      thread_id: raw.thread_id,
      seq: Number(raw.seq),
      author_kind: raw.author_kind,
      author_user_id: raw.author_user_id || null,
      author_name: raw.author_name || null,
      body: raw.body,
      mentions_agent: !!raw.mentions_agent,
      turn_id: raw.turn_id || null,
      created_at: raw.created_at,
    };
  }

  async function send(event) {
    event.preventDefault();
    if (S.locked || !S.threadId || S.sending !== null) return;
    const input = el("cc-input");
    const text = input.value.trim();
    if (!text) return;
    const tok = token();
    S.sending = tok.t;
    paintComposer();
    setText(el("cc-error"), "");
    try {
      const result = await api("POST", `/api/v1/chat-channel-threads/${enc(S.threadId)}/messages`, { text });
      if (!fresh(tok)) return;
      input.value = "";
      closeMenu();
      addMessages([savedMessage(result.message)]);
      if (result.turn) {
        S.turn = { ...result.turn, actor_name: null };
        paintWorking();
      }
      pollSoon();
    } catch (err) {
      if (!fresh(tok)) return;
      if (handleLock(err)) return;
      const saved = err instanceof ApiFailure && err.detail && err.detail.message;
      if (saved) {
        input.value = "";
        closeMenu();
        addMessages([savedMessage(err.detail.message)]);
        pollSoon();
      }
      setText(el("cc-error"), postErrorText(err, !!saved));
    } finally {
      if (S.sending === tok.t) S.sending = null;
      if (fresh(tok)) {
        paintComposer();
        paintWorking();
      }
    }
  }

  const MENTION_TOKEN = /(^|\s)@([\p{L}\p{N}_.+@' -]{0,64})$/u;
  const RESOLVABLE_HANDLE = /^(?:[\p{L}\p{N}_.+-]|(?<=[\p{L}\p{N}_])'(?=[\p{L}\p{N}_]))+(?:@[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)+)?$/u;

  function localPart(email) {
    return String(email || "").split("@", 1)[0].toLowerCase();
  }

  async function loadMembers(tok) {
    if (S.membersLoading) return;
    S.membersLoading = true;
    try {
      const page = await api("GET", `/api/v1/chat-channels/${enc(S.channelId)}/members`);
      if (!freshChannel(tok)) return;
      S.members = Array.isArray(page && page.data) ? page.data : [];
      S.membersGen = S.channelGen;
      S.membersAt = Date.now();
      paintMembers();
      repaintMentions();
      if (S.menu.open) refreshMenu();
    } catch (_) {
      if (freshChannel(tok)) {
        S.members = [];
        S.membersGen = -1;
        S.membersAt = 0;
        paintMembers();
      }
    } finally {
      S.membersLoading = false;
    }
  }

  function memberOptions() {
    const reserved = String((S.channel && S.channel.agent_slug) || "").toLowerCase();
    const counts = new Map();
    S.members.forEach((m) => {
      const key = localPart(m.email);
      counts.set(key, (counts.get(key) || 0) + 1);
    });
    return S.members
      .filter((m) => m.email && m.user_id !== viewerId())
      .map((m) => {
        const local = localPart(m.email);
        const handle = counts.get(local) > 1 || local === reserved ? String(m.email).toLowerCase() : local;
        return { kind: "member", handle, label: m.name || local, detail: m.email, disabled: false, reason: "" };
      })
      .filter((option) => RESOLVABLE_HANDLE.test(option.handle));
  }

  function agentOption() {
    const channel = S.channel;
    if (!channel || !channel.agent_slug) return null;
    const state = askState();
    const archived = channel.status === "archived";
    const blocked = archived || !state.allowed;
    return {
      kind: "agent",
      handle: channel.agent_slug,
      label: agentName(),
      detail: "agent",
      disabled: blocked,
      reason: archived ? "This channel is archived." : state.reason,
    };
  }

  function mentionContext() {
    const input = el("cc-input");
    if (input.disabled || S.locked) return null;
    const caret = input.selectionStart;
    if (caret !== input.selectionEnd) return null;
    const found = MENTION_TOKEN.exec(input.value.slice(0, caret));
    if (!found) return null;
    return { query: found[2].toLowerCase(), start: caret - found[2].length - 1, end: caret };
  }

  function foldText(text) {
    return String(text || "")
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase();
  }

  function matches(option, query) {
    const terms = foldText(query).split(/\s+/).filter(Boolean);
    if (!terms.length) return true;
    const haystack = foldText(`${option.handle} ${option.label} ${option.detail}`);
    return terms.every((term) => haystack.includes(term));
  }

  function closeMenu() {
    S.menu.open = false;
    S.menu.items = [];
    show(el("cc-menu"), false);
  }

  function firstEnabled(items) {
    const index = items.findIndex((item) => !item.disabled);
    return index < 0 ? 0 : index;
  }

  function paintMenu() {
    const list = el("cc-menu-results");
    clearChildren(list);
    if (!S.menu.items.length) {
      const empty = document.createElement("li");
      empty.className = "cloud-chat-slash-menu-empty";
      empty.textContent = "Nobody here matches.";
      list.appendChild(empty);
      return;
    }
    S.menu.items.forEach((item, index) => {
      const row = document.createElement("li");
      row.dataset.index = String(index);
      row.className = `cc-menu-row is-${item.kind}`;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", index === S.menu.selected ? "true" : "false");
      if (index === S.menu.selected) row.classList.add("is-selected");
      if (item.disabled) row.setAttribute("aria-disabled", "true");
      row.appendChild(avatarNode(item.label, item.kind === "agent"));
      const name = document.createElement("span");
      name.className = "cc-menu-name";
      name.textContent = item.label;
      row.appendChild(name);
      const handle = document.createElement("span");
      handle.className = "cc-menu-handle";
      handle.textContent = `@${item.handle}`;
      row.appendChild(handle);
      const type = document.createElement("span");
      type.className = "cc-menu-type";
      type.textContent = item.disabled && item.reason ? item.reason : item.kind === "agent" ? "Agent" : "Person";
      row.appendChild(type);
      row.addEventListener("mouseenter", () => {
        if (item.disabled || S.menu.selected === index) return;
        S.menu.selected = index;
        paintSelection(false);
      });
      row.addEventListener("mousedown", (event) => {
        event.preventDefault();
        chooseOption(item);
      });
      list.appendChild(row);
    });
    paintSelection(true);
  }

  function paintSelection(scroll) {
    const list = el("cc-menu-results");
    for (const row of list.querySelectorAll("li[data-index]")) {
      const on = Number(row.dataset.index) === S.menu.selected;
      row.classList.toggle("is-selected", on);
      row.setAttribute("aria-selected", on ? "true" : "false");
    }
    const selected = list.querySelector(".is-selected");
    if (scroll && selected && typeof selected.scrollIntoView === "function") selected.scrollIntoView({ block: "nearest" });
  }

  function refreshMenu() {
    const context = mentionContext();
    if (!context) return closeMenu();
    if (!S.menu.open && Date.now() - S.membersAt > MEMBERS_REFRESH_MS) loadMembers(token());
    const options = [agentOption(), ...memberOptions()].filter(Boolean);
    S.menu.items = options.filter((option) => matches(option, context.query));
    if (/\s/.test(context.query) && !S.menu.items.length) return closeMenu();
    S.menu.start = context.start;
    if (!S.menu.open || S.menu.selected >= S.menu.items.length || (S.menu.items[S.menu.selected] || {}).disabled) {
      S.menu.selected = firstEnabled(S.menu.items);
    }
    S.menu.open = true;
    show(el("cc-menu"), true);
    paintMenu();
  }

  function chooseOption(item) {
    if (!item || item.disabled) return false;
    const input = el("cc-input");
    const context = mentionContext();
    if (!context) {
      closeMenu();
      return false;
    }
    const insert = `@${item.handle} `;
    input.value = input.value.slice(0, context.start) + insert + input.value.slice(context.end);
    const caret = context.start + insert.length;
    input.focus();
    input.setSelectionRange(caret, caret);
    closeMenu();
    return true;
  }

  function stepMenu(direction) {
    const items = S.menu.items;
    if (!items.some((item) => !item.disabled)) return;
    let index = S.menu.selected;
    do {
      index = (index + direction + items.length) % items.length;
    } while (items[index].disabled);
    S.menu.selected = index;
    paintSelection(true);
  }

  function onMenuKey(event) {
    if (!S.menu.open || event.isComposing || event.keyCode === 229) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      stepMenu(event.key === "ArrowDown" ? 1 : -1);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeMenu();
    } else if ((event.key === "Enter" || event.key === "Tab") && !event.metaKey && !event.ctrlKey) {
      const item = S.menu.items[S.menu.selected];
      if (item && !item.disabled) {
        event.preventDefault();
        chooseOption(item);
      }
    }
  }

  async function stopTurn() {
    if (!S.turn || S.stopping) return;
    const tok = token();
    S.stopping = true;
    paintWorking();
    try {
      await api("POST", `/api/v1/chat-channel-turns/${enc(S.turn.id)}/stop`, {});
      if (!fresh(tok)) return;
      pollSoon();
    } catch (err) {
      if (!fresh(tok)) return;
      if (!handleLock(err)) setText(el("cc-error"), "The agent could not be stopped. Try again.");
    } finally {
      S.stopping = false;
      if (fresh(tok)) paintWorking();
    }
  }

  async function toggleClosed() {
    S.closedOpen = !S.closedOpen;
    if (!S.closedOpen) return paintThreads();
    const tok = token();
    try {
      const all = await api("GET", `/api/v1/chat-channels/${enc(S.channelId)}/threads?include_closed=true`);
      if (!freshChannel(tok)) return;
      S.closedThreads = (all.data || []).filter((t) => t.closed_at);
      paintThreads();
    } catch (err) {
      if (!freshChannel(tok)) return;
      S.closedOpen = false;
      if (!handleLock(err)) setText(el("cc-thread-error"), "Could not load done team topics. Try again.");
    }
  }

  function openRename() {
    if (!S.thread) return;
    el("cc-rename-input").value = S.thread.title;
    show(el("cc-rename"), true);
    show(el("cc-rename-open"), false);
    el("cc-rename-input").focus();
  }

  function closeRename() {
    show(el("cc-rename"), false);
    show(el("cc-rename-open"), true);
  }

  async function saveRename(event) {
    event.preventDefault();
    const title = el("cc-rename-input").value.trim();
    if (!title) return;
    const updated = await patchThread({ title }, "Could not rename the team topic. Try again.");
    if (updated) closeRename();
  }

  el("cc-composer").addEventListener("submit", send);
  el("cc-input").addEventListener("keydown", (event) => {
    onMenuKey(event);
    if (event.defaultPrevented) return;
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      el("cc-composer").requestSubmit();
    }
  });
  el("cc-input").addEventListener("input", refreshMenu);
  el("cc-input").addEventListener("click", refreshMenu);
  el("cc-input").addEventListener("keyup", (event) => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight" || event.key === "Home" || event.key === "End") {
      refreshMenu();
    }
  });
  el("cc-input").addEventListener("blur", closeMenu);
  el("cc-input").addEventListener("compositionstart", closeMenu);
  el("cc-menu").addEventListener("mousedown", (event) => event.preventDefault());
  el("cc-members").addEventListener("click", toggleMembers);
  el("cc-members-filter").addEventListener("input", applyMembersFilter);
  document.addEventListener("click", (event) => {
    if (!S.membersOpen) return;
    const target = event.target instanceof Element ? event.target : null;
    if (target && target.closest(".cc-members-wrap")) return;
    closeMembers();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && S.membersOpen) {
      closeMembers();
      el("cc-members").focus();
    }
  });
  el("cc-new-thread").addEventListener("submit", createThread);
  el("cc-closed-toggle").addEventListener("click", toggleClosed);
  el("cc-earlier").addEventListener("click", loadEarlier);
  el("cc-stop").addEventListener("click", stopTurn);
  el("cc-rename-open").addEventListener("click", openRename);
  el("cc-rename-cancel").addEventListener("click", closeRename);
  el("cc-rename").addEventListener("submit", saveRename);
  el("cc-close-thread").addEventListener("click", async () => {
    const targetThreadId = S.threadId;
    const targetChannelId = S.channelId;
    const closing = !S.threadClosed;
    if (!S.threadClosed && typeof window.confirmModal === "function") {
      const confirmed = await window.confirmModal({
        title: "Mark this team topic done?",
        message: "It is marked done for everyone in the channel. Anyone can reopen it later.",
        confirmText: "Mark done",
        danger: false,
      });
      if (!confirmed) return;
      if (S.threadId !== targetThreadId || S.channelId !== targetChannelId) return;
    }
    patchThread({ closed: closing }, "Could not change the team topic. Try again.", targetThreadId);
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || S.locked || !S.channelId) return;
    if (S.threadId) {
      clearTimeout(S.pollTimer);
      poll();
    }
    clearTimeout(S.listTimer);
    refreshChannelAndThreads()
      .catch((err) => {
        handleLock(err);
      })
      .finally(() => {
        if (!S.locked) scheduleList();
      });
    maybeMarkRead();
  });

  document.addEventListener("agnes:session-open", (event) => {
    if (event.detail && event.detail.switching) exitChannelMode();
  });
  document.addEventListener("agnes:open-chat", () => exitChannelMode());
  document.addEventListener("click", (event) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    if (target.closest("#new-chat")) {
      exitChannelMode();
      return;
    }
    const link = target.closest("#chat-list .cloud-chat-list-link, #pinned-chat-list .cloud-chat-list-link");
    if (link) exitChannelMode();
  });

  if (window.railAgents && typeof window.railAgents.onOpenChannel === "function") {
    window.railAgents.onOpenChannel((channelId) => openChannel(channelId, null));
  }

  async function start() {
    if (threadParam) {
      try {
        const thread = await api("GET", `/api/v1/chat-channel-threads/${enc(threadParam)}`);
        await openChannel(thread.channel_id, threadParam, thread);
      } catch (err) {
        shell.classList.add("is-channel");
        view.hidden = false;
        showFailure(err);
      }
      return;
    }
    if (channelParam) await openChannel(channelParam, null);
  }

  if (threadParam || channelParam) start();
})();
