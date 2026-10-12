export function createVoiceRefresh({ currentChatId, turnInFlight, refresh }) {
  let pending = null;
  return {
    onVoiceFrame(frame) {
      if (!frame || !frame.chat_session_id || frame.chat_session_id !== currentChatId()) return false;
      if (frame.state !== "ended" && frame.state !== "failed") return false;
      if (turnInFlight()) {
        pending = frame.chat_session_id;
        return false;
      }
      refresh(frame.chat_session_id);
      return true;
    },
    onTurnEnd() {
      if (pending === null) return false;
      const chatId = pending;
      if (chatId !== currentChatId()) {
        pending = null;
        return false;
      }
      if (turnInFlight()) return false;
      pending = null;
      refresh(chatId);
      return true;
    },
  };
}
