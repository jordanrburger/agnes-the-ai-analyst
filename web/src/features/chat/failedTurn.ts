import { answerBrokeCopy } from './errorCopy'
import type { ChatMessage, ChatNotice, TranscriptState } from './model'

interface TurnStatus {
  outcome?: string | null
  turn_id?: string | null
}

const COPY: Readonly<Record<string, (brand: string) => string>> = {
  error: answerBrokeCopy,
  budget: () => 'This answer stopped because the usage limit was reached.',
}

const DECLINED = new Set(['deny', 'timeout', 'unattended', 'cancelled', 'superseded'])

const declinedIn = (state: TranscriptState, message: ChatMessage) =>
  message.parts.some(
    (part) =>
      (part.type === 'tool' && part.approval !== undefined && DECLINED.has(part.approval)) ||
      (part.type === 'decision' &&
        DECLINED.has(String(state.decisions[part.requestId]?.decision ?? ''))),
  )

export const failedTurnNotice = (
  state: TranscriptState,
  status: TurnStatus | null | undefined,
  askAgain: (() => void) | null,
  brand: string,
): ChatNotice | null => {
  const text = status?.outcome ? COPY[status.outcome]?.(brand) : undefined
  if (!text || !status?.turn_id || state.turnInFlight) return null
  const last = state.items.at(-1)
  if (!last || last.kind !== 'message' || last.message.turnId !== status.turn_id) return null
  if (declinedIn(state, last.message)) return null
  return {
    id: `failed-${status.turn_id}`,
    tone: 'warn',
    text,
    ...(askAgain && status.outcome === 'error'
      ? { action: { label: 'Ask again', run: askAgain } }
      : {}),
  }
}
