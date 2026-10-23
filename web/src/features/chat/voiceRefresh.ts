import { isTerminalState } from './voiceCall'
import type { PresenceFrame } from './voicePresence'

export interface VoiceRefreshDeps {
  currentChatId: () => string | null
  turnInFlight: () => boolean
  refresh: (chatId: string) => Promise<boolean>
}

export const createVoiceRefresh = ({ currentChatId, turnInFlight, refresh }: VoiceRefreshDeps) => {
  let pending: string | null = null
  let running = false

  const attempt = async (chatId: string) => {
    if (running) return
    running = true
    try {
      const applied = await refresh(chatId)
      if (applied && pending === chatId) pending = null
    } catch {
      return
    } finally {
      running = false
    }
  }

  return {
    onVoiceFrame: (frame: PresenceFrame) => {
      if (!frame.chatSessionId || frame.chatSessionId !== currentChatId()) return false
      if (!isTerminalState(frame.state) || frame.state === 'rejected') return false
      pending = frame.chatSessionId
      if (turnInFlight()) return false
      void attempt(pending)
      return true
    },
    onTurnEnd: () => {
      if (pending === null) return false
      if (pending !== currentChatId()) {
        pending = null
        return false
      }
      if (turnInFlight()) return false
      void attempt(pending)
      return true
    },
    isPending: () => pending !== null,
  }
}
