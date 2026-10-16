(function () {
  "use strict";

  const section = document.getElementById("rail-agents");
  const list = document.getElementById("agent-conversation-list");
  if (!section || !list) return;

  const collapseToggle = document.getElementById("rail-collapse-toggle");
  const collapseBaseLabel = collapseToggle ? collapseToggle.getAttribute("aria-label") : null;
  const REFRESH_MS = 60000;

  let rows = [];
  let activeSessionId = null;
  let openHandler = null;
  let inFlight = null;

  function chatHref(row) {
    return `/chat?agent=${encodeURIComponent(row.agent_id)}`;
  }

  function makeRow(row) {
    const li = document.createElement("li");
    li.dataset.id = row.session_id;
    li.dataset.agentId = row.agent_id;
    if (row.unread) li.classList.add("is-unread");
    if (row.session_id === activeSessionId) li.classList.add("is-active");

    const link = document.createElement("a");
    link.className = "cloud-chat-list-link";
    link.href = chatHref(row);
    link.title = row.agent_name;
    link.setAttribute("aria-label", row.unread ? `${row.agent_name}, unread messages` : row.agent_name);
    if (row.session_id === activeSessionId) link.setAttribute("aria-current", "page");

    const label = document.createElement("span");
    label.className = "cloud-chat-list-label";
    label.textContent = row.agent_name;
    link.appendChild(label);

    if (row.unread) {
      const dot = document.createElement("span");
      dot.className = "rail-agent-unread-dot";
      dot.setAttribute("aria-hidden", "true");
      link.appendChild(dot);
    }

    link.addEventListener("click", (event) => {
      if (!openHandler || event.defaultPrevented) return;
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      openHandler(row);
    });

    li.appendChild(link);
    return li;
  }

  function syncCollapsedControl() {
    if (!collapseToggle) return;
    const unread = rows.some((row) => row.unread);
    collapseToggle.classList.toggle("has-agent-unread", unread);
    if (collapseBaseLabel === null) return;
    collapseToggle.setAttribute(
      "aria-label",
      unread && !collapseBaseLabel.includes("unread agent messages")
        ? `${collapseBaseLabel} — unread agent messages`
        : collapseBaseLabel,
    );
  }

  function render() {
    list.innerHTML = "";
    for (const row of rows) list.appendChild(makeRow(row));
    section.hidden = rows.length === 0;
    syncCollapsedControl();
    if (window.railChatSections) window.railChatSections.sync();
    document.dispatchEvent(new CustomEvent("agnes:agent-conversations-updated", { detail: { rows } }));
  }

  async function reload() {
    if (inFlight) return inFlight;
    inFlight = (async () => {
      try {
        const r = await fetch("/api/v1/agent-conversations", {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
        });
        if (!r.ok) return rows;
        const body = await r.json();
        rows = Array.isArray(body) ? body : [];
        render();
      } catch (_) {
        return rows;
      } finally {
        inFlight = null;
      }
      return rows;
    })();
    return inFlight;
  }

  async function markRead(agentId, seq) {
    const row = rows.find((r) => r.agent_id === agentId);
    if (row && Number(seq) <= row.read_seq) return;
    try {
      const r = await fetch(`/api/v1/agents/${encodeURIComponent(agentId)}/conversation/read`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ seq: Math.max(0, Number(seq) || 0) }),
      });
      if (!r.ok) return;
      const view = await r.json();
      const current = rows.find((x) => x.agent_id === agentId);
      if (current) {
        current.read_seq = view.read_seq;
        current.agent_post_seq = view.agent_post_seq;
        current.unread = !!view.unread;
        render();
      }
    } catch (_) {}
  }

  function markActive(sessionId) {
    activeSessionId = sessionId || null;
    for (const li of list.querySelectorAll("li[data-id]")) {
      const active = li.dataset.id === activeSessionId;
      li.classList.toggle("is-active", active);
      const link = li.querySelector(".cloud-chat-list-link");
      if (!link) continue;
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
  }

  function rowForSession(sessionId) {
    return rows.find((r) => r.session_id === sessionId) || null;
  }

  window.railAgents = {
    reload,
    markRead,
    markActive,
    rowForSession,
    rows: () => rows,
    onOpen(handler) {
      openHandler = typeof handler === "function" ? handler : null;
    },
  };

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") reload();
  });
  window.setInterval(() => {
    if (document.visibilityState === "visible") reload();
  }, REFRESH_MS);
})();
