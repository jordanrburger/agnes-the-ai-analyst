import type { ServerFrame } from '../../api/chatFrames'
import type { TurnStatus } from './api'

export type TurnRecord = NonNullable<TurnStatus['turns']>[number]
export type StopMark = 'requested' | 'confirmed' | 'unconfirmed'

export interface StopEntry {
  turn_id: string
  stop: StopMark
  state?: string
}

export const TURN_COPY: Readonly<Record<string, string>> = {
  possibly_running: 'This answer may still be running',
  uncertain: 'Cannot confirm whether this answer is still running',
}

export const TURN_OUTCOME_COPY: Readonly<Record<string, string>> = {
  interrupted: 'This answer was interrupted — ask again if you still need it',
  not_answered: 'Not answered — send again',
  stopped: 'Stopped',
}

export const STOP_COPY = {
  requested: 'Stop requested — waiting for confirmation',
  confirmed: 'Stopped',
  confirmedAfterAnswer: 'Stopped — the answer had already finished',
  unconfirmed: 'Stop not confirmed — the answer may still be running',
  sent: 'Stop sent — reload to see where the answer ended',
  nothingRunning: 'Nothing is running to stop',
  failed: 'Could not send Stop — try again',
} as const

export const STOP_POLL_MS = 3000
export const STOP_POLL_MAX_MS = 30_000
export const STOP_POLL_DEADLINE_MS = 1_800_000
export const STOP_MAX_TURNS = 8

const STOP_SIGNAL_SENT = new Set(['delivered', 'forwarded', 'published'])
const STOP_SIGNAL_NOTHING_RUNNING = new Set(['no_runner', 'not_running', 'not_running_here'])
export const PENDING_TURN_STATES: ReadonlySet<string> = new Set([
  'queued',
  'running',
  'stale',
  'quiescing',
])

export const stopSignalCopy = (signal: string | null | undefined): string => {
  if (signal && STOP_SIGNAL_SENT.has(signal)) return STOP_COPY.sent
  if (signal && STOP_SIGNAL_NOTHING_RUNNING.has(signal)) return STOP_COPY.nothingRunning
  return STOP_COPY.unconfirmed
}

export const socketStopCopy = (outcome: string): string | null => {
  if (outcome === 'delivered') return null
  if (outcome === 'published') return STOP_COPY.requested
  return stopSignalCopy(outcome)
}

export const stopEntryFromDecision = (decision: {
  turn_id: string
  state: string
}): StopEntry | null => {
  const { turn_id: turnId, state } = decision
  if (state === 'requested') return { turn_id: turnId, stop: 'requested' }
  if (state === 'unconfirmed') return { turn_id: turnId, stop: 'unconfirmed' }
  if (state === 'stopped') return { turn_id: turnId, stop: 'confirmed', state: 'stopped' }
  if (state === 'finished') return { turn_id: turnId, stop: 'confirmed', state: 'completed' }
  return null
}

export const stopResultCopy = (states: readonly string[]): string | null => {
  const seen = new Set(states)
  if (seen.has('requested')) return STOP_COPY.requested
  if (seen.has('unconfirmed')) return STOP_COPY.unconfirmed
  if (seen.has('stopped')) return STOP_COPY.confirmed
  if (seen.has('finished')) return STOP_COPY.confirmedAfterAnswer
  return null
}

const entryState = (entry: StopEntry) => {
  if (entry.stop === 'requested') return 'requested'
  if (entry.stop === 'unconfirmed') return 'unconfirmed'
  return entry.state === 'completed' ? 'finished' : 'stopped'
}

export const createStopLine = () => {
  const entries = new Map<string, StopEntry & { active: boolean }>()
  let targets: Set<string> | null = null
  const visible = () =>
    targets ? [...targets] : [...entries.keys()].filter((id) => entries.get(id)?.active)
  const copy = () =>
    stopResultCopy(
      visible().flatMap((id) => {
        const entry = entries.get(id)
        return entry ? [entryState(entry)] : []
      }),
    )
  const merge = (turns: readonly StopEntry[]) => {
    if (targets) {
      const known = targets
      const fresh = turns.filter((t) => t.stop === 'requested' && !known.has(t.turn_id))
      if (fresh.length > 0) targets = new Set(fresh.map((t) => t.turn_id))
    }
    for (const turn of turns) {
      const previous = entries.get(turn.turn_id)
      if (previous?.stop === 'confirmed') continue
      entries.set(turn.turn_id, {
        turn_id: turn.turn_id,
        stop: turn.stop,
        state: turn.state ?? previous?.state,
        active: (previous?.active ?? false) || turn.stop !== 'unconfirmed',
      })
    }
    return copy()
  }
  const follow = (ids: readonly string[]) => {
    targets = new Set(ids)
    return copy()
  }
  const hasRequested = (ids: readonly string[]) =>
    ids.some((id) => entries.get(id)?.stop === 'requested')
  return { merge, follow, copy, hasRequested }
}

export type StopLine = ReturnType<typeof createStopLine>

export const stopEntries = (turns: readonly TurnRecord[]): StopEntry[] =>
  turns.flatMap((t) => (t.stop ? [{ turn_id: t.turn_id, stop: t.stop, state: t.state }] : []))

export const stopPollDelay = (startedAt: number, now: number, attempt: number): number | null =>
  now - startedAt >= STOP_POLL_DEADLINE_MS
    ? null
    : Math.min(STOP_POLL_MAX_MS, Math.round(STOP_POLL_MS * 1.5 ** attempt))

export const turnStateReconcileAction = (input: {
  outcome: string | null | undefined
  late: boolean | null | undefined
  busy: boolean
}): 'skip' | 'defer' | 'now' => {
  if (!input.outcome || (input.outcome === 'completed' && !input.late)) return 'skip'
  return input.busy ? 'defer' : 'now'
}

export const BUDGET_REACHED_LINE = 'Tool budget reached.'

export function frameLine(frame: ServerFrame): { text: string; tone: 'warn' } | undefined {
  return frame.type === 'confirmation_required'
    ? { text: BUDGET_REACHED_LINE, tone: 'warn' }
    : undefined
}
