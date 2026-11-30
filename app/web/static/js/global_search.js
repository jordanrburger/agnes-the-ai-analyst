(function () {
  "use strict";

  const KNOWLEDGE_LABELS = { table: "Table", metric: "Metric", glossary: "Term", knowledge: "Knowledge", chunk: "Document", decision: "Decision" };

  function fold(text) {
    return String(text || "").toLowerCase().replace(/[‘’'`]/g, "");
  }

  function words(query) {
    return fold(query).split(/\s+/).filter(Boolean);
  }

  function matches(text, terms) {
    const hay = fold(text);
    return terms.every((t) => hay.indexOf(t) !== -1);
  }

  function looksLikeQuestion(query) {
    return /\?\s*$/.test(query) || words(query).length >= 3;
  }

  function titleRank(row, query) {
    const at = fold(row.title).indexOf(fold(query).trim());
    return at === 0 ? 0 : at !== -1 ? 1 : 2;
  }

  function titleFirst(rows, query) {
    return rows
      .map((row, i) => ({ row: row, i: i, r: titleRank(row, query) }))
      .sort((a, b) => a.r - b.r || a.i - b.i)
      .map((x) => x.row);
  }

  function groupsByTitle(groups, query) {
    return groups
      .map((group, i) => ({ group: group, i: i, r: Math.min.apply(null, group.rows.map((row) => titleRank(row, query))) }))
      .sort((a, b) => a.r - b.r || a.i - b.i)
      .map((x) => x.group);
  }

  function plainText(html) {
    if (!html) return "";
    const text =
      typeof DOMParser === "function"
        ? new DOMParser().parseFromString(String(html), "text/html").body.textContent
        : String(html).replace(/<[^>]*>/g, "");
    return text.replace(/\s+/g, " ").trim();
  }

  function localPath(path) {
    return typeof path === "string" && /^\/(?![/\\])/.test(path) && !/[\\\u0000-\u001f]/.test(path) ? path : null;
  }

  function knowledgeHref(hit) {
    const own = localPath(hit.open && hit.open.path);
    if (own) return own;
    if (hit.type === "table") return hit.table_id ? "/catalog/t/" + encodeURIComponent(hit.table_id) : "/catalog";
    if (hit.type === "metric") return "/semantic-layer?tab=all_metrics";
    if (hit.type === "glossary") return "/semantic-layer?tab=all_glossary";
    if (hit.type === "knowledge") return "/corporate-memory";
    if (hit.type === "chunk") return "/library";
    return null;
  }

  function knowledgeTitle(hit) {
    if (hit.type === "table") return hit.name || "Untitled table";
    if (hit.type === "metric") return hit.display_name || hit.name || "Metric";
    if (hit.type === "glossary") return hit.term || "Term";
    if (hit.type === "knowledge") return hit.title || "Untitled";
    if (hit.type === "chunk") return hit.filename || "Document";
    if (hit.type === "decision") return hit.title || "Decision";
    return "";
  }

  function knowledgeSub(hit) {
    const text = hit.type === "glossary" ? hit.definition : hit.type === "metric" ? hit.description : "";
    return String(text || "").replace(/\s+/g, " ").trim();
  }

  function chatRow(s) {
    return {
      key: "chat:" + s.id,
      icon: "chat",
      title: s.title || "Untitled chat",
      where: "Chat",
      href: "/chat?session=" + encodeURIComponent(s.id),
      chatId: s.id,
    };
  }

  function askRow(text, label, askLabel) {
    return {
      key: "ask:" + text,
      icon: "ask",
      kicker: label ? "" : askLabel,
      title: label || text,
      where: "Chat",
      href: "/chat?q=" + encodeURIComponent(text),
      ask: true,
      askText: text,
    };
  }

  function newChatRow(keyHint) {
    return { key: "new-chat", icon: "compose", title: "New chat", where: keyHint || "", href: "/chat", newChat: true };
  }

  function lookNext() {
    return typeof document !== "undefined" && document.documentElement.dataset.look === "next";
  }

  function pageRow(p) {
    const where = p.where === "Page" && lookNext() ? "Go to" : p.where;
    return { key: "page:" + p.href, icon: "page", title: p.label, sub: p.sub || "", where: where, href: p.href };
  }

  const SECTION_KEYWORDS = {
    data_package: "tables datasets",
    memory_domain: "knowledge facts",
    recipe: "queries analysis analyses",
    mcp_source: "mcp tools servers",
    files: "documents uploads",
  };

  const PLUGIN_SECTIONS = { skill: "skills", plugin: "plugins", mcp_source: "connections" };

  function librarySectionPages(data) {
    const out = [];
    ((data && data.tabs) || []).forEach((tab) => {
      (tab.sections || []).forEach((sec) => {
        const pluginsOn = typeof document !== "undefined" && !!document.getElementById("nav-plugins");
        if (!sec || !sec.key || !sec.label || (pluginsOn && sec.key === "data_app")) return;
        if (pluginsOn && PLUGIN_SECTIONS[sec.key]) {
          out.push({
            label: "Plugins › " + sec.label,
            href: "/plugins?view=" + PLUGIN_SECTIONS[sec.key],
            where: "Page",
            keywords: SECTION_KEYWORDS[sec.key] || "",
            sub: "",
          });
          return;
        }
        const anchor = sec.key === "recipe" ? "recipes" : "lib-sec-" + sec.key;
        out.push({
          label: "Library › " + sec.label,
          href: "/library?section=" + encodeURIComponent(sec.key) + "#" + anchor,
          where: "Page",
          keywords: SECTION_KEYWORDS[sec.key] || "",
          sub: "",
        });
      });
    });
    return out;
  }

  function libraryMatches(data, knowledge, query) {
    const found = [];
    const seen = {};
    let pluginLabel = "Plugins";
    ((data && data.tabs) || []).forEach((tab) => {
      (tab.sections || []).forEach((section) => {
        if (section.key === "plugin" && section.label) pluginLabel = section.label;
        (section.rows || []).forEach((row) => {
          if (!row || !row.name || !localPath(row.detail_path)) return;
          seen[row.key] = true;
          found.push({ row: row, section: section.label || "" });
        });
      });
    });
    (knowledge || []).forEach((hit) => {
      if (!hit || hit.type !== "plugin" || !hit.id || !hit.name || !hit.marketplace_id) return;
      const key = "plugin:" + hit.id;
      if (seen[key]) return;
      seen[key] = true;
      found.push({
        row: {
          key: key,
          name: hit.name,
          description: hit.description || "",
          detail_path: "/marketplace/curated/" + encodeURIComponent(hit.marketplace_id) + "/" + encodeURIComponent(hit.name),
        },
        section: pluginLabel,
      });
    });
    return found
      .map((item, i) => ({ item: item, i: i, r: titleRank({ title: item.row.name }, query) }))
      .sort((a, b) => a.r - b.r || a.i - b.i)
      .slice(0, 6)
      .map((x) => x.item);
  }

  function areaFor(path, admin) {
    if (admin) return "admin";
    const first = String(path || "").split("/")[1] || "";
    if (first === "chats") return "chats";
    if (first === "agents") return "agents";
    if (first === "artifacts") return "artifacts";
    if (["library", "plugins", "marketplace", "data-packages", "memory"].indexOf(first) !== -1) return "library";
    return "";
  }

  function pickAsks(asks, area) {
    const all = asks || [];
    const here = all.filter((a) => area && a.area === area);
    const general = area === "admin" ? [] : all.filter((a) => !a.area);
    return here.concat(general).slice(0, 3);
  }

  function buildGroups(query, st) {
    const groups = [];
    const terms = words(query);
    const chats = st.chats || [];
    if (!terms.length) {
      if (st.unified && st.canChat) groups.push({ label: "New chat", rows: [newChatRow(st.newChatKey)], typed: true, lead: true });
      const asks = st.canChat ? st.asks || [] : [];
      if (asks.length) groups.push({ label: st.askLabel, rows: asks.map((a) => askRow(a.text, a.label, st.askLabel)) });
      const recent = chats.filter((s) => !s.unattended).slice(0, 5).map(chatRow);
      if (recent.length) groups.push({ label: "Recent chats", rows: recent, tagless: true });
      const home = st.admin ? "Admin" : "Page";
      const primary = (st.pages || [])
        .filter((p) => p.where === home && !p.offnav && p.label.indexOf("›") === -1)
        .filter((p) => !(st.unified && p.href === "/chat"))
        .map(pageRow);
      if (primary.length) groups.push({ label: "Go to", rows: primary, tagless: true });
      return groups;
    }
    const topicHits = titleFirst(
      (st.topics || [])
        .filter((t) => matches([t.name, t.area || ""].join(" "), terms))
        .map((t) => ({
          key: "topic:" + t.id,
          icon: "library",
          title: t.name,
          sub: t.area || "",
          where: "Topic",
          href: "/knowledge/topics/" + encodeURIComponent(t.id),
        })),
      query
    ).slice(0, 5);
    if (topicHits.length) groups.push({ label: "Topics", rows: topicHits });
    const pageHits = titleFirst(
      (st.pages || [])
        .filter((p) => matches([p.label, p.where, p.keywords, p.sub].join(" "), terms))
        .sort((a, b) => (st.admin ? (b.where === "Admin") - (a.where === "Admin") : 0))
        .map(pageRow),
      query
    ).slice(0, 6);
    if (pageHits.length) groups.push({ label: lookNext() ? "Places" : "Pages", rows: pageHits });
    const chatHits = titleFirst(chats.filter((s) => matches(s.title, terms)).map(chatRow), query).slice(0, 5);
    if (chatHits.length) groups.push({ label: "Chats", rows: chatHits, tagless: true });
    const agentHits = titleFirst(
      (st.agents || [])
        .filter((a) => !a.is_default && matches((a.name || "") + " " + (a.description || ""), terms))
        .map((a) => ({
          key: "agent:" + a.id,
          icon: "agent",
          avatar: a.id,
          title: a.name || a.slug || "Agent",
          sub: a.description || "",
          where: "Agent",
          href: "/agents?open=" + encodeURIComponent(a.id),
        })),
      query
    ).slice(0, 5);
    if (agentHits.length) groups.push({ label: "Agents", rows: agentHits, tagless: true });
    const server = st.server || {};
    if (server.query === query) {
      const artifactRows = titleFirst(
        (server.artifacts || []).map((a) => ({
          key: "artifact:" + a.id,
          icon: "artifact",
          title: a.title || "Untitled artifact",
          sub: plainText(a.search_snippet) || (a.owner_name ? "By " + a.owner_name : ""),
          where: "Artifact",
          href: "/artifacts/" + encodeURIComponent(a.id),
        })),
        query
      );
      if (artifactRows.length) groups.push({ label: "Artifacts", rows: artifactRows, tagless: true });
      const brainRows = titleFirst(
        (server.brain || []).map((a) => ({
          key: "brain:" + a.id,
          icon: "artifact",
          title: a.title || "Untitled page",
          sub: plainText(a.search_snippet) || "",
          where: "Brain page",
          href: "/artifacts/" + encodeURIComponent(a.id),
        })),
        query
      );
      if (brainRows.length) groups.push({ label: "Brain", rows: brainRows, tagless: true });
      const libraryRows = titleFirst(
        (server.library || []).map((item) => ({
          key: "library:" + item.row.key,
          icon: "library",
          title: item.row.name,
          sub: item.row.description || "",
          where: item.section,
          href: item.row.detail_path,
        })),
        query
      );
      if (libraryRows.length) groups.push({ label: "Library", rows: libraryRows });
      const knowledgeRows = titleFirst(
        (server.knowledge || []).map((hit, i) => ({
          key: "knowledge:" + hit.type + ":" + i + ":" + knowledgeTitle(hit),
          icon: "data",
          title: knowledgeTitle(hit),
          sub: knowledgeSub(hit),
          where: KNOWLEDGE_LABELS[hit.type],
          href: knowledgeHref(hit),
        })),
        query
      );
      if (knowledgeRows.length) groups.push({ label: "Data and knowledge", rows: knowledgeRows });
    }
    const ranked = groupsByTitle(groups, query);
    if (st.canChat) {
      const named = ranked.some((g) => g.rows.some((r) => titleRank(r, query) < 2));
      ranked.unshift({ label: st.askLabel, rows: [askRow(query, "", st.askLabel)], typed: true, lead: looksLikeQuestion(query) && !named });
    }
    return ranked;
  }

  window.AgnesSearch = { buildGroups: buildGroups, fold: fold, looksLikeQuestion: looksLikeQuestion, knowledgeHref: knowledgeHref, areaFor: areaFor, pickAsks: pickAsks, librarySectionPages: librarySectionPages, libraryMatches: libraryMatches, localPath: localPath };

  if (typeof document === "undefined") return;
  const dialog = document.getElementById("agnes-search");
  const input = document.getElementById("global-search");
  const list = document.getElementById("globalSearchResults");
  const status = document.getElementById("globalSearchStatus");
  if (!dialog || !input || !list || typeof dialog.showModal !== "function") return;

  const askLabel = dialog.dataset.askLabel || "";
  const canChat = dialog.dataset.canChat === "1";
  const unified = dialog.dataset.unified === "1";
  const contextChip = document.getElementById("agnesSearchContext");
  let askContext = null;
  const canArtifacts = dialog.dataset.canArtifacts === "1";
  const canAgents = dialog.dataset.canAgents === "1";
  const canBrain = canArtifacts && dialog.dataset.brainPages === "1";
  const wantsTopics = dialog.dataset.knowledge === "1";
  const wantsLibrarySections = dialog.dataset.librarySections === "1";
  const pages = readJSON("agnes-search-pages");
  const allAsks = readJSON("agnes-search-asks");
  let inAdmin = false;
  let asks = [];

  function readPlace() {
    const railNav = document.querySelector("nav.rail");
    inAdmin = !!railNav && railNav.classList.contains("rail-admin-mode");
    asks = pickAsks(allAsks, areaFor(location.pathname, inAdmin));
  }
  readPlace();
  const isMac = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || "");

  const DEBOUNCE_MS = 200;
  const SERVER_MIN_CHARS = 2;
  const KNOWLEDGE_MAX_CHARS = 2000;
  const ICONS = {
    ask: '<path d="M12 3.5 13.9 9 19.5 12 13.9 15 12 20.5 10.1 15 4.5 12 10.1 9z"/>',
    compose: '<path d="M11 4.5H7A2.5 2.5 0 0 0 4.5 7v10A2.5 2.5 0 0 0 7 19.5h10a2.5 2.5 0 0 0 2.5-2.5v-4M17.4 4.4a1.9 1.9 0 0 1 2.7 2.7l-7.3 7.3-3.4.8.8-3.4 7.2-7.4Z"/>',
    page: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    chat: '<path d="M20 12a8 8 0 0 1-11.6 7.1L4 20l.9-4.4A8 8 0 1 1 20 12Z"/>',
    agent: '<rect x="4" y="8" width="16" height="12" rx="3.5"/><path d="M12 4.2v3.8M9.3 13.5h.01M14.7 13.5h.01"/>',
    artifact: '<rect x="4" y="4" width="16" height="16" rx="2.5"/><path d="M8 9h8M8 13h8M8 17h4"/>',
    library: '<path d="M5 4v16M9.5 6v14M14 6v14M17.2 6.4l3.6 13.2"/>',
    data: '<ellipse cx="12" cy="6" rx="7" ry="2.8"/><path d="M5 6v12c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8V6"/>',
  };
  const SHARED_ICONS = { chat: "chat", agent: "agents", artifact: "artifacts", library: "library", data: "data" };

  let chats = [];
  let libraryPages = [];
  let libraryPromise = null;
  let appPages = [];
  let appPagesPromise = null;
  let agents = [];
  let topics = [];
  let topicsPromise = null;
  let server = emptyServer();
  let controller = null;
  let debounceTimer = null;
  let generation = 0;
  let rows = [];
  let active = 0;
  let moved = false;
  let returnFocus = null;
  let pressedOnBackdrop = false;

  document.querySelectorAll("[data-search-shortcut]").forEach((el) => {
    el.textContent = isMac ? "⌘K" : "Ctrl K";
  });

  function readJSON(id) {
    const el = document.getElementById(id);
    try {
      const parsed = JSON.parse(el ? el.textContent : "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch (e) {
      return [];
    }
  }

  function emptyServer() {
    return { query: "", pending: false, failed: false, knowledge: [], library: [], artifacts: [] };
  }

  function getJSON(url, signal) {
    return fetch(url, { credentials: "same-origin", signal: signal }).then((r) => {
      if (!r.ok) throw new Error("http_" + r.status);
      return r.json();
    });
  }

  function loadChats() {
    if (!canChat) return Promise.resolve();
    return getJSON("/api/chat/sessions")
      .then((data) => {
        const all = Array.isArray(data) ? data : (data && data.sessions) || [];
        chats = all.filter((s) => s && s.message_count !== 0);
      })
      .catch(() => undefined);
  }

  function loadAgents() {
    if (!canAgents) return Promise.resolve();
    return getJSON("/api/v1/agents")
      .then((data) => {
        agents = Array.isArray(data) ? data : (data && data.data) || [];
      })
      .catch(() => undefined);
  }

  function loadTopics() {
    if (!wantsTopics || topicsPromise) return topicsPromise || Promise.resolve();
    topicsPromise = getJSON("/api/knowledge/topics")
      .then((data) => {
        topics = ((data && data.topics) || []).map((t) => ({ id: t.id, name: t.name, area: t.area }));
      })
      .catch(() => {
        topicsPromise = null;
      });
    return topicsPromise;
  }

  function loadLibrarySections() {
    if (!wantsLibrarySections) return Promise.resolve();
    if (!libraryPromise) {
      libraryPromise = getJSON("/api/library?limit=1")
        .then((data) => {
          libraryPages = librarySectionPages(data);
        })
        .catch(() => {
          libraryPromise = null;
        });
    }
    return libraryPromise;
  }

  function appMenuPages(data) {
    const out = [];
    ((data && data.sections) || []).forEach((section) => {
      if (!section || !section.label) return;
      (section.items || []).concat(section.more || []).forEach((page) => {
        if (!page || !page.label || !page.href) return;
        out.push({
          label: section.label + " › " + page.label,
          href: page.href,
          where: "Page",
          keywords: section.app_name || "",
          sub: "",
        });
      });
    });
    return out;
  }

  function loadAppPages() {
    if (!appPagesPromise) {
      appPagesPromise = getJSON("/api/app-menu")
        .then((data) => {
          appPages = appMenuPages(data);
        })
        .catch(() => {
          appPages = [];
        });
    }
    return appPagesPromise;
  }

  function runServerSearch(query) {
    if (controller) controller.abort();
    controller = "AbortController" in window ? new AbortController() : null;
    const signal = controller ? controller.signal : undefined;
    const mine = ++generation;
    const q = encodeURIComponent(query);
    server = emptyServer();
    server.query = query;
    server.pending = true;
    const got = { knowledge: [], library: null, artifacts: [], brain: [] };
    const knowledgeTooLong = Array.from(query).length > KNOWLEDGE_MAX_CHARS;
    const tasks = [
      getJSON("/api/library?query=" + q + "&limit=30", signal).then((data) => {
        got.library = data;
      }),
    ];
    if (!knowledgeTooLong) {
      tasks.push(
        getJSON("/api/knowledge/search?q=" + q + "&k=8", signal).then((data) => {
          got.knowledge = (data && data.results) || [];
        })
      );
    }
    if (canArtifacts) {
      tasks.push(
        getJSON("/api/artifacts?q=" + q + "&limit=5&include_trashed=false", signal).then((data) => {
          got.artifacts = ((data && data.data) || []).filter((a) => a && a.id);
        })
      );
    }
    if (canBrain) {
      tasks.push(
        getJSON("/api/artifacts?origin=brain&q=" + q + "&limit=5&include_trashed=false", signal).then((data) => {
          got.brain = ((data && data.data) || []).filter((a) => a && a.id);
        })
      );
    }
    Promise.allSettled(tasks).then((results) => {
      if (mine !== generation) return;
      server = {
        query: query,
        pending: false,
        knowledgeTooLong: knowledgeTooLong,
        failed: results.every((r) => r.status === "rejected"),
        knowledge: got.knowledge.filter((hit) => KNOWLEDGE_LABELS[hit.type] && knowledgeHref(hit)),
        library: libraryMatches(got.library, got.knowledge, query),
        artifacts: got.artifacts,
        brain: got.brain,
      };
      render();
    });
  }

  function icon(row) {
    const name = row.icon;
    const next = document.documentElement.dataset.look === "next";
    if (next && row.avatar) {
      const avatar = document.createElement("span");
      avatar.className = "agnes-search-row-ico agnes-search-row-avatar";
      avatar.setAttribute("aria-hidden", "true");
      avatar.dataset.agentAvatarSize = "16";
      avatar.dataset.agentAvatar = row.avatar;
      return avatar;
    }
    const shared = next && SHARED_ICONS[name] && window.AgnesIconSvg && window.AgnesIconSvg[SHARED_ICONS[name]];
    if (shared) {
      const holder = document.createElement("span");
      holder.innerHTML = shared;
      const svg = holder.firstElementChild;
      svg.classList.add("agnes-search-row-ico");
      return svg;
    }
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "agnes-search-row-ico");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.7");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    svg.innerHTML = ICONS[name] || ICONS.page;
    return svg;
  }

  function setStatus(text) {
    if (!status) return;
    status.textContent = text;
    status.hidden = !text;
  }

  function render() {
    const query = input.value.trim();
    const previous = moved && rows[active] ? rows[active].key : null;
    const groups = buildGroups(query, {
      admin: inAdmin,
      canChat: canChat,
      askLabel: askLabel,
      pages: pages.concat(libraryPages, appPages),
      chats: chats,
      agents: agents,
      topics: topics,
      asks: asks,
      server: server,
      unified: unified,
      newChatKey: window.matchMedia && window.matchMedia("(hover: none)").matches ? "" : isMac ? "⇧⌘O" : "Ctrl Shift O",
    });
    rows = [];
    list.textContent = "";
    groups.forEach((group, gi) => {
      const wrap = document.createElement("div");
      wrap.setAttribute("role", "group");
      if (group.typed) {
        wrap.className = "agnes-search-typed";
        wrap.setAttribute("aria-label", group.label);
      } else {
        const heading = document.createElement("div");
        heading.className = "agnes-search-group";
        heading.id = "agnes-search-group-" + gi;
        heading.textContent = group.label;
        wrap.setAttribute("aria-labelledby", heading.id);
        wrap.appendChild(heading);
      }
      group.rows.forEach((row) => {
        const index = rows.length;
        const el = document.createElement("a");
        el.className = "agnes-search-row" + (row.ask ? " agnes-search-row--ask" : "");
        el.id = "agnes-search-opt-" + index;
        el.href = row.href;
        el.setAttribute("role", "option");
        el.setAttribute("aria-selected", "false");
        el.tabIndex = -1;
        el.appendChild(icon(row));
        const main = document.createElement("span");
        main.className = "agnes-search-row-main";
        if (row.kicker) {
          const kicker = document.createElement("span");
          kicker.className = "agnes-search-row-sub";
          kicker.textContent = row.kicker;
          main.appendChild(kicker);
        }
        const title = document.createElement("span");
        title.className = "agnes-search-row-title";
        title.textContent = row.title;
        main.appendChild(title);
        if (row.sub) {
          const sub = document.createElement("span");
          sub.className = "agnes-search-row-sub";
          sub.textContent = row.sub;
          main.appendChild(sub);
        }
        el.appendChild(main);
        if (row.where && !group.tagless) {
          const where = document.createElement("span");
          where.className = "agnes-search-row-where";
          where.textContent = row.where;
          el.appendChild(where);
        }
        el.addEventListener("mousemove", () => {
          if (active === index) return;
          moved = true;
          setActive(index, false);
        });
        el.addEventListener("click", (e) => {
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
          e.preventDefault();
          choose(index);
        });
        wrap.appendChild(el);
        row.el = el;
        rows.push(row);
      });
      list.appendChild(wrap);
    });
    const terms = query ? query.split(/\s+/).filter(Boolean) : [];
    const searching = query.length >= SERVER_MIN_CHARS && (server.query !== query || server.pending);
    if (server.query === query && server.knowledgeTooLong)
      setStatus(
        "Shorten your query to 2,000 characters to search knowledge. " +
          (server.failed ? "Other results could not be loaded. Try again." : "Other available results are shown.")
      );
    else if (searching) setStatus("Searching…");
    else if (terms.length && server.failed && server.query === query) setStatus("Some results could not be loaded. Try again.");
    else if (!rows.length) setStatus(terms.length ? "No matches." : "Nothing to show yet.");
    else if (terms.length && rows.every((r) => r.ask)) setStatus("No matches.");
    else setStatus("");
    const keep = previous ? rows.findIndex((r) => r.key === previous) : -1;
    const best = groups.length && groups[0].typed && !groups[0].lead && rows.length > 1 ? 1 : 0;
    setActive(keep >= 0 ? keep : best, false);
  }

  function setActive(index, scroll) {
    if (rows[active] && rows[active].el) rows[active].el.setAttribute("aria-selected", "false");
    active = rows.length ? Math.max(0, Math.min(index, rows.length - 1)) : 0;
    const row = rows[active];
    if (row && row.el) {
      row.el.setAttribute("aria-selected", "true");
      input.setAttribute("aria-activedescendant", row.el.id);
      if (scroll) row.el.scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  function askNow(text) {
    setBeam("on");
    const helper = window.AgnesAskContext;
    const question = helper && askContext ? helper.withContext(text, askContext) : text;
    try {
      sessionStorage.setItem("agnes.home.ask", JSON.stringify({ text: question, files: 0, at: Date.now(), send: true }));
      if (window.location.pathname !== "/chat" && typeof window.agnesNavigateInApp === "function" && window.agnesNavigateInApp("/chat")) {
        close();
        setBeam("off");
        return;
      }
      window.location.assign("/chat");
    } catch (e) {
      window.location.assign("/chat?q=" + encodeURIComponent(question));
    }
  }

  function showContext() {
    if (!contextChip) return;
    const helper = window.AgnesAskContext;
    askContext = helper ? helper.read() : null;
    contextChip.hidden = !askContext;
    if (!askContext) return;
    contextChip.querySelector(".agnes-search-context-kind").textContent = "This " + helper.noun(askContext) + ":";
    const name = contextChip.querySelector(".agnes-search-context-name");
    name.textContent = askContext.label;
    name.title = askContext.label;
  }

  const beam = document.getElementById("agnesSearchBeam");

  function setBeam(state) {
    if (beam) beam.dataset.aiBeam = state;
  }

  function syncBeam() {
    if (!beam || beam.dataset.aiBeam === "on") return;
    setBeam(document.activeElement === input || input.value.trim() ? "ready" : "off");
  }

  input.addEventListener("focus", syncBeam);
  input.addEventListener("blur", syncBeam);

  const cancelButton = document.getElementById("agnesSearchCancel");
  if (cancelButton) cancelButton.addEventListener("click", () => close());

  const sendButton = document.getElementById("agnesSearchSend");
  const addButton = document.getElementById("agnesSearchAdd");
  const addMenu = document.getElementById("agnesSearchAddMenu");

  function syncSend() {
    if (sendButton) sendButton.disabled = !input.value.trim();
    if (input.tagName === "TEXTAREA") {
      input.style.height = "";
      if (input.value) input.style.height = input.scrollHeight + "px";
    }
  }

  function setAddMenu(open) {
    if (!addMenu || !addButton) return;
    addMenu.hidden = !open;
    addButton.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      const first = addMenu.querySelector("[data-chat-tool]");
      if (first) first.focus();
    }
  }

  if (sendButton) {
    sendButton.addEventListener("click", () => {
      const text = input.value.trim();
      if (!text) return;
      askNow(text);
    });
  }

  if (addButton && addMenu) {
    addButton.addEventListener("click", () => setAddMenu(addMenu.hidden));
    addMenu.addEventListener("focusout", (e) => {
      if (!e.relatedTarget || !e.relatedTarget.closest || !e.relatedTarget.closest(".agnes-search-add")) setAddMenu(false);
    });
    addMenu.addEventListener("keydown", (e) => {
      const items = Array.from(addMenu.querySelectorAll("[data-chat-tool]"));
      const at = items.indexOf(document.activeElement);
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setAddMenu(false);
        addButton.focus();
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const next = (at + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
        items[next].focus();
      }
    });
    addMenu.querySelectorAll("[data-chat-tool]").forEach((item) => {
      item.addEventListener("click", () => {
        const draft = input.value.trim();
        close();
        try {
          sessionStorage.setItem("agnes.home.tool", JSON.stringify({ tool: item.dataset.chatTool, draft: draft, at: Date.now() }));
        } catch (error) {
          window.location.assign(draft ? "/chat?q=" + encodeURIComponent(draft) : "/chat");
          return;
        }
        window.location.assign("/chat");
      });
    });
    dialog.addEventListener("click", (e) => {
      if (!addMenu.hidden && !e.target.closest(".agnes-search-add")) setAddMenu(false);
    });
  }

  if (contextChip) {
    contextChip.querySelector(".agnes-search-context-clear").addEventListener("click", () => {
      askContext = null;
      contextChip.hidden = true;
      input.focus();
    });
  }

  function choose(index) {
    const row = rows[index];
    if (!row) return;
    if (row.ask) {
      askNow(row.askText || row.title);
      return;
    }
    if (row.chatId) {
      const event = new CustomEvent("agnes:open-chat", { cancelable: true, detail: { id: row.chatId } });
      if (!document.dispatchEvent(event)) {
        close();
        return;
      }
    }
    close();
    window.location.assign(row.href);
  }

  function scheduleServer() {
    const query = input.value.trim();
    if (debounceTimer) clearTimeout(debounceTimer);
    if (query.length < SERVER_MIN_CHARS) {
      if (controller) controller.abort();
      generation++;
      server = emptyServer();
      return;
    }
    debounceTimer = setTimeout(() => runServerSearch(query), DEBOUNCE_MS);
  }

  function open(prefill) {
    if (dialog.open) return;
    returnFocus = document.activeElement;
    readPlace();
    input.value = typeof prefill === "string" ? prefill : "";
    server = emptyServer();
    rows = [];
    active = 0;
    moved = false;
    if (unified) showContext();
    setAddMenu(false);
    setBeam("off");
    dialog.showModal();
    syncSend();
    input.focus();
    if (input.value) input.setSelectionRange(input.value.length, input.value.length);
    syncBeam();
    render();
    if (input.value.trim()) scheduleServer();
    Promise.all([loadChats(), loadAgents(), loadLibrarySections(), loadTopics(), loadAppPages()]).then(() => {
      if (dialog.open) render();
    });
  }

  function close() {
    if (dialog.open) dialog.close();
  }

  dialog.addEventListener("close", () => {
    if (debounceTimer) clearTimeout(debounceTimer);
    if (controller) controller.abort();
    generation++;
    if (returnFocus && typeof returnFocus.focus === "function" && document.contains(returnFocus)) returnFocus.focus();
    returnFocus = null;
  });

  dialog.addEventListener("pointerdown", (e) => {
    pressedOnBackdrop = e.target === dialog;
  });

  dialog.addEventListener("click", (e) => {
    if (e.target === dialog && pressedOnBackdrop) close();
    pressedOnBackdrop = false;
  });

  input.addEventListener("input", () => {
    syncSend();
    syncBeam();
    moved = false;
    render();
    scheduleServer();
  });

  input.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      moved = true;
      setActive(active + 1, true);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      moved = true;
      setActive(active - 1, true);
    } else if (e.key === "Enter" && !(e.shiftKey && input.tagName === "TEXTAREA")) {
      e.preventDefault();
      choose(active);
    }
  });

  window.AgnesSearch.open = open;
  window.AgnesSearch.unified = unified;

  document.querySelectorAll("#rail-search-trigger, [data-search-trigger]").forEach((trigger) => {
    trigger.addEventListener("click", () => open());
  });

  document.addEventListener("keydown", (e) => {
    if (e.defaultPrevented || !(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
    if (e.key !== "k" && e.key !== "K") return;
    e.preventDefault();
    if (dialog.open) close();
    else open();
  });
})();
