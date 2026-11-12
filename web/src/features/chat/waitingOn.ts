import type { TranscriptState } from './model'

export const waitingOn = (state: TranscriptState): 'approval' | 'question' | null => {
  const open = Object.values(state.decisions).filter((card) => card.decision === null)
  if (open.some((card) => card.kind === 'question')) return 'question'
  return open.length > 0 ? 'approval' : null
}
