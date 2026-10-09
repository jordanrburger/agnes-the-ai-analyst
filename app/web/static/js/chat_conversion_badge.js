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

  function render(status) {
    const label = LABELS[status];
    if (!label) return null;
    const badge = document.createElement("span");
    badge.className = "cloud-chat-conversion-badge";
    badge.dataset.conversion = status;
    badge.textContent = label;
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

  function sentTracker({ fetchList, getChatId, setTimer = setTimeout, clearTimer = clearTimeout }) {
    const tracked = new Map();
    let pollTimer = null;
    let kickTimer = null;
    let polls = 0;
    let running = false;

    function forget() {
      for (const [chip, entry] of tracked) {
        if (chip.isConnected) entry.seen = true;
        else if (entry.seen) tracked.delete(chip);
      }
    }

    function show(chip, entry, status) {
      entry.fetched = true;
      if (entry.status === status) return;
      entry.status = status;
      if (entry.badge) entry.badge.remove();
      entry.badge = status ? render(status) : null;
      if (entry.badge) chip.appendChild(entry.badge);
    }

    function wantsAnother() {
      return [...tracked.values()].some((entry) => !entry.fetched);
    }

    function schedulePoll() {
      if (pollTimer !== null) return;
      if (![...tracked.values()].some((entry) => entry.status === "pending")) return;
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
        const chatId = getChatId();
        for (const [chip, entry] of tracked) show(chip, entry, pickConversion(listed, entry.name, chatId));
      }
      if (wantsAnother()) kick();
      else schedulePoll();
    }

    function kick() {
      if (kickTimer !== null) return;
      kickTimer = setTimer(() => {
        kickTimer = null;
        refresh();
      }, 0);
    }

    function track(chip, name) {
      if (!isConvertible(name)) return;
      tracked.set(chip, { name, status: null, badge: null, fetched: false, seen: false });
      polls = 0;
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
