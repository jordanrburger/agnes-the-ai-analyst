export const LIVE_NOTE_SELECTOR = "[data-live-note]";

function applied(result) {
  return !!result && result.ok !== false;
}

export function createVoiceRefresh({ currentChatId, turnInFlight, refresh }) {
  let pending = null;
  let running = false;

  async function attempt(chatId) {
    if (running) return false;
    running = true;
    try {
      const result = await refresh(chatId);
      if (applied(result) && pending === chatId) pending = null;
      return applied(result);
    } catch (_err) {
      return false;
    } finally {
      running = false;
    }
  }

  return {
    onVoiceFrame(frame) {
      if (!frame || !frame.chat_session_id || frame.chat_session_id !== currentChatId()) return false;
      if (frame.state !== "ended" && frame.state !== "failed") return false;
      pending = frame.chat_session_id;
      if (turnInFlight()) return false;
      attempt(pending);
      return true;
    },
    onTurnEnd() {
      if (pending === null) return false;
      if (pending !== currentChatId()) {
        pending = null;
        return false;
      }
      if (turnInFlight()) return false;
      attempt(pending);
      return true;
    },
    isPending() {
      return pending !== null;
    },
  };
}

export async function refreshKeepingNotes({ container, selector, reconcile, chatId }) {
  const notes = container ? Array.from(container.querySelectorAll(selector)) : [];
  const result = await reconcile(chatId);
  if (applied(result) && !result.unchanged && !result.superseded && container) {
    notes.forEach((note) => container.appendChild(note));
  }
  return result;
}
