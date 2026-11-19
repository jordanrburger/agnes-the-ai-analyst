import type { ChatNotice, TranscriptState } from './model'

interface TurnStatus {
  outcome?: string | null
  turn_id?: string | null
}

const COPY: Readonly<Record<string, string>> = {
  error: "This answer didn't finish because something went wrong on Agnes's side.",
  budget: 'This answer stopped because the usage limit was reached.',
}

export const failedTurnNotice = (
  state: TranscriptState,
  status: TurnStatus | null | undefined,
  askAgain: (() => void) | null,
): ChatNotice | null => {
  const text = status?.outcome ? COPY[status.outcome] : undefined
  if (!text || !status?.turn_id || state.turnInFlight) return null
  const last = state.items.at(-1)
  if (!last || last.kind !== 'message' || last.message.turnId !== status.turn_id) return null
  return {
    id: `failed-${status.turn_id}`,
    tone: status.outcome === 'budget' ? 'warn' : 'error',
    text,
    ...(askAgain ? { action: { label: 'Ask again', run: askAgain } } : {}),
  }
}
