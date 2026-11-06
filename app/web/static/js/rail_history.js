// rail_history.js — the rail's recent-conversations list: populated here on
// every page EXCEPT /chat.
//
// The rail (html[data-ui-layout="rail"]) renders the chat list
// (_app_rail.html → .rail-history) on every rail page, /admin included, directly
// under the New chat + Chats rows. On /chat, chat.js owns that same
// <ul id="chat-list"> — it renders live, highlights the active row, and handles
// open/delete in place — so this script MUST stay out of its way there. On every
// other page chat.js isn't loaded, so we fetch the caller's sessions and render
// the same rows, wiring each to a /chat?session=<id> navigation.
//
// Pinning is server-side state (`chat_sessions.pinned_at`, PUT
// /api/chat/sessions/{id}/pin). Pinned rows go into their OWN section — the
// <ul id="pinned-chat-list"> above the feed — on BOTH paths, which is why
// chat.js routes its rows the same way and stamps `data-pinned="1"` on them too.
//
// The two sections (Pinned · Chats) are collapsible, and THIS file owns that on
// every rail page including /chat: the open/closed state (localStorage), the
// aria wiring, and which of the two sections renders at all. chat.js
// only has to call window.railChatSections.sync() after it re-renders. See the
// section block below and the markup notes in _app_rail.html.
//
// Row actions (Pin/Unpin · Rename · Archive) live behind one "⋮" menu owned by
// js/components/chat_row_menu.js, shared with chat.js so both renderers offer
// the identical set. Rename goes through PUT /api/chat/sessions/{id}/title.
//
// The feed is re-fetched from `window.railChatHistory.reload()`, which is how
// ANOTHER page tells the rail its own state moved. /chats archives, restores,
// pins, renames and deletes conversations while the rail is on screen beside it
// and updates its own rows in place (a reload there would throw away the search
// and filters the caller used to find the row) — with nothing exposed here, an
// archived conversation went on sitting in the rail's Pinned shelf until the
// next full page load. The rail's OWN actions have always re-fetched; this is
// the same call, reachable from outside.
//
// Loaded with `defer` (not a module) from the rail partial, gated on can_chat.
(function () {
  "use strict";

  // ---- The recent feed is a working set, not the history ----------------
  // This IS a cap, and the rail had one removed on purpose, so the difference
  // matters: that one had nowhere to go. It showed five rows on a laptop with
  // room for nine and then offered a "Show more" button whose only job was to
  // undo a limit we had imposed ourselves — plus a truncation pass, a
  // MutationObserver, a persisted expanded-state, date-header hiding, a "never
  // truncate the active row" case and a pins-are-exempt budget to maintain it.
  // None of that comes back.
  //
  // What justifies a cap now is that there is a DESTINATION: /chats
  // (templates/chats.html) lists every conversation with search, the four
  // views, sorting, per-row actions and bulk actions. With that page in place
  // the rail's job narrows to "put me back into what I was doing", which is a
  // handful of rows and the pins — and an uncapped scroll box full of a hundred
  // titles actively works against it, because it reads as the only list there
  //
  const RAIL_RECENT_LIMIT = 20;

  // ---- Onboarding card popover ("Set up Agnes") -----------------------
  // Reveals on hover via CSS, but ALSO opens on click and stays pinned, with
  // outside-click / Escape to close. Wired before the /chat bail so it works
  // there too. chat_onboarding.js fills #chat-journey inside the panel — and
  // hides the whole row once every step is done.
  //
  // The behaviour itself lives in rail_popover.js because the rail has TWO of
  // these cards: this one and the admin setup chain, which reuses
  // `.rail-getstarted` for its look but carries its own ids and so was getting
  // none of this. See the note there.
  const gsToggle = document.getElementById("rail-getstarted-toggle");
  const gsWrap = document.getElementById("railGetStarted");
  if (window.railPopover) {
    window.railPopover.wire(gsWrap, gsToggle, () => {
      // Ask the checklist to re-read /api/chat/journey before it comes into
      // view. Steps complete from real activity now (adding to your stack from
      // the Library marks its milestone server-side), so the copy this panel
      // loaded at page load can already be out of date by the time it is
      // opened — and a checklist showing a step you just finished as pending is
      // the single fastest way to make onboarding feel broken.
      document.dispatchEvent(new CustomEvent("agnes:journey-refresh"));
    });
  }

  // ---- Scroll fade on the recents list --------------------------------
  // Marks WHICH edge of .rail-history-body still has rows behind it; rail.css
  // turns each flag into a gradient mask so the list dissolves into the rail
  // instead of ending in a hard cut through a title. Only the state lives here
  // — the pixels are the stylesheet's.
  //
  // Assigned inside the block below and called from the section-collapse
  // handler too: collapsing or opening a section changes what is scrollable, so
  // the fade flags have to be recomputed immediately rather than waiting for the
  // ResizeObserver to notice a box that may not have changed size.
  let syncHistoryFade = () => {};
  const histBody = document.getElementById("rail-history-body");
  if (histBody) {
    // A pixel of slack at both ends. Fractional scroll offsets (browser zoom,
    // HiDPI, momentum scrolling) mean scrollTop rarely lands exactly on 0 or
    // exactly on the maximum, so an exact comparison leaves the bottom fade
    // permanently on at the true end of the list — which is precisely the
    // "there is a clipped row down there" impression the fade exists to avoid.
    const EPS = 1;
    const syncFade = () => {
      const max = histBody.scrollHeight - histBody.clientHeight;
      histBody.classList.toggle("is-fade-top", histBody.scrollTop > EPS);
      histBody.classList.toggle("is-fade-bottom", max > EPS && histBody.scrollTop < max - EPS);
    };
    syncHistoryFade = syncFade;
    histBody.addEventListener("scroll", syncFade, { passive: true });
    // Observe the boxes rather than syncing once at load: the rows arrive from
    // an async fetch (on BOTH renderers), rename/delete/pin change the list's
    // height under us, and the free space itself moves whenever the viewport
    // or the zones around it resize. Watching the list's own box covers the
    // content changes without a MutationObserver.
    if (typeof ResizeObserver === "function") {
      const ro = new ResizeObserver(syncFade);
      ro.observe(histBody);
      for (const id of ["chat-list", "pinned-chat-list"]) {
        const histList = document.getElementById(id);
        if (histList) ro.observe(histList);
      }
    }
    syncFade();
  }

  function capChats() {
    let shown = 0;
    for (const id of ["pinned-chat-list", "chat-list"]) {
      const list = document.getElementById(id);
      if (!list) continue;
      list.querySelectorAll(":scope > li[data-id]").forEach((li) => {
        li.classList.toggle("is-over-limit", shown >= RAIL_RECENT_LIMIT);
        shown += 1;
      });
    }
  }

  function railSectionsSync() {
    const rowsIn = (id) => {
      const el = document.getElementById(id);
      return el ? el.querySelectorAll("li[data-id]").length : 0;
    };
    const empty = document.getElementById("cloud-chat-empty-state");
    if (empty && rowsIn("pinned-chat-list") > 0) empty.hidden = true;
    capChats();
    syncHistoryFade();
  }

  // The seam chat.js binds to on /chat (it owns the rows there, this file owns
  // the chrome). Published unconditionally so load order between the two scripts
  // cannot matter: chat.js guards the call.
  window.railChatSections = { sync: railSectionsSync };

  const agentsSection = document.getElementById("rail-agents");
  const agentsList = document.getElementById("agent-conversation-list");
  const channelsSection = document.getElementById("rail-channels");
  const channelsList = document.getElementById("channel-list");
  if (agentsSection && agentsList) {
    const REFRESH_MS = 60000;

    let rows = [];
    let activeSessionId = null;
    let openHandler = null;
    let inFlight = null;

    const topicsOn = agentsSection.dataset.topics === "1";
    const channelsOn = agentsSection.dataset.channels === "1";
    let channelRows = [];
    let channelAgentIds = new Set();
    let activeChannelId = null;
    let channelOpenHandler = null;
    let railLoaded = false;
    let channelsLoaded = false;
    const expandedAgents = new Set();
    const closedOpen = new Set();
    const closedCache = new Map();
    const closedCursor = new Map();
    const newTopicOpen = new Set();
    const newTopicError = new Map();
    const newTopicDraft = new Map();
    const newTopicPending = new Set();
    const closedFailed = new Set();
    let newTopicFocusAgent = null;
    const CHEVRON_SVG =
      '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m6 9 6 6 6-6" stroke="currentColor" ' +
      'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    const PLUS_SVG =
      '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke="currentColor" ' +
      'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';

    const HASH_SVG =
      '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M9 4 7 20M17 4l-2 16M4 9h16M3 15h16" ' +
      'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    const TOPIC_SVG =
      '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M5 5h14a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-8l-4 4v-4H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z" ' +
      'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

    function agentInitials(name) {
      const words = String(name || "").trim().split(/\s+/).filter(Boolean);
      if (words.length === 0) return "?";
      const letters =
        words.length === 1 ? [...words[0]].slice(0, 2) : [[...words[0]][0], [...words[words.length - 1]][0]];
      return letters.join("").toUpperCase();
    }

    function makeAvatar(agentId, name) {
      const avatar = document.createElement("span");
      avatar.className = "rail-agent-avatar";
      avatar.setAttribute("aria-hidden", "true");
      if (agentId) {
        avatar.dataset.agentAvatarSize = "20";
        avatar.dataset.agentAvatar = agentId;
      } else {
        avatar.textContent = agentInitials(name);
      }
      return avatar;
    }

    function chatHref(row) {
      return `/agents?open=${encodeURIComponent(row.agent_id)}`;
    }

    function topicHref(row, topic) {
      return `/agents?open=${encodeURIComponent(row.agent_id)}&session=${encodeURIComponent(topic.session_id)}`;
    }

    function topicTitle(topic) {
      return topic.title || "Untitled topic";
    }

    function openTopic(row, topic) {
      if (!openHandler) {
        window.location.assign(topicHref(row, topic));
        return;
      }
      openHandler(row, topic);
    }

    function actionButton(className, label, svg, onClick) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `rail-agent-action ${className}`;
      btn.setAttribute("aria-label", label);
      btn.title = label;
      btn.innerHTML = svg;
      btn.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        onClick();
      });
      return btn;
    }

    function makeTopicRow(row, topic, { closed }) {
      const li = document.createElement("li");
      li.dataset.id = topic.session_id;
      li.dataset.agentId = row.agent_id;
      li.classList.add("rail-topic-row");
      if (topic.unread && !closed) li.classList.add("is-unread");
      if (topic.session_id === activeSessionId) li.classList.add("is-active");

      const link = document.createElement("a");
      link.className = "cloud-chat-list-link";
      link.href = topicHref(row, topic);
      link.title = topicTitle(topic);
      link.setAttribute("aria-label", topic.unread && !closed ? `${topicTitle(topic)}, unread messages` : topicTitle(topic));
      if (topic.session_id === activeSessionId) link.setAttribute("aria-current", "page");

      const topicIcon = document.createElement("span");
      topicIcon.className = "rail-topic-icon";
      topicIcon.setAttribute("aria-hidden", "true");
      topicIcon.innerHTML = TOPIC_SVG;
      link.appendChild(topicIcon);

      const label = document.createElement("span");
      label.className = "cloud-chat-list-label";
      label.textContent = topicTitle(topic);
      link.appendChild(label);

      if (topic.unread && !closed) {
        const dot = document.createElement("span");
        dot.className = "rail-agent-unread-dot";
        dot.setAttribute("aria-hidden", "true");
        link.appendChild(dot);
      }

      link.addEventListener("click", (event) => {
        if (!openHandler || event.defaultPrevented) return;
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        openTopic(row, topic);
      });
      li.appendChild(link);

      if (closed) {
        const reopen = document.createElement("button");
        reopen.type = "button";
        reopen.className = "rail-topic-reopen";
        reopen.textContent = "Reopen";
        reopen.setAttribute("aria-label", `Reopen ${topicTitle(topic)}`);
        reopen.addEventListener("click", (event) => {
          event.preventDefault();
          event.stopPropagation();
          reopenTopic(row, topic);
        });
        li.appendChild(reopen);
      }
      return li;
    }

    function makeNewTopicForm(row) {
      const li = document.createElement("li");
      li.className = "rail-topic-new";
      const form = document.createElement("form");
      form.className = "rail-topic-new-form";
      const input = document.createElement("input");
      input.type = "text";
      input.className = "rail-topic-new-input";
      input.maxLength = 400;
      input.placeholder = "Topic title";
      input.dataset.agentId = row.agent_id;
      input.disabled = newTopicPending.has(row.agent_id);
      input.value = newTopicDraft.get(row.agent_id) || "";
      input.addEventListener("input", () => newTopicDraft.set(row.agent_id, input.value));
      input.setAttribute("aria-label", `New topic title for ${row.agent_name}`);
      form.appendChild(input);
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        createTopic(row, input.value);
      });
      input.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        newTopicOpen.delete(row.agent_id);
        newTopicError.delete(row.agent_id);
        newTopicDraft.delete(row.agent_id);
        render();
      });
      li.appendChild(form);
      if (newTopicFocusAgent === row.agent_id) {
        newTopicFocusAgent = null;
        queueMicrotask(() => {
          input.focus();
          input.setSelectionRange(input.value.length, input.value.length);
        });
      }
      return li;
    }

    function makeTopicsGroup(row) {
      const group = document.createElement("li");
      group.className = "rail-topics-group";
      group.dataset.agentId = row.agent_id;
      const ul = document.createElement("ul");
      ul.className = "cloud-chat-list rail-topic-list";
      ul.setAttribute("role", "list");
      ul.setAttribute("aria-label", `${row.agent_name} topics`);
      if (newTopicOpen.has(row.agent_id)) ul.appendChild(makeNewTopicForm(row));
      if (newTopicError.has(row.agent_id)) {
        const note = document.createElement("li");
        note.className = "rail-topic-new-error";
        note.setAttribute("role", "alert");
        note.textContent = newTopicError.get(row.agent_id);
        ul.appendChild(note);
      }
      for (const topic of row.topics || []) ul.appendChild(makeTopicRow(row, topic, { closed: false }));

      const closedLi = document.createElement("li");
      closedLi.className = "rail-topics-closed";
      const closedToggle = document.createElement("button");
      closedToggle.type = "button";
      closedToggle.className = "rail-topics-closed-toggle";
      const closedIsOpen = closedOpen.has(row.agent_id);
      closedToggle.setAttribute("aria-expanded", closedIsOpen ? "true" : "false");
      closedToggle.textContent = closedIsOpen ? "Hide done topics" : "Done topics";
      closedToggle.addEventListener("click", () => toggleClosed(row));
      closedLi.appendChild(closedToggle);
      ul.appendChild(closedLi);
      if (closedIsOpen) {
        const closed = closedCache.get(row.agent_id);
        const failed = closedFailed.has(row.agent_id);
        const noteText = closed === undefined ? "Loading..." : failed && closed.length === 0 ? "" : closed.length === 0 ? "No done topics" : "";
        if (failed) {
          const errLi = document.createElement("li");
          errLi.className = "rail-topics-note";
          errLi.setAttribute("role", "alert");
          errLi.textContent = "Done topics could not be loaded. ";
          const retry = document.createElement("button");
          retry.type = "button";
          retry.className = "rail-topics-closed-toggle";
          retry.textContent = "Retry";
          retry.addEventListener("click", async () => {
            closedCache.delete(row.agent_id);
            closedFailed.delete(row.agent_id);
            render();
            await loadClosed(row.agent_id);
            render();
          });
          errLi.appendChild(retry);
          ul.appendChild(errLi);
        }
        if (noteText) {
          const note = document.createElement("li");
          note.className = "rail-topics-note";
          note.textContent = noteText;
          ul.appendChild(note);
        } else {
          for (const topic of closed) ul.appendChild(makeTopicRow(row, topic, { closed: true }));
          if (closedCursor.has(row.agent_id)) {
            const moreLi = document.createElement("li");
            moreLi.className = "rail-topics-closed";
            const moreBtn = document.createElement("button");
            moreBtn.type = "button";
            moreBtn.className = "rail-topics-closed-toggle";
            moreBtn.textContent = "Load more";
            moreBtn.addEventListener("click", async () => {
              await loadClosed(row.agent_id, { more: true });
              render();
            });
            moreLi.appendChild(moreBtn);
            ul.appendChild(moreLi);
          }
        }
      }
      group.appendChild(ul);
      return group;
    }

    function channelHref(channel) {
      return `/chat?channel=${encodeURIComponent(channel.id)}`;
    }

    const AGENT_CHANNEL_LINE = "Your agents ask each other";

    function channelLabel(channel, agentName) {
      if (channel.sealed) return `${channel.name}, history hidden`;
      const parts = [channel.name];
      if (channel.agent_channel) parts.push(AGENT_CHANNEL_LINE);
      else if (agentName) parts.push(`with ${agentName}`);
      if (channel.blocked && !channel.agent_channel) parts.push("agent paused");
      if (channel.mentioned) parts.push("you were mentioned");
      else if (channel.unread > 0 && !channel.agent_channel) parts.push("unread messages");
      return parts.join(", ");
    }

    function makeChannelRow(group, channel) {
      const li = document.createElement("li");
      li.dataset.channelId = channel.id;
      li.classList.add("rail-channel-row");
      if (channel.agent_channel) li.classList.add("is-agent-channel");
      if (channel.mentioned || (channel.unread > 0 && !channel.agent_channel)) li.classList.add("is-unread");
      if (channel.id === activeChannelId) li.classList.add("is-active");

      const link = document.createElement("a");
      link.className = "cloud-chat-list-link";
      link.href = channelHref(channel);
      link.title = channelLabel(channel, group.agent_name);
      link.setAttribute("aria-label", channelLabel(channel, group.agent_name));
      if (channel.id === activeChannelId) link.setAttribute("aria-current", "page");

      const hash = document.createElement("span");
      hash.className = "rail-channel-hash";
      hash.setAttribute("aria-hidden", "true");
      hash.innerHTML = HASH_SVG;
      link.appendChild(hash);

      const text = document.createElement("span");
      text.className = "rail-channel-text";
      const label = document.createElement("span");
      label.className = "cloud-chat-list-label rail-channel-name";
      label.textContent = channel.name;
      text.appendChild(label);
      const withAgent = document.createElement("span");
      withAgent.className = "rail-channel-agent";
      withAgent.textContent = channel.agent_channel ? AGENT_CHANNEL_LINE : `with ${group.agent_name}`;
      text.appendChild(withAgent);
      link.appendChild(text);

      if (channel.sealed || (channel.blocked && !channel.agent_channel)) {
        const state = document.createElement("span");
        state.className = "rail-channel-state";
        state.textContent = channel.sealed ? "hidden" : "paused";
        link.appendChild(state);
      }
      if (channel.mentioned) {
        const badge = document.createElement("span");
        badge.className = "rail-channel-mention";
        badge.setAttribute("aria-hidden", "true");
        badge.textContent = "@";
        link.appendChild(badge);
      } else if (channel.unread > 0 && !channel.agent_channel) {
        const dot = document.createElement("span");
        dot.className = "rail-agent-unread-dot";
        dot.setAttribute("aria-hidden", "true");
        link.appendChild(dot);
      }

      link.addEventListener("click", (event) => {
        if (!channelOpenHandler || event.defaultPrevented) return;
        if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        channelOpenHandler(channel.id);
      });
      li.appendChild(link);
      return li;
    }

    function makeAgentOnlyRow(entry) {
      const li = document.createElement("li");
      li.dataset.agentId = entry.agentId;
      li.classList.add("rail-agent-row");
      const link = document.createElement("a");
      link.className = "cloud-chat-list-link";
      link.href = chatHref({ agent_id: entry.agentId });
      link.title = entry.agentName;
      link.appendChild(makeAvatar(entry.agentId, entry.agentName));
      const label = document.createElement("span");
      label.className = "cloud-chat-list-label";
      label.textContent = entry.agentName;
      link.appendChild(label);
      li.appendChild(link);
      return li;
    }

    function displayEntries() {
      const entries = rows.map((row) => ({ row, agentId: row.agent_id, agentName: row.agent_name }));
      for (const group of channelRows) {
        if (group.runnable !== true || rows.some((row) => row.agent_id === group.agent_id)) continue;
        entries.push({ row: null, agentId: group.agent_id, agentName: group.agent_name });
      }
      return entries;
    }

    function channelsFlat() {
      const flat = [];
      for (const group of channelRows) {
        for (const channel of group.channels) flat.push({ group, channel });
      }
      return flat.sort(
        (a, b) =>
          a.channel.name.localeCompare(b.channel.name, undefined, { sensitivity: "base" }) ||
          (a.channel.id < b.channel.id ? -1 : 1),
      );
    }

    function skeletonRows(list) {
      for (let i = 0; i < 2; i += 1) {
        const li = document.createElement("li");
        li.className = "rail-skel";
        li.setAttribute("aria-hidden", "true");
        const bar = document.createElement("span");
        bar.className = "rail-skel-bar";
        li.appendChild(bar);
        list.appendChild(li);
      }
    }

    function paintSkeleton() {
      agentsList.innerHTML = "";
      skeletonRows(agentsList);
      agentsSection.hidden = false;
      if (channelsSection && channelsList && channelsOn) {
        channelsList.innerHTML = "";
        skeletonRows(channelsList);
        channelsSection.hidden = false;
      }
    }

    paintSkeleton();

    function renderChannels() {
      if (!channelsSection || !channelsList) return;
      channelsList.innerHTML = "";
      const flat = channelsFlat();
      const agentChannels = flat.filter(({ channel }) => channel.agent_channel);
      for (const { group, channel } of flat) {
        if (!channel.agent_channel) channelsList.appendChild(makeChannelRow(group, channel));
      }
      if (agentChannels.length) {
        const wrapper = document.createElement("li");
        wrapper.className = "rail-agent-channels";
        const heading = document.createElement("span");
        heading.className = "rail-agent-channels-label";
        heading.id = "rail-agent-channels-label";
        heading.textContent = "Agent channels";
        wrapper.appendChild(heading);
        const nested = document.createElement("ul");
        nested.className = "cloud-chat-list";
        nested.setAttribute("role", "list");
        nested.setAttribute("aria-labelledby", heading.id);
        for (const { group, channel } of agentChannels) nested.appendChild(makeChannelRow(group, channel));
        wrapper.appendChild(nested);
        channelsList.appendChild(wrapper);
      }
      if (flat.length === 0 && !channelsLoaded) {
        skeletonRows(channelsList);
      } else if (flat.length === 0) {
        const none = document.createElement("li");
        none.className = "rail-channels-empty";
        none.textContent = "No channels yet.";
        channelsList.appendChild(none);
      }
      channelsSection.hidden = !channelsOn;
    }

    function makeRow(row) {
      const li = document.createElement("li");
      li.dataset.id = row.session_id;
      li.dataset.agentId = row.agent_id;
      li.classList.add("rail-agent-row");
      if (row.unread) li.classList.add("is-unread");
      if (row.session_id === activeSessionId) li.classList.add("is-active");

      const link = document.createElement("a");
      link.className = "cloud-chat-list-link";
      link.href = chatHref(row);
      link.title = row.agent_name;
      link.setAttribute("aria-label", row.unread ? `${row.agent_name}, unread messages` : row.agent_name);
      if (row.session_id === activeSessionId) link.setAttribute("aria-current", "page");

      link.appendChild(makeAvatar(row.agent_id, row.agent_name));

      const label = document.createElement("span");
      label.className = "cloud-chat-list-label";
      label.textContent = row.agent_name;
      link.appendChild(label);

      const openTopics = (row.topics || []).length;
      if (topicsOn && openTopics > 0 && !expandedAgents.has(row.agent_id)) {
        const count = document.createElement("span");
        count.className = "rail-agent-topic-count";
        count.title = openTopics === 1 ? "1 open topic" : `${openTopics} open topics`;
        count.textContent = String(openTopics);
        link.appendChild(count);
      }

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

      if (topicsOn) {
        const expanded = expandedAgents.has(row.agent_id);
        li.classList.add("has-topics");
        li.classList.toggle("is-expanded", expanded);
        const toggle = actionButton(
          "rail-agent-toggle",
          expanded ? `Hide topics of ${row.agent_name}` : `Show topics of ${row.agent_name}`,
          CHEVRON_SVG,
          () => toggleAgent(row),
        );
        toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
        li.appendChild(toggle);
        li.appendChild(
          actionButton("rail-agent-new-topic", `New topic with ${row.agent_name}`, PLUS_SVG, () => startNewTopic(row)),
        );
      }
      if (channelsOn && channelAgentIds.has(row.agent_id)) {
        const newChannel = document.createElement("a");
        newChannel.className = "rail-agent-action rail-agent-new-channel";
        newChannel.href = `/channels/new?agent=${encodeURIComponent(row.agent_id)}`;
        newChannel.title = `New channel with ${row.agent_name}`;
        newChannel.setAttribute("aria-label", `New channel with ${row.agent_name}`);
        newChannel.innerHTML = HASH_SVG;
        li.appendChild(newChannel);
      }
      return li;
    }

    function toggleAgent(row) {
      if (expandedAgents.has(row.agent_id)) expandedAgents.delete(row.agent_id);
      else expandedAgents.add(row.agent_id);
      render();
    }

    function startNewTopic(row) {
      expandedAgents.add(row.agent_id);
      newTopicOpen.add(row.agent_id);
      newTopicError.delete(row.agent_id);
      newTopicFocusAgent = row.agent_id;
      render();
    }

    async function jsonRequest(path, init) {
      const r = await fetch(path, {
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        ...(init || {}),
      });
      let body = null;
      try {
        body = await r.json();
      } catch (_) {}
      return { ok: r.ok, status: r.status, body };
    }

    function errorDetail(result) {
      const detail = result.body && result.body.detail;
      return detail && typeof detail === "object" ? detail : {};
    }

    function validationMessage(result) {
      const list = result.body && result.body.detail;
      const first = Array.isArray(list) ? list[0] : null;
      const msg = first && typeof first === "object" ? first.msg : null;
      if (typeof msg !== "string") return null;
      const text = msg.replace(/^Value error, /, "").trim();
      if (!text) return null;
      const sentence = text.charAt(0).toUpperCase() + text.slice(1);
      return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
    }

    function limitMessage(result) {
      const limit = errorDetail(result).limit;
      return limit
        ? `You already have ${limit} open topics with this agent. Mark one done to open another.`
        : "You already have the most open topics allowed with this agent. Mark one done to open another.";
    }

    async function createTopic(row, rawTitle) {
      const title = (rawTitle || "").trim();
      if (!title || newTopicPending.has(row.agent_id)) return;
      newTopicPending.add(row.agent_id);
      newTopicError.delete(row.agent_id);
      render();
      let result;
      try {
        result = await jsonRequest(`/api/v1/agents/${encodeURIComponent(row.agent_id)}/topics`, {
          method: "POST",
          body: JSON.stringify({ title }),
        });
      } catch (_) {
        result = { ok: false, status: 0, body: null };
      }
      newTopicPending.delete(row.agent_id);
      if (!result.ok) {
        newTopicFocusAgent = row.agent_id;
        newTopicError.set(
          row.agent_id,
          errorDetail(result).code === "topic_limit_reached"
            ? limitMessage(result)
            : validationMessage(result) || "The topic could not be created. Try again.",
        );
        render();
        return;
      }
      newTopicOpen.delete(row.agent_id);
      newTopicError.delete(row.agent_id);
      newTopicDraft.delete(row.agent_id);
      expandedAgents.add(row.agent_id);
      await reload();
      const fresh = rowForAgent(row.agent_id) || row;
      const created = (fresh.topics || []).find((t) => t.session_id === result.body.session_id);
      openTopic(fresh, created || { session_id: result.body.session_id, title });
    }

    async function loadClosed(agentId, { more = false } = {}) {
      const params = new URLSearchParams({ closed_only: "true", limit: "50" });
      const cursor = closedCursor.get(agentId);
      if (more && cursor) params.set("cursor", cursor);
      let result;
      try {
        result = await jsonRequest(
          `/api/v1/agents/${encodeURIComponent(agentId)}/threads?${params.toString()}`,
          { method: "GET" },
        );
      } catch (_) {
        result = { ok: false, status: 0, body: null };
      }
      if (!result.ok) {
        closedFailed.add(agentId);
        if (!more) closedCache.set(agentId, []);
        return;
      }
      closedFailed.delete(agentId);
      const page = result.ok && result.body && Array.isArray(result.body.data) ? result.body.data : [];
      const loaded = more ? closedCache.get(agentId) || [] : [];
      closedCache.set(agentId, loaded.concat(page.filter((t) => t.kind === "topic" && t.closed_at)));
      if (result.ok && result.body && result.body.has_more && result.body.next_cursor) {
        closedCursor.set(agentId, result.body.next_cursor);
      } else {
        closedCursor.delete(agentId);
      }
    }

    async function toggleClosed(row) {
      if (closedOpen.has(row.agent_id)) {
        closedOpen.delete(row.agent_id);
        render();
        return;
      }
      closedOpen.add(row.agent_id);
      closedCache.delete(row.agent_id);
      closedCursor.delete(row.agent_id);
      render();
      await loadClosed(row.agent_id);
      render();
    }

    async function reopenTopic(row, topic) {
      let result;
      try {
        result = await jsonRequest(`/api/v1/agent-threads/${encodeURIComponent(topic.session_id)}`, {
          method: "PATCH",
          body: JSON.stringify({ closed: false }),
        });
      } catch (_) {
        result = { ok: false, status: 0, body: null };
      }
      if (!result.ok) {
        expandedAgents.add(row.agent_id);
        newTopicError.set(
          row.agent_id,
          errorDetail(result).code === "topic_limit_reached"
            ? limitMessage(result)
            : "The topic could not be reopened. Try again.",
        );
        render();
        return;
      }
      newTopicError.delete(row.agent_id);
      closedCache.delete(row.agent_id);
      await reload();
    }

    function rowForAgent(agentId) {
      return rows.find((r) => r.agent_id === agentId) || null;
    }

    function render() {
      const focused = document.activeElement;
      if (focused && focused.classList && focused.classList.contains("rail-topic-new-input")) {
        newTopicFocusAgent = focused.dataset.agentId;
      }
      agentsList.innerHTML = "";
      const entries = displayEntries();
      for (const entry of entries) {
        if (entry.row) {
          agentsList.appendChild(makeRow(entry.row));
          if (topicsOn && expandedAgents.has(entry.row.agent_id)) agentsList.appendChild(makeTopicsGroup(entry.row));
        } else {
          agentsList.appendChild(makeAgentOnlyRow(entry));
        }
      }
      if (!railLoaded && entries.length === 0) skeletonRows(agentsList);
      agentsSection.hidden = railLoaded && entries.length === 0;
      renderChannels();
      if (window.railChatSections) window.railChatSections.sync();
      document.dispatchEvent(new CustomEvent("agnes:agent-conversations-updated", { detail: { rows, channels: channelRows } }));
    }

    async function loadChannels(onUpdate) {
      if (!channelsOn) return;
      const getJson = (path) =>
        fetch(path, { credentials: "same-origin", headers: { Accept: "application/json" } });
      const railRequest = getJson("/api/v1/chat-channels/rail")
        .then(async (r) => {
          if (!r.ok) {
            channelRows = [];
            return;
          }
          const body = await r.json();
          channelRows = body && Array.isArray(body.data) ? body.data : [];
        })
        .catch(() => {})
        .then(() => {
          channelsLoaded = true;
          if (onUpdate) onUpdate();
        });
      const optionsRequest = getJson("/api/v1/chat-channels/agent-options")
        .then(async (r) => {
          const body = r.ok ? await r.json() : null;
          channelAgentIds = new Set(body && Array.isArray(body.data) ? body.data.map((agent) => agent.id) : []);
        })
        .catch(() => {})
        .then(() => {
          if (onUpdate) onUpdate();
        });
      await Promise.all([railRequest, optionsRequest]);
    }

    async function reloadChannels() {
      await loadChannels();
      render();
    }

    async function reload() {
      if (inFlight) return inFlight;
      inFlight = (async () => {
        try {
          const channelsDone = loadChannels(render);
          const r = await fetch("/api/v1/agent-conversations", {
            credentials: "same-origin",
            headers: { Accept: "application/json" },
          });
          if (!r.ok) {
            railLoaded = true;
            render();
            await channelsDone;
            return rows;
          }
          const body = await r.json();
          rows = Array.isArray(body) ? body : [];
          railLoaded = true;
          render();
          if (topicsOn) {
            const stale = [...closedOpen].filter((id) => rowForAgent(id));
            await Promise.all(stale.map(loadClosed));
            render();
          }
          await channelsDone;
        } catch (_) {
          railLoaded = true;
          render();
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
          if (topicsOn) reload();
        }
      } catch (_) {}
    }

    async function markThreadRead(sessionId, seq) {
      const topic = topicForSession(sessionId);
      if (topic && Number(seq) <= topic.read_seq) return;
      try {
        const r = await fetch(`/api/v1/agent-threads/${encodeURIComponent(sessionId)}/read`, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ seq: Math.max(0, Number(seq) || 0) }),
        });
        if (!r.ok) return;
        await reload();
      } catch (_) {}
    }

    function markActive(sessionId) {
      activeSessionId = sessionId || null;
      if (topicsOn && activeSessionId) revealTopic(activeSessionId);
      for (const li of agentsList.querySelectorAll("li[data-id]")) {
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

    function topicForSession(sessionId) {
      for (const row of rows) {
        const hit = (row.topics || []).find((t) => t.session_id === sessionId);
        if (hit) return hit;
      }
      return null;
    }

    function revealTopic(sessionId) {
      const row = rows.find((r) => (r.topics || []).some((t) => t.session_id === sessionId));
      if (!row || expandedAgents.has(row.agent_id)) return;
      expandedAgents.add(row.agent_id);
      render();
    }

    function invalidateClosed(agentId) {
      closedCache.delete(agentId);
      if (closedOpen.has(agentId)) loadClosed(agentId).then(render);
    }

    function markActiveChannel(channelId) {
      activeChannelId = channelId || null;
      if (!channelsList) return;
      for (const li of channelsList.querySelectorAll("li[data-channel-id]")) {
        const active = li.dataset.channelId === activeChannelId;
        li.classList.toggle("is-active", active);
        const link = li.querySelector(".cloud-chat-list-link");
        if (!link) continue;
        if (active) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
      }
    }

    window.railAgents = {
      reload,
      reloadChannels,
      markActiveChannel,
      onOpenChannel(handler) {
        channelOpenHandler = typeof handler === "function" ? handler : null;
      },
      channelsEnabled: channelsOn,
      markRead,
      markActive,
      markThreadRead,
      rowForSession,
      topicForSession,
      invalidateClosed,
      topicsEnabled: topicsOn,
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
  }

  const chatsToggle = document.getElementById("rail-chats-toggle");
  const chatsSection = document.getElementById("rail-chats");
  if (chatsToggle && chatsSection) {
    const stripQuery = window.matchMedia("(min-width: 1025px)");
    const syncChatsToggle = () => {
      const strip = !!chatsToggle.closest(".rail-icon-mode") && stripQuery.matches;
      chatsToggle.tabIndex = strip ? -1 : 0;
      if (strip) chatsToggle.removeAttribute("aria-expanded");
      else chatsToggle.setAttribute("aria-expanded", chatsSection.classList.contains("is-collapsed") ? "false" : "true");
    };
    const railNav = chatsToggle.closest("nav.rail");
    if (railNav) railNav.addEventListener("agnes:rail-collapse", syncChatsToggle);
    stripQuery.addEventListener("change", syncChatsToggle);
    syncChatsToggle();
    chatsToggle.addEventListener("click", () => {
      if (chatsToggle.closest(".rail-icon-mode") && window.matchMedia("(min-width: 1025px)").matches) return;
      const collapsed = !chatsSection.classList.contains("is-collapsed");
      chatsSection.classList.toggle("is-collapsed", collapsed);
      chatsToggle.setAttribute("aria-expanded", collapsed ? "false" : "true");
      try {
        if (collapsed) localStorage.setItem("agnes.rail.chats.collapsed", "1");
        else localStorage.removeItem("agnes.rail.chats.collapsed");
      } catch (_) {}
      syncHistoryFade();
    });
  }
  // Apply the persisted state before any rows arrive, so a collapsed section
  // never flashes open on load.
  railSectionsSync();

  const afterEmbeddedPaint = window.agnesAfterEmbeddedPaint || ((run) => run());
  if (window.railAgents) afterEmbeddedPaint(() => window.railAgents.reload());

  if (document.body.classList.contains("chat-page-body")) return;

  // Looked up here, NOT hoisted to the top of the IIFE. It used to be a
  // module-level `listEl` declared beside the truncation state; when that block
  // was deleted this line still read `listEl`, so the whole script threw a
  // ReferenceError and the rail rendered NO conversations on any page except
  // /chat. `node --check` cannot catch that — it is valid syntax.
  const list = document.getElementById("chat-list");
  if (!list) return; // no chat grant / history section not rendered

  const pinnedList = document.getElementById("pinned-chat-list");

  const emptyEl = document.getElementById("cloud-chat-empty-state");
  // TCRD-207 (DES-153): the FAILED sibling of emptyEl — a request that never
  // completed must never render as "no conversations" (see load() below).
  const failedEl = document.getElementById("cloud-chat-failed-state");

  // ---- Fetch helper ---------------------------------------------------
  async function api(path, init) {
    const r = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      ...(init || {}),
    });
    if (!r.ok) {
      const err = new Error(`${r.status} ${r.statusText}`);
      try {
        err.detail = (await r.json()).detail;
      } catch (_) {}
      throw err;
    }
    if (r.status === 204 || r.headers.get("content-length") === "0") return null;
    return r.json();
  }

  // ---- Row rendering --------------------------------------------------
  // Same markup/classes as chat.js's _makeSidebarItem so rail.css styles both
  // identically — but the row NAVIGATES (this page has no in-place session
  // machinery) instead of calling openSession.
  // Pushpin glyph, shared with chat.js's copy. Outline by default; rail.css
  // fills it via `fill: currentColor` on the pressed state so a pinned row
  // reads as pinned at a glance and not only by position.
  const PIN_SVG =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M12 17v5"/>' +
    '<path d="M9 10.8a2 2 0 0 1-1.1 1.8l-1.8.9A2 2 0 0 0 5 15.2V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.8' +
    'a2 2 0 0 0-1.1-1.7l-1.8-.9A2 2 0 0 1 15 10.8V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/>' +
    "</svg>";

  function makeRow(s) {
    const li = document.createElement("li");
    li.dataset.id = s.id;
    // Read by rail.css for the always-visible pin button on a pinned row, and
    // it is the contract chat.js mirrors (see the header comment).
    if (s.pinned) {
      li.dataset.pinned = "1";
      li.classList.add("is-pinned");
    }
    // Both carry the agent as well: the mark appended below is aria-hidden,
    // so this is where a monogram becomes a name — on hover, and for AT.
    const describe =
      (window.agentMark && window.agentMark.describe) || ((_s, t) => t);
    const link = document.createElement("a");
    link.className = "cloud-chat-list-link";
    link.href = `/chat?session=${encodeURIComponent(s.id)}`;
    link.title = describe(s, s.title || `Untitled · ${s.id}`);
    link.setAttribute("aria-label", describe(s, s.title || "Untitled chat"));
    li.appendChild(link);

    // WHO answered. Same component chat.js uses, so the row this file draws on
    // /library and the row chat.js draws on /chat are the same row — which is
    // the whole reason the mark is a shared component and the monogram is
    // derived on the server (js/components/agent_mark.js).
    const kind = window.agentMark && window.agentMark.register(s);
    if (kind === "named" || kind === "gone") link.appendChild(window.agentMark.el(s));

    const label = document.createElement("span");
    label.className = "cloud-chat-list-label";
    label.textContent = s.title || "Untitled chat";
    link.appendChild(label);

    // Live status dot, from the same owner chat.js's copy of this renderer
    // calls (js/chat_session_status.js) — the whole point of having one owner
    // is that a conversation reads the same off /chat as on it. Guarded: the
    // module ships beside this script under the same `can_chat` gate, so a
    // failed load costs the dot and nothing else.
    if (window.agnesSessionStatus) window.agnesSessionStatus.decorateRow(li, s);

    if (s.surface === "slack_dm" || s.surface === "slack_thread") {
      const badge = document.createElement("span");
      badge.className = "cloud-chat-surface-badge";
      badge.textContent = "Slack";
      badge.setAttribute("aria-hidden", "true");
      link.appendChild(badge);
    } else if (s.unattended) {
      // "You didn't start this" — a scheduled run or a delegation. These are
      // filtered out of the recent feed below; the pill is for the ones that
      // reach the rail anyway, by being pinned.
      const badge = document.createElement("span");
      badge.className = "chat-origin-badge";
      badge.textContent = "Automated";
      badge.setAttribute("aria-hidden", "true");
      link.appendChild(badge);
    }

    // Pinned-state indicator. NOT a control — the pin ACTION lives in the row
    // menu now, so without this a pinned row would look identical to any other
    // once the "Pinned" header scrolled out of view. Filled (rail.css) and
    // aria-hidden: the row's group header already names the state for AT.
    if (s.pinned) {
      const flag = document.createElement("span");
      flag.className = "cloud-chat-pin-flag";
      flag.setAttribute("aria-hidden", "true");
      flag.innerHTML = PIN_SVG;
      link.appendChild(flag);
    }

    // One "⋮" for all three row actions (Pin/Unpin · Rename · Archive). Inline
    // icon buttons don't scale in a ~250px rail, and the shared component keeps
    // the menu identical to chat.js's copy. Absent if the component failed to
    // load — the row still opens the conversation, which is its main job.
    if (window.chatRowMenu) {
      li.appendChild(
        window.chatRowMenu.trigger({
          session: s,
          onPin: (pinned) => setPinned(s.id, pinned),
          onRename: () => renameSession(s),
          onArchive: () => archiveSession(s, { confirm: true }),
        }),
      );
    }
    return li;
  }

  function render(sessions) {
    // Every action re-renders, and the menu is body-appended (not a child of the
    // row) — so without this an open panel would survive the wipe and hover over
    // a row it no longer belongs to.
    if (window.chatRowMenu) window.chatRowMenu.close();
    list.innerHTML = "";
    // Pinned rows go to the Pinned section; everything else to the dated feed.
    // Without that section's list they fall back to the head of the feed, which
    // is the pre-sections behavior (the server already sorts pinned-first).
    // Only conversations with a message in them. An empty session (a "+ New
    // chat" nobody typed into yet) has nothing to return to, and drawing it
    // made an "Untitled chat" row appear, linger as a ghost after a reload and
    // vanish when the server's empty-session sweep caught up. Same rule as
    // chat.js's `_showsInRail`; `undefined` (a server that does not project
    // the count) keeps the row.
    const shown = sessions.filter((s) => s.message_count !== 0 && s.agent_is_default !== false);
    const pinned = pinnedList ? shown.filter((s) => s.pinned) : [];
    const dated = (pinnedList ? shown.filter((s) => !s.pinned) : shown).filter(
      // Conversations the caller never started — a scheduled run, or one agent
      // delegating to another. Both create a real `Surface.API` session owned
      // by the caller, so they have always appeared here looking exactly like
      // work someone did. One agent on a daily schedule makes thirty a month
      // against a five-row feed whose job is "put me back into what I was
      // doing", so they are kept out of it and stay on /chats, which has a
      // filter and a search box. A PIN still wins (it is handled above, and is
      // an explicit "keep this in front of me"). chat.js mirrors this in
      // `_isBackgroundRun`, which additionally exempts the OPEN conversation —
      // a page this file draws has no open conversation to exempt.
      (s) => !s.unattended,
    );
    if (pinnedList) {
      pinnedList.innerHTML = "";
      for (const s of pinned) pinnedList.appendChild(makeRow(s));
    }
    for (const s of dated.slice(0, RAIL_RECENT_LIMIT)) list.appendChild(makeRow(s));
    if (emptyEl) emptyEl.hidden = shown.length > 0;
    // Reveal/hide each section for what it now holds, and re-apply its state.
    railSectionsSync();
  }

  function refusedTitleHint(err) {
    const detail = err && err.detail;
    return detail && detail.kind === "invalid_title" && typeof detail.hint === "string"
      ? detail.hint
      : null;
  }

  function railFailed(what, err) {
    if (window.appToast) {
      window.appToast({ msg: `${what}: ${refusedTitleHint(err) || (err && err.message)}`, kind: "error" });
    }
  }

  function announceChange(change) {
    document.dispatchEvent(new CustomEvent("agnes:chat-session-changed", { detail: change }));
  }

  async function setPinned(id, pinned) {
    try {
      await api(`/api/chat/sessions/${id}/pin`, {
        method: "PUT",
        body: JSON.stringify({ pinned }),
      });
    } catch (err) {
      railFailed(`Could not ${pinned ? "pin" : "unpin"}`, err);
      return;
    }
    announceChange({ id, pinned });
    await load(); // re-fetch so the row moves into (or out of) the Pinned group
  }

  async function renameSession(s) {
    if (typeof window.promptModal !== "function") return;
    const next = await window.promptModal({
      title: "Rename conversation",
      message: "This is the name shown in your Chats list.",
      defaultValue: s.title || "",
      placeholder: "Conversation name",
      confirmText: "Rename",
    });
    // null = cancelled/Escape. An unchanged or blank-only title is a no-op
    // rather than a request the server would just 400.
    if (next === null) return;
    const title = next.trim();
    if (!title || title === (s.title || "")) return;
    try {
      await api(`/api/chat/sessions/${s.id}/title`, {
        method: "PUT",
        body: JSON.stringify({ title }),
      });
    } catch (err) {
      railFailed("Could not rename", err);
      return;
    }
    announceChange({ id: s.id, title });
    await load();
  }

  // Archive — the soft delete `DELETE /api/chat/sessions/{id}`, restorable from
  // /chats → Archived. Permanent delete is offered only on /chats (see
  // chat_row_menu.js's header); the copy must not promise one here.
  async function archiveSession(s, opts) {
    // `s` may be a bare id (internal callers) or a session object (the menu,
    // which needs the title for the confirmation copy).
    const id = typeof s === "string" ? s : s.id;
    const name = typeof s === "string" ? "this conversation" : s.title || "this conversation";
    if (opts && opts.confirm && typeof window.confirmModal === "function") {
      const ok = await window.confirmModal({
        title: "Archive conversation?",
        message: `"${name}" moves out of your conversation list. You can restore it from Chats → Archived.`,
        confirmText: "Archive",
        danger: false, // reversible — confirmModal is destructive by default
      });
      if (!ok) return;
    }
    try {
      await api(`/api/chat/sessions/${id}`, { method: "DELETE" });
    } catch (err) {
      railFailed("Could not archive", err);
      return;
    }
    announceChange({ id, archived: true });
    await load();
  }

  async function load() {
    try {
      const pending = api(document.documentElement?.dataset?.look === "next" ? "/api/chat/sessions?collapse=1" : "/api/chat/sessions");
      const seen = { at: 0, promise: pending };
      window.agnesSessionsSeen = seen;
      const sessions = await pending.catch((err) => {
        if (window.agnesSessionsSeen === seen) window.agnesSessionsSeen = null;
        throw err;
      });
      seen.at = Date.now();
      // A retry that succeeds must clear a failed state left over from an
      // earlier attempt — otherwise a transient blip stays on screen forever.
      if (failedEl) failedEl.hidden = true;
      render(
        Array.isArray(sessions)
          ? sessions.filter((s) => !(window.railAgents && (s.agent_thread === "main" || s.agent_thread === "topic")))
          : [],
      );
    } catch (_) {
      // TCRD-207 (DES-153): the fetch did NOT complete — a distinct FAILED
      // state, never the EMPTY one. The conversations may well still be
      // there; this page just couldn't confirm it, which used to read as
      // "you have no conversations" (indistinguishable from an account that
      // genuinely has none, or one that lost access to the list).
      if (emptyEl) emptyEl.hidden = true;
      if (failedEl) failedEl.hidden = false;
    }
  }

  if (failedEl) {
    const retryBtn = failedEl.querySelector("[data-state-retry]");
    if (retryBtn) retryBtn.addEventListener("click", load);
  }

  afterEmbeddedPaint(load);

  // See the note at the top of this file: the one hook another page needs to
  // keep this feed honest. Merged into whatever the rail already published
  // rather than assigned, so the sections API above survives (and so the order
  // of the two blocks stops mattering).
  window.railChatHistory = Object.assign(window.railChatHistory || {}, { reload: load });
})();
