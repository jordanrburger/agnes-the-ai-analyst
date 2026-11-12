import type { SessionRow } from './api'
import { pluralWord } from '../../patterns/pluralize'

export const MEMORY_OFF_LABEL = 'Memory off'
export const MEMORY_OFF_HINT = "This chat won't use your saved notes or suggest new ones."
export const MEMORY_ON_TITLE = 'Start this chat without memory'
export const MEMORY_OFF_TITLE = "This chat won't use memory — click to use it"

export const memoryHint = (off: boolean, notes: number) => {
  if (off) return MEMORY_OFF_HINT
  return notes > 0 ? `Using your ${notes} saved ${pluralWord(notes, 'note')}.` : ''
}

export const isPlainChat = (row: SessionRow | undefined, agentPicked: boolean) => {
  if (agentPicked) return false
  if (!row) return true
  return row.agent_is_default && !row.subject && !row.artifact_chat
}

export interface MemoryState {
  inPlay: boolean
  canToggle: boolean
  off: boolean
  headerOff: boolean
}

export const memoryState = ({
  on,
  chatId,
  row,
  hasTurns,
  agentPicked,
  pendingOff,
}: {
  on: boolean
  chatId: string | null
  row: SessionRow | undefined
  hasTurns: boolean
  agentPicked: boolean
  pendingOff: boolean
}): MemoryState => {
  const known = chatId === null || row !== undefined
  const inPlay = on && known && !hasTurns && isPlainChat(row, agentPicked)
  const storedOff = row?.memory_off === true
  return {
    inPlay,
    canToggle: inPlay && chatId === null,
    off: inPlay && (chatId === null ? pendingOff : storedOff),
    headerOff: on && hasTurns && storedOff,
  }
}
