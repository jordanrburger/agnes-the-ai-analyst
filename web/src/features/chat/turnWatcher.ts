import { errorStatus, type TurnStatus } from './api'
import { PENDING_TURN_STATES, type TurnRecord } from './turnStatus'

const BUSY_STATES: ReadonlySet<string> = new Set(['running', 'possibly_running', 'uncertain'])
const REFUSED_STATUSES: ReadonlySet<number> = new Set([401, 403, 404])
const MAX_TRACKED_TURNS = 20

export interface TurnWatcherDeps {
  fetchStatus: (chatId: string, turnIds: string[]) => Promise<TurnStatus>
  isHidden: () => boolean
  socketLive: () => boolean
  currentChatId: () => string | null
  submitPending: () => boolean
  renderedAssistantId: () => string | null
  reconcile: (chatId: string) => Promise<boolean>
  onState: (state: TurnStatus['state'], chatId: string) => void
  onRefused: (error: unknown, chatId: string) => void
  onTurnOutcome: (turn: TurnRecord, chatId: string) => void
  onStopTurns: (turns: TurnRecord[], chatId: string) => void
  now?: () => number
  fastMs?: number
  slowMs?: number
  slowAfterMs?: number
}

interface Session {
  chatId: string
  startedAt: number
  state: TurnStatus['state']
  timer: ReturnType<typeof setTimeout> | null
  inFlight: boolean
  paused: boolean
  errored: boolean
  tracked: Set<string>
  reconciling: boolean
  reconcilePending: boolean
  reconciledFor: string | null | undefined
}

export const createTurnWatcher = (deps: TurnWatcherDeps) => {
  const now = deps.now ?? Date.now
  const fastMs = deps.fastMs ?? 3000
  const slowMs = deps.slowMs ?? 15_000
  const slowAfterMs = deps.slowAfterMs ?? 120_000
  let session: Session | null = null
  const carried = new Map<string, Set<string>>()

  const trackedFor = (chatId: string) => {
    for (const key of [...carried.keys()]) if (key !== chatId) carried.delete(key)
    const set = carried.get(chatId) ?? new Set<string>()
    carried.set(chatId, set)
    return set
  }

  const retire = (s: Session) => {
    if (session !== s) return
    if (s.timer !== null) clearTimeout(s.timer)
    session = null
  }

  const alive = (s: Session) => {
    if (session !== s) return false
    if (deps.currentChatId() !== s.chatId || deps.socketLive() || deps.submitPending()) {
      retire(s)
      return false
    }
    return true
  }

  const schedule = (s: Session) => {
    if (s.timer !== null) clearTimeout(s.timer)
    s.timer = null
    if (deps.isHidden()) {
      s.paused = true
      return
    }
    const delay = s.errored || now() - s.startedAt > slowAfterMs ? slowMs : fastMs
    s.timer = setTimeout(() => {
      s.timer = null
      tick(s)
    }, delay)
  }

  const continueOrRetire = (s: Session) => {
    if (!alive(s) || s.inFlight || s.reconciling) return
    if (BUSY_STATES.has(s.state) || s.tracked.size > 0 || s.reconcilePending || s.errored) {
      schedule(s)
    } else retire(s)
  }

  const startReconcile = (s: Session, answerId: string | null) => {
    if (s.reconciling) return
    s.reconciling = true
    s.reconcilePending = true
    const done = (ok: boolean) => {
      s.reconciling = false
      if (session !== s) return
      if (ok) {
        s.reconciledFor = answerId
        s.reconcilePending = false
      }
      continueOrRetire(s)
    }
    deps.reconcile(s.chatId).then(done, () => done(false))
  }

  const absorbTurns = (s: Session, turns: readonly TurnRecord[]) => {
    for (const turn of turns) {
      if (PENDING_TURN_STATES.has(turn.state) || turn.stop === 'requested') {
        if (s.tracked.size < MAX_TRACKED_TURNS) s.tracked.add(turn.turn_id)
      } else if (s.tracked.delete(turn.turn_id)) {
        deps.onTurnOutcome(turn, s.chatId)
      }
    }
    const stops = turns.filter((t) => t.stop)
    if (stops.length > 0) deps.onStopTurns(stops, s.chatId)
  }

  const handle = (s: Session, status: TurnStatus) => {
    s.state = status.state
    deps.onState(status.state, s.chatId)
    absorbTurns(s, status.turns ?? [])
    const answerId = status.last_assistant_message_id
    if (
      answerId !== undefined &&
      answerId !== s.reconciledFor &&
      answerId !== deps.renderedAssistantId()
    ) {
      startReconcile(s, answerId)
    }
    continueOrRetire(s)
  }

  const tick = (s: Session) => {
    if (!alive(s)) return
    if (deps.isHidden()) {
      s.paused = true
      return
    }
    if (s.inFlight) return
    s.inFlight = true
    deps.fetchStatus(s.chatId, [...s.tracked]).then(
      (status) => {
        s.inFlight = false
        if (!alive(s)) return
        s.errored = false
        handle(s, status)
      },
      (error: unknown) => {
        s.inFlight = false
        if (!alive(s)) return
        if (REFUSED_STATUSES.has(errorStatus(error))) {
          retire(s)
          deps.onRefused(error, s.chatId)
          return
        }
        s.errored = true
        s.state = 'uncertain'
        deps.onState('uncertain', s.chatId)
        continueOrRetire(s)
      },
    )
  }

  const stop = () => {
    if (session) retire(session)
  }

  const observe = (chatId: string, status: TurnStatus) => {
    stop()
    const s: Session = {
      chatId,
      startedAt: now(),
      state: status.state,
      timer: null,
      inFlight: false,
      paused: false,
      errored: false,
      tracked: trackedFor(chatId),
      reconciling: false,
      reconcilePending: false,
      reconciledFor: undefined,
    }
    session = s
    handle(s, status)
  }

  const visibilityChanged = () => {
    const s = session
    if (!s) return
    if (deps.isHidden()) {
      if (s.timer !== null) clearTimeout(s.timer)
      s.timer = null
      s.paused = true
      return
    }
    if (s.paused) {
      s.paused = false
      tick(s)
    }
  }

  const trackedIds = (chatId: string) =>
    [...(carried.get(chatId) ?? [])].slice(0, MAX_TRACKED_TURNS)

  const untrack = (chatId: string, turnId: string) => carried.get(chatId)?.delete(turnId)

  return {
    observe,
    stop,
    visibilityChanged,
    trackedIds,
    untrack,
    isActive: () => session !== null,
  }
}

export type TurnWatcher = ReturnType<typeof createTurnWatcher>
