import { useState } from 'react'
import type { SessionRow } from './api'
import { memoryState } from './memory'

export const useMemoryChoice = ({
  on,
  chatId,
  row,
  hasTurns,
  agentPicked,
}: {
  on: boolean
  chatId: string | null
  row: SessionRow | undefined
  hasTurns: boolean
  agentPicked: boolean
}) => {
  const [pendingOff, setPendingOff] = useState(false)
  const [seen, setSeen] = useState(chatId)
  if (seen !== chatId) {
    setSeen(chatId)
    setPendingOff(false)
  }
  const state = memoryState({ on, chatId, row, hasTurns, agentPicked, pendingOff })
  return {
    ...state,
    toggle: () => setPendingOff((off) => !off),
    wantsOff: () => on && !agentPicked && chatId === null && pendingOff,
  }
}

export type MemoryChoice = ReturnType<typeof useMemoryChoice>
