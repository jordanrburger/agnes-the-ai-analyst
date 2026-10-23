(function () {
  const LABELS = {
    pending: "Converting to PDF",
    ready: "Converted to PDF",
    failed: "PDF conversion failed",
    refused: "Not converted to PDF",
    unavailable: "PDF conversion unavailable",
  };

  const CONVERTIBLE = /\.(docx?|pptx?|potx|odt|odp|rtf)$/i;
  const FAST_POLLS = 30;
  const FAST_DELAY_MS = 10000;
  const SLOW_DELAY_MS = 60000;

  const TONES = {
    pending: ["running", "info", "loader-circle"],
    ready: ["ready", "success", ""],
    failed: ["failed", "destructive", "octagon-alert"],
    refused: ["unavailable", "warning", "triangle-alert"],
    unavailable: ["unavailable", "warning", "triangle-alert"],
  };

  function render(status) {
    const label = LABELS[status];
    if (!label) return null;
    const [tone, colour, shape] = TONES[status];
    const badge = document.createElement("span");
    badge.className = "cloud-chat-conversion-badge";
    badge.dataset.conversion = status;
    badge.innerHTML =
      `<span class="status-mark" data-tone="${tone}" data-colour="${colour}">` +
      (shape
        ? `<svg class="ds-icon status-mark__shape${tone === "running" ? " status-mark__spin" : ""}" aria-hidden="true"><use href="#${shape}"/></svg>`
        : "") +
      `<span class="status-mark__label">${label}</span></span>`;
    return badge;
  }

  function needsPolling(item) {
    return Boolean(item && item.uploadId && item.conversion === "pending");
  }

  function isConvertible(name) {
    return CONVERTIBLE.test(String(name || ""));
  }

  function pickConversion(listed, name, chatId) {
    let best = null;
    for (const upload of Array.isArray(listed) ? listed : []) {
      if (upload.filename !== name) continue;
      const visible = upload.owner_chat_id === chatId || (upload.visible_chat_ids || []).includes(chatId);
      if (!visible) continue;
      if (!best || String(upload.created_at || "") > String(best.created_at || "")) best = upload;
    }
    return best ? best.conversion || null : null;
  }

  const FRESH_MESSAGE_MS = 300000;
  const EMPTY_POLLS = 12;
  const FAILURE_RETRIES = 3;

  function sentTracker({ fetchList, getChatId, setTimer = setTimeout, clearTimer = clearTimeout, now = Date.now }) {
    const tracked = new Map();
    let pollTimer = null;
    let kickTimer = null;
    let polls = 0;
    let failures = 0;
    let sequence = 0;
    let running = false;

    function forget() {
      for (const [chip, entry] of tracked) {
        if (chip.isConnected) entry.seen = true;
        else if (entry.seen) tracked.delete(chip);
      }
    }

    function newestByName() {
      const newest = new Map();
      for (const entry of tracked.values()) {
        const best = newest.get(entry.name);
        if (!best || entry.createdAt > best.createdAt || (entry.createdAt === best.createdAt && entry.order > best.order)) {
          newest.set(entry.name, entry);
        }
      }
      return newest;
    }

    function show(chip, entry, status, newest) {
      entry.fetched = true;
      if (newest.get(entry.name) !== entry) status = null;
      if (status === null) entry.emptyPolls += 1;
      if (entry.status === status) return;
      entry.status = status;
      if (entry.badge) entry.badge.remove();
      entry.badge = status ? render(status) : null;
      if (entry.badge) chip.appendChild(entry.badge);
    }

    function waiting(entry) {
      if (entry.status === "pending") return true;
      return entry.status === null && entry.fresh && entry.emptyPolls < EMPTY_POLLS;
    }

    function release() {
      for (const [chip, entry] of tracked) {
        if (entry.fetched && !waiting(entry)) tracked.delete(chip);
      }
    }

    function schedulePoll() {
      if (pollTimer !== null) return;
      if (![...tracked.values()].some(waiting)) return;
      pollTimer = setTimer(() => {
        pollTimer = null;
        polls += 1;
        refresh();
      }, polls < FAST_POLLS ? FAST_DELAY_MS : SLOW_DELAY_MS);
    }

    async function refresh() {
      if (running) return;
      forget();
      if (!tracked.size) return;
      running = true;
      let listed = null;
      try {
        listed = await fetchList();
      } catch (_err) {
        listed = null;
      }
      running = false;
      if (Array.isArray(listed)) {
        failures = 0;
        const chatId = getChatId();
        const newest = newestByName();
        for (const [chip, entry] of tracked) show(chip, entry, pickConversion(listed, entry.name, chatId), newest);
        release();
        schedulePoll();
        return;
      }
      failures += 1;
      if (failures >= FAILURE_RETRIES) {
        for (const [chip, entry] of tracked) {
          if (entry.status !== "pending") tracked.delete(chip);
        }
        if (!tracked.size) return;
      }
      if (pollTimer === null) {
        pollTimer = setTimer(() => {
          pollTimer = null;
          refresh();
        }, SLOW_DELAY_MS);
      }
    }

    function kick() {
      if (kickTimer !== null) return;
      kickTimer = setTimer(() => {
        kickTimer = null;
        refresh();
      }, 0);
    }

    function track(chip, name, createdAt) {
      if (!isConvertible(name)) return;
      forget();
      const created = createdAt ? Date.parse(createdAt) : NaN;
      const fresh = Number.isNaN(created) || now() - created < FRESH_MESSAGE_MS;
      sequence += 1;
      tracked.set(chip, {
        name,
        status: null,
        badge: null,
        fetched: false,
        seen: false,
        fresh,
        emptyPolls: 0,
        order: sequence,
        createdAt: Number.isNaN(created) ? Infinity : created,
      });
      polls = 0;
      failures = 0;
      if (pollTimer !== null) {
        clearTimer(pollTimer);
        pollTimer = null;
      }
      kick();
    }

    return { track, refresh, size: () => tracked.size };
  }

  window.ChatConversionBadge = { render, needsPolling, isConvertible, pickConversion, sentTracker };
})();
