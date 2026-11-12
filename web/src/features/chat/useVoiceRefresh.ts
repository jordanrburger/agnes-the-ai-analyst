import { useEffect, useRef, useState } from 'react'
import type { PresenceFrame } from './voicePresence'
import { createVoiceRefresh } from './voiceRefresh'

export const useVoiceRefresh = (
  chatId: string | null,
  turnInFlight: boolean,
  refresh: (chatId: string) => Promise<boolean>,
) => {
  const live = useRef({ chatId, turnInFlight, refresh })
  useEffect(() => {
    live.current = { chatId, turnInFlight, refresh }
  })
  const [controller] = useState(() =>
    createVoiceRefresh({
      currentChatId: () => live.current.chatId,
      turnInFlight: () => live.current.turnInFlight,
      refresh: (id) => live.current.refresh(id),
    }),
  )
  useEffect(() => {
    if (!turnInFlight) controller.onTurnEnd()
  }, [turnInFlight, controller])
  return (frame: PresenceFrame) => controller.onVoiceFrame(frame)
}
