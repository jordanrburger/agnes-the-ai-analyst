import type { ClientFrame, ServerFrame, WorkingCopy } from '../../api/chatFrames'
import type { ChatAbout } from '../../patterns/askHandoff'
import { localTimeZone } from '../../patterns/moment'
import { errorStatus, type TurnCancel, type TurnStatus } from './api'
import {
  CONVERSATION_GONE_COPY,
  QUIESCE_COPY,
  SEND_FAILURE_COPY,
  isEngineMissing,
  isReadOnlyKind,
  PLUGINS_UNVERIFIABLE,
  readOnlyCopy,
} from './errorCopy'
import {
  encodeClientFrame,
  frameSeq,
  isReplayDuplicate,
  parseServerFrame,
  withLastSeq,
  type UserMsgWire,
} from './frames'
import type { SelectionWire } from './contextSelection'
import {
  createStopLine,
  socketStopCopy,
  stopEntries,
  stopEntryFromDecision,
  stopPollDelay,
  stopSignalCopy,
  STOP_COPY,
  STOP_MAX_TURNS,
  PENDING_TURN_STATES,
  type StopEntry,
} from './turnStatus'

export interface SendContext {
  selection?: SelectionWire
  runId?: string
  about?: ChatAbout
  workingCopy?: WorkingCopy
  replyTo?: { turnId: string; text: string; own?: boolean }
}

export const RECONNECT_MAX_ATTEMPTS = 3
export const RESTART_RECONNECT_DEADLINE_MS = 120_000
const RESTART_RECONNECT_MAX_DELAY_MS = 10_000
export const HEARTBEAT_INTERVAL_MS = 20_000
export const HEARTBEAT_STALL_MS = 45_000
export const HEARTBEAT_UNCONFIRMED_STALL_MS = 90_000
export const HEARTBEAT_IDLE_PONGS = 2
export const READY_TIMEOUT_MS = 30_000
export const STOP_FALLBACK_MS = 5_000
export const QUIESCE_DEADLINE_MS = 120_000
const QUIESCE_FIRST_DELAY_MS = 2_000
const QUIESCE_MAX_DELAY_MS = 10_000
export const IDLE_RETRY_FIRST_MS = 15_000
export const IDLE_RETRY_MAX_MS = 60_000
export const OUTBOX_DEADLINE_MS = 120_000
const OUTBOX_RETRY_MS = 5_000
const ABNORMAL_CLOSE = 1006

export const CLOSE = {
  normal: 1000,
  serviceRestart: 1012,
  tryAgainLater: 1013,
  ticketRejected: 4401,
  sessionNotFound: 4404,
  refused: 4409,
  coordinationUnavailable: 4503,
  shuttingDown: 4512,
  sandboxStartFailed: 4513,
} as const

export type StreamPhase =
  | 'idle'
  | 'connecting'
  | 'starting'
  | 'open'
  | 'reconnecting'
  | 'quiescing'
  | 'failed'
  | 'closed'
  | 'readOnly'

export interface StreamStatus {
  phase: StreamPhase
  message?: string
}

export interface SocketHandlers {
  onOpen: () => void
  onMessage: (data: string) => void
  onClose: (code: number, reason: string) => void
}

export interface SocketLike {
  isOpen: () => boolean
  send: (data: string) => void
  close: () => void
}

export type OpenSocket = (url: string, handlers: SocketHandlers) => SocketLike

export interface Ticket {
  wsUrl: string
  turnInFlight: boolean
  turnStatus?: TurnStatus
}

export interface PreparedConnection {
  runtimeReady: Promise<boolean>
  adopt: () => boolean
  close: () => void
}

export type StopTone = 'info' | 'warn' | 'error'

const FATAL_STATUSES: ReadonlySet<number> = new Set([401, 403, 404])
export const isFatalStatus = (error: unknown) => FATAL_STATUSES.has(errorStatus(error))
const isTemporaryUnavailable = (error: unknown) => [0, 502, 503, 504].includes(errorStatus(error))

export interface UndeliveredSubmit {
  clientMsgId: string
  text: string
}

export interface StreamDeps {
  openSocket: OpenSocket
  requiresRuntimeReady?: () => boolean
  mintTicket: (chatId: string) => Promise<Ticket>
  cancelTurns: (chatId: string, turnIds: string[]) => Promise<TurnCancel>
  turnStatus: (chatId: string, turnIds: string[]) => Promise<TurnStatus>
  trackedTurnIds: (chatId: string) => string[]
  isTurnInFlight: () => boolean
  isExecutionInFlight?: () => boolean
  onFrame: (frame: ServerFrame) => void
  onFullRefresh: () => void
  onStatus: (status: StreamStatus) => void
  onUndelivered: (submits: UndeliveredSubmit[], note: boolean) => void
  onAdmitting: (clientMsgId: string) => void
  onSendFailure: (copy: string) => void
  onStopCopy: (copy: string, tone: StopTone) => void
  onTicket: (chatId: string, ticket: Ticket) => void
  onRefused: (error: unknown) => void
  onTurn: (inFlight: boolean) => void
  onConnected: (inFlight: boolean) => void
  onReadOnly: (message: string) => void
  isHidden?: () => boolean
  isOnline?: () => boolean
  waitForServer?: () => Promise<void>
}

export type CloseAction =
  | 'rejected'
  | 'plugins_unverifiable'
  | 'shutting_down'
  | 'start_failed'
  | 'read_only'
  | 'quiesce_retry'
  | 'final'
  | 'reconnect'

const AWAITING_IMPORT = 'session_awaiting_import'

export const closeAction = (code: number, reason: string, readOnly: boolean): CloseAction => {
  if (readOnly || isReadOnlyKind(reason)) return 'read_only'
  if (reason === PLUGINS_UNVERIFIABLE) return 'plugins_unverifiable'
  if (code === CLOSE.refused) return 'rejected'
  if (code === CLOSE.shuttingDown) return 'shutting_down'
  if (code === CLOSE.sandboxStartFailed) return 'start_failed'
  if (code === CLOSE.tryAgainLater && reason in QUIESCE_COPY) return 'quiesce_retry'
  if (code === CLOSE.normal) return 'final'
  return 'reconnect'
}

export const reconnectDelay = (attempt: number) => 2 ** attempt * 1000

export const isRuntimeReadyFrame = (frame: ServerFrame, requireConfirmation = true): boolean =>
  frame.type === 'runner_ready' || (!requireConfirmation && frame.type === 'ready')

const isRuntimeStartingFrame = (frame: ServerFrame): boolean =>
  frame.type === 'ready' &&
  frame.heartbeat !== true &&
  typeof frame.steering_supported !== 'boolean'

export const restartReconnectDelay = (
  startedAt: number,
  now: number,
  attempt: number,
): number | null =>
  now - startedAt >= RESTART_RECONNECT_DEADLINE_MS
    ? null
    : Math.min(RESTART_RECONNECT_MAX_DELAY_MS, 2 ** attempt * 1000)

export const quiesceDelay = (startedAt: number, now: number, attempt: number): number | null =>
  now - startedAt >= QUIESCE_DEADLINE_MS
    ? null
    : Math.min(QUIESCE_MAX_DELAY_MS, QUIESCE_FIRST_DELAY_MS * 2 ** attempt)

interface Live {
  chatId: string
  socket: SocketLike
  ready: Promise<boolean>
  resolveReady: (ok: boolean) => void
  admission: Promise<boolean>
  resolveAdmission: (ok: boolean) => void
  admissionReady: boolean
  runnerReady: boolean
  attached: boolean
  pingSentAt: number | null
  confirmed: boolean
  frameSeen: boolean
  idlePongs: number
  heartbeat: ReturnType<typeof setInterval>
}

interface Preparation {
  frames: Map<ServerFrame['type'], ServerFrame>
  timer: ReturnType<typeof setTimeout> | null
}

export const createChatStream = (deps: StreamDeps) => {
  let live: Live | null = null
  let chatId: string | null = null
  let lastSeq: number | undefined
  let attempts = 0
  let startFailures = 0
  let gen = 0
  let retryTimer: ReturnType<typeof setTimeout> | null = null
  let idleTimer: ReturnType<typeof setTimeout> | null = null
  let idleRound = 0
  let dormant = false
  let outage = false
  let refused = false
  const waiting = new Set<string>()
  const nudges = new Set<() => void>()
  let reopening: Promise<boolean> | null = null
  let resolveReopening: ((ok: boolean) => void) | null = null
  let stopTimer: ReturnType<typeof setTimeout> | null = null
  let quiesce: {
    startedAt: number
    attempt: number
    outlasted?: boolean
    upgrade?: boolean
  } | null = null
  let restart: { startedAt: number; attempt: number; outlasted?: boolean } | null = null
  let outlasting: number | null = null
  let runnerRecovery = false
  let runnerRecoveryTimer: ReturnType<typeof setTimeout> | null = null
  let readOnly = false
  // Without a chat engine the server reports the failed hand-over as
  // "awaiting import". That is not the conversation's real state, so it must
  // not lock the conversation once the engine is known to be missing.
  let engineMissing = false
  let readOnlyFromImport = false
  let revoked = false
  let stopLine = createStopLine()
  let stopPoll: ReturnType<typeof setTimeout> | null = null
  let preparation: Preparation | null = null
  let lastTurnId: string | null = null
  const pending = new Map<string, string>()
  const admittedTurns = new Set<string>()
  const queuedAdmissions = new Set<string>()
  const terminalAdmissions = new Set<string>()
  const earlyPending = new Set<string>()
  const resolvedAdmissions = new Set<string>()
  const stopPendingSubmits = new Set<string>()
  const requestedStops = new Set<string>()
  let checkingAdmissions = false

  const status = (phase: StreamPhase, message?: string) => {
    if (preparation) return
    deps.onStatus(
      phase === 'open' && runnerRecovery
        ? { phase: 'reconnecting' }
        : phase === 'open' && live?.admissionReady && !live.runnerReady
          ? { phase: 'starting', message: 'Getting the agent ready…' }
          : { phase, message },
    )
  }

  const clearPreparation = () => {
    if (preparation && preparation.timer !== null) clearTimeout(preparation.timer)
    preparation = null
  }

  const clearRunnerRecovery = () => {
    if (runnerRecoveryTimer !== null) clearTimeout(runnerRecoveryTimer)
    runnerRecoveryTimer = null
    runnerRecovery = false
  }

  const startRuntime = (current: Live) => {
    if (current.runnerReady) {
      current.runnerReady = false
      current.ready = new Promise<boolean>((resolve) => {
        current.resolveReady = resolve
      })
    }
    if (!runnerRecovery) status('starting', 'Getting the agent ready…')
  }

  const recoverRunner = (current: Live) => {
    if (runnerRecovery) return
    runnerRecovery = true
    current.runnerReady = false
    current.ready = new Promise<boolean>((resolve) => {
      current.resolveReady = resolve
    })
    status('reconnecting')
    runnerRecoveryTimer = setTimeout(() => {
      runnerRecoveryTimer = null
      runnerRecovery = false
      if (live === current) dropSocket(current)
    }, QUIESCE_DEADLINE_MS)
  }

  const clearRetry = () => {
    if (retryTimer !== null) clearTimeout(retryTimer)
    retryTimer = null
  }

  const clearIdle = () => {
    if (idleTimer !== null) clearTimeout(idleTimer)
    idleTimer = null
    dormant = false
  }

  const settleReopening = (ok: boolean) => {
    resolveReopening?.(ok)
    reopening = null
    resolveReopening = null
  }

  const clearStop = () => {
    if (stopTimer !== null) clearTimeout(stopTimer)
    stopTimer = null
  }

  const restorePending = (note: boolean) => {
    if (pending.size === 0) return
    const submits = [...pending]
      .filter(([clientMsgId]) => !earlyPending.has(clientMsgId) && !waiting.has(clientMsgId))
      .map(([clientMsgId, text]) => ({ clientMsgId, text }))
    for (const submit of submits) pending.delete(submit.clientMsgId)
    if (submits.length > 0) deps.onUndelivered(submits, note)
    if (earlyPending.size > 0) deps.onFullRefresh()
  }

  const clearStopPoll = () => {
    if (stopPoll !== null) clearTimeout(stopPoll)
    stopPoll = null
  }

  const stopTrying = (phase: StreamPhase, copy?: string) => {
    clearRunnerRecovery()
    clearRetry()
    clearIdle()
    quiesce = null
    restart = null
    settleReopening(false)
    status(phase, copy)
    if (earlyPending.size === 0 && admittedTurns.size === 0 && waiting.size === 0)
      deps.onTurn(false)
    restorePending(true)
  }

  const giveUp = (copy: string) => stopTrying('failed', copy)

  const refuse = (error: unknown) => {
    refused = true
    if (errorStatus(error) === 404) {
      giveUp(CONVERSATION_GONE_COPY)
      return
    }
    stopTrying('closed')
    deps.onRefused(error)
  }

  const rest = () => {
    const id = chatId
    stopTrying('idle')
    if (!id || readOnly || revoked) return
    dormant = true
    const delay = Math.min(IDLE_RETRY_MAX_MS, IDLE_RETRY_FIRST_MS * 2 ** idleRound)
    idleRound += 1
    const at = gen
    idleTimer = setTimeout(() => {
      idleTimer = null
      if (at !== gen || chatId !== id || live || deps.isHidden?.() === true) return
      void openConnection(id)
    }, delay)
  }

  const nudgeWaiting = () => {
    for (const nudge of [...nudges]) nudge()
  }

  const pauseForConnection = (ms: number) =>
    new Promise<void>((resolve) => {
      const done = () => {
        clearTimeout(timer)
        nudges.delete(done)
        resolve()
      }
      const timer = setTimeout(done, ms)
      nudges.add(done)
    })

  const wake = () => {
    nudgeWaiting()
    if (!chatId || live || preparation || readOnly || revoked || refused) return
    if (!dormant && retryTimer === null && outlasting === null) return
    clearIdle()
    clearRetry()
    idleRound = 0
    void openConnection(chatId)
  }

  const teardown = () => {
    if (!live) return
    const old = live
    live = null
    clearInterval(old.heartbeat)
    old.resolveReady(false)
    old.resolveAdmission(false)
    old.socket.close()
  }

  const ping = (current: Live) => {
    current.pingSentAt = Date.now()
    try {
      current.socket.send(encodeClientFrame({ type: 'ping' }))
    } catch {
      current.pingSentAt = null
    }
  }

  const stallDeadline = (current: Live) => {
    if (current.confirmed) return HEARTBEAT_STALL_MS
    return !current.frameSeen && deps.isTurnInFlight() ? HEARTBEAT_UNCONFIRMED_STALL_MS : null
  }

  const dropSocket = (current: Live) => {
    if (live !== current) return
    teardown()
    if (preparation) return
    handleClose(current.chatId, ABNORMAL_CLOSE, '')
  }

  const outlastOutage = (id: string, again: () => void): boolean => {
    if (!deps.waitForServer) return false
    if (outlasting === gen) return true
    const at = gen
    outlasting = at
    void deps.waitForServer().then(() => {
      if (outlasting === at) outlasting = null
      if (at !== gen || chatId !== id || live) return
      again()
    })
    return true
  }

  const scheduleRestartReconnect = (id: string) => {
    outage = true
    const now = Date.now()
    restart = restart ?? { startedAt: now, attempt: 0 }
    const delay = restartReconnectDelay(restart.startedAt, now, restart.attempt)
    if (delay === null) {
      if (
        !restart.outlasted &&
        outlastOutage(id, () => {
          restart = { startedAt: Date.now(), attempt: 0, outlasted: true }
          scheduleRestartReconnect(id)
        })
      )
        return
      restart = null
      rest()
      return
    }
    restart.attempt += 1
    status('reconnecting')
    reopenAfter(id, delay, () => scheduleRestartReconnect(id))
  }

  const scheduleReconnect = (id: string, abnormal = false) => {
    if (restart) {
      scheduleRestartReconnect(id)
      return
    }
    if (quiesce) {
      scheduleQuiesce(id, 'server_upgrading')
      return
    }
    if (attempts >= RECONNECT_MAX_ATTEMPTS) {
      if (abnormal) scheduleQuiesce(id, 'server_upgrading')
      else rest()
      return
    }
    const delay = reconnectDelay(attempts)
    attempts += 1
    status('reconnecting')
    reopenAfter(id, delay, () => scheduleReconnect(id, abnormal))
  }

  const scheduleQuiesce = (id: string, reason: string) => {
    const now = Date.now()
    quiesce = quiesce ?? { startedAt: now, attempt: 0 }
    if (reason === 'server_upgrading') {
      quiesce.upgrade = true
      outage = true
    }
    const delay = quiesceDelay(quiesce.startedAt, now, quiesce.attempt)
    if (delay === null) {
      if (
        quiesce.upgrade === true &&
        !quiesce.outlasted &&
        outlastOutage(id, () => {
          quiesce = { startedAt: Date.now(), attempt: 0, outlasted: true, upgrade: true }
          scheduleQuiesce(id, reason)
        })
      )
        return
      quiesce = null
      rest()
      return
    }
    quiesce.attempt += 1
    status('quiescing', reason === 'server_upgrading' ? undefined : QUIESCE_COPY[reason])
    reopenAfter(id, delay, () => scheduleQuiesce(id, reason))
  }

  const reopenAfter = (id: string, delay: number, onMintFailure: () => void) => {
    clearRetry()
    reopening ??= new Promise<boolean>((resolve) => {
      resolveReopening = resolve
    })
    const at = gen
    retryTimer = setTimeout(() => {
      retryTimer = null
      if (at !== gen || chatId !== id || live) return
      deps.mintTicket(id).then(
        (ticket) => {
          if (at !== gen || chatId !== id || live) return
          connect(id, ticket)
        },
        (error: unknown) => {
          if (at !== gen || chatId !== id) return
          if (isFatalStatus(error)) refuse(error)
          else if (isTemporaryUnavailable(error) && !restart)
            scheduleQuiesce(id, 'server_upgrading')
          else onMintFailure()
        },
      )
    }, delay)
  }

  const handleClose = (id: string, code: number, reason: string) => {
    if (chatId !== id) return
    if (code === CLOSE.serviceRestart && reason !== 'stop_teardown' && !restart) {
      restart = { startedAt: Date.now(), attempt: 0 }
      deps.onFrame({ type: 'error', kind: 'server_restarting' } as ServerFrame)
    }
    if (revoked) {
      status('closed')
      deps.onTurn(false)
      return
    }
    const action =
      engineMissing && reason === AWAITING_IMPORT ? 'final' : closeAction(code, reason, readOnly)
    if (restart && (action === 'reconnect' || action === 'shutting_down')) {
      scheduleRestartReconnect(id)
      return
    }
    switch (action) {
      case 'read_only':
        markReadOnly(readOnlyCopy(reason))
        return
      case 'plugins_unverifiable':
        holdForPluginCheck()
        return
      case 'rejected':
        refused = true
        stopTrying('closed')
        return
      case 'shutting_down':
        clearRunnerRecovery()
        status('closed')
        restorePending(true)
        return
      case 'start_failed':
        startFailures += 1
        if (startFailures <= RECONNECT_MAX_ATTEMPTS) scheduleReconnect(id)
        else rest()
        return
      case 'quiesce_retry':
        scheduleQuiesce(id, reason)
        return
      case 'final':
        clearRunnerRecovery()
        status('closed')
        return
      case 'reconnect':
        if (earlyPending.size > 0) deps.onFullRefresh()
        scheduleReconnect(id, code === ABNORMAL_CLOSE)
    }
  }

  const holdForPluginCheck = () => {
    clearRunnerRecovery()
    clearRetry()
    settleReopening(false)
    clearStop()
    teardown()
    status('closed')
    deps.onTurn(false)
    restorePending(false)
  }

  const markReadOnly = (message: string) => {
    clearRunnerRecovery()
    readOnly = true
    clearRetry()
    settleReopening(false)
    clearStop()
    teardown()
    status('readOnly', message)
    deps.onTurn(false)
    restorePending(false)
    deps.onReadOnly(message)
  }

  const settleSubmit = (clientMsgId: string | null | undefined) => {
    if (clientMsgId) {
      pending.delete(clientMsgId)
      earlyPending.delete(clientMsgId)
    }
  }

  const advanceAdmission = (turnId: string, terminal: boolean) => {
    queuedAdmissions.delete(turnId)
    resolvedAdmissions.add(turnId)
    if (terminal) {
      admittedTurns.delete(turnId)
      terminalAdmissions.add(turnId)
    }
  }

  const noteTurnStatus = (id: string, status: TurnStatus) => {
    if (chatId !== id) return
    for (const turn of status.turns ?? []) {
      const admitted = admittedTurns.has(turn.turn_id)
      const terminal =
        !PENDING_TURN_STATES.has(turn.state) ||
        turn.exec_state === 'ended' ||
        turn.exec_state === 'quiesced' ||
        turn.stop === 'confirmed'
      if (terminal) {
        advanceAdmission(turn.turn_id, true)
      } else if (turn.exec_state !== 'pending') advanceAdmission(turn.turn_id, false)
      else continue
      if (admitted)
        deps.onFrame({
          type: 'turn_state',
          turn_id: turn.turn_id,
          outcome: terminal ? turn.state : undefined,
          exec_state: (
            ['pending', 'reserved', 'delivered', 'ambiguous', 'ended', 'quiesced'] as const
          ).find((value) => value === turn.exec_state),
          evidence: turn.evidence,
          stop: turn.stop,
          late: terminal,
        })
    }
  }

  const noteAccepted = (
    id: string,
    submits: readonly { clientMsgId: string; turnId: string; state?: string }[],
  ) => {
    if (chatId !== id) return
    for (const submit of submits) {
      const known = pending.delete(submit.clientMsgId)
      earlyPending.delete(submit.clientMsgId)
      if (submit.state === 'saved') {
        if (stopPendingSubmits.delete(submit.clientMsgId)) cancelOverHttp(id, [submit.turnId])
        continue
      }
      if (submit.state && submit.state !== 'queued' && submit.state !== 'running') {
        advanceAdmission(submit.turnId, true)
      } else if (known && !terminalAdmissions.has(submit.turnId)) {
        admittedTurns.add(submit.turnId)
        if ((!submit.state || submit.state === 'queued') && !resolvedAdmissions.has(submit.turnId))
          queuedAdmissions.add(submit.turnId)
      }
      if (stopPendingSubmits.delete(submit.clientMsgId)) {
        cancelOverHttp(id, [submit.turnId])
      }
    }
  }

  const onServerFrame = (current: Live, frame: ServerFrame) => {
    if (isReplayDuplicate(frame, lastSeq)) return
    const seq = frameSeq(frame)
    if (seq !== null && (lastSeq === undefined || seq > lastSeq)) lastSeq = seq
    if ('turn_id' in frame && typeof frame.turn_id === 'string') lastTurnId = frame.turn_id
    switch (frame.type) {
      case 'admission_ready':
        if (frame.protocol === 1) {
          current.admissionReady = true
          current.resolveAdmission(true)
          if (earlyPending.size > 0) deps.onFullRefresh()
          if (!runnerRecovery && !current.runnerReady)
            status('starting', 'Getting the agent ready…')
        }
        break
      case 'ready':
      case 'runner_ready':
        if (deps.requiresRuntimeReady?.() === true && isRuntimeStartingFrame(frame))
          startRuntime(current)
        if (isRuntimeReadyFrame(frame, deps.requiresRuntimeReady?.() === true)) {
          if (frame.type === 'runner_ready' || frame.heartbeat !== true) clearRunnerRecovery()
          attempts = 0
          idleRound = 0
          quiesce = null
          restart = null
          if (!runnerRecovery) {
            current.runnerReady = true
            current.resolveReady(true)
          }
          status('open')
          nudgeWaiting()
          if (earlyPending.size > 0) deps.onFullRefresh()
        }
        break
      case 'full_refresh':
        lastSeq = undefined
        deps.onFullRefresh()
        return
      case 'user_message_ack':
        if (frame.client_msg_id && frame.turn_id) {
          noteAccepted(current.chatId, [
            {
              clientMsgId: frame.client_msg_id,
              turnId: frame.turn_id,
              ...(frame.state ? { state: frame.state } : {}),
            },
          ])
        }
        settleSubmit(frame.client_msg_id)
        break
      case 'user_message_nack':
        if (frame.client_msg_id) stopPendingSubmits.delete(frame.client_msg_id)
        settleSubmit(frame.client_msg_id)
        if (frame.reason === 'agent_access') revoked = true
        break
      case 'error':
        if (
          frame.kind === 'subprocess_crashed' &&
          frame.auto_respawn === true &&
          !frame.client_msg_id &&
          pending.size === 0 &&
          (!deps.isTurnInFlight() || (queuedAdmissions.size > 0 && !frame.turn_id))
        )
          recoverRunner(current)
        settleSubmit(frame.client_msg_id)
        if (isEngineMissing(frame.message ?? '', frame.kind ?? '')) {
          engineMissing = true
          if (readOnlyFromImport) readOnly = readOnlyFromImport = false
        }
        if (isReadOnlyKind(frame.kind) && !(engineMissing && frame.kind === AWAITING_IMPORT)) {
          readOnly = true
          readOnlyFromImport = frame.kind === AWAITING_IMPORT
        }
        if (frame.kind === 'agent_access') revoked = true
        if (frame.kind === 'server_restarting')
          restart = restart ?? { startedAt: Date.now(), attempt: 0 }
        break
      case 'assistant_message':
        attempts = 0
        break
      case 'turn_state':
        if (
          frame.stop === 'confirmed' ||
          frame.outcome ||
          (frame.exec_state && frame.exec_state !== 'pending')
        )
          advanceAdmission(
            frame.turn_id,
            frame.stop === 'confirmed' ||
              !!frame.outcome ||
              frame.exec_state === 'ended' ||
              frame.exec_state === 'quiesced',
          )
        break
      case 'cancelled':
      case 'done':
        if (frame.turn_id) advanceAdmission(frame.turn_id, true)
        clearStop()
        break
      case 'cancel_result': {
        clearStop()
        if (frame.outcome === 'no_runner' || frame.outcome === 'turn_changed') {
          cancelOverHttp(current.chatId)
          break
        }
        const copy = socketStopCopy(frame.outcome)
        if (copy) deps.onStopCopy(copy, frame.outcome === 'published' ? 'info' : 'warn')
        break
      }
    }
    deps.onFrame(frame)
  }

  const onMessage = (current: Live, data: string) => {
    if (live !== current) return
    const frame = parseServerFrame(data)
    if (!frame) return
    current.pingSentAt = null
    current.frameSeen = true
    if (
      frame.type === 'runner_ready' ||
      (frame.type === 'ready' && !isRuntimeStartingFrame(frame) && frame.heartbeat !== true)
    ) {
      current.attached = true
      startFailures = 0
    }
    if (preparation) {
      if (frame.type === 'pong') {
        current.confirmed = true
        return
      }
      if (
        frame.type !== 'ready' &&
        frame.type !== 'runner_ready' &&
        frame.type !== 'admission_ready' &&
        frame.type !== 'session_renamed'
      ) {
        teardown()
        return
      }
      if (deps.requiresRuntimeReady?.() === true && isRuntimeStartingFrame(frame)) {
        startRuntime(current)
        preparation.frames.delete('runner_ready')
        preparation.frames.delete('ready')
        if (preparation.timer === null) {
          const prepared = preparation
          prepared.timer = setTimeout(() => {
            prepared.timer = null
            if (preparation === prepared) teardown()
          }, READY_TIMEOUT_MS)
        }
      }
      const previous = preparation.frames.get(frame.type)
      preparation.frames.set(
        frame.type,
        frame.type === 'ready' && previous?.type === 'ready' ? { ...previous, ...frame } : frame,
      )
      if (frame.type === 'admission_ready' && frame.protocol === 1) {
        current.admissionReady = true
        current.resolveAdmission(true)
      }
      if (isRuntimeReadyFrame(frame, deps.requiresRuntimeReady?.() === true)) {
        current.runnerReady = true
        current.resolveReady(true)
      }
      if (current.runnerReady) {
        if (preparation.timer !== null) clearTimeout(preparation.timer)
        preparation.timer = null
      }
      return
    }
    if (frame.type === 'pong' || (frame.type === 'ready' && frame.heartbeat === true)) {
      current.confirmed = true
      if (current.attached || !current.admissionReady) {
        attempts = 0
        quiesce = null
      }
      if (current.runnerReady || current.admissionReady || deps.requiresRuntimeReady?.() !== true)
        status('open')
    }
    if (frame.type === 'pong') {
      const idle = frame.turn_in_flight === false && deps.isTurnInFlight() && pending.size === 0
      current.idlePongs = idle ? current.idlePongs + 1 : 0
      if (current.idlePongs >= HEARTBEAT_IDLE_PONGS) {
        const executing =
          deps.isExecutionInFlight?.() ??
          [...admittedTurns].some((turnId) => !queuedAdmissions.has(turnId))
        if (queuedAdmissions.size === 0 || executing) dropSocket(current)
        else if (!checkingAdmissions) {
          checkingAdmissions = true
          current.idlePongs = 0
          const at = gen
          Promise.allSettled(
            turnBatches([...queuedAdmissions]).map((ids) => deps.turnStatus(current.chatId, ids)),
          ).then((results) => {
            if (at !== gen) return
            checkingAdmissions = false
            if (live !== current) return
            for (const result of results)
              if (result.status === 'fulfilled') noteTurnStatus(current.chatId, result.value)
          })
        }
      }
      return
    }
    current.idlePongs = 0
    onServerFrame(current, frame)
  }

  const connect = (id: string, ticket: Ticket) => {
    outage = false
    teardown()
    if (!preparation) {
      if (ticket.turnStatus) noteTurnStatus(id, ticket.turnStatus)
      deps.onTicket(id, ticket)
      if (pending.size === 0 && admittedTurns.size === 0) deps.onConnected(ticket.turnInFlight)
    }
    const turns = ticket.turnStatus?.turns ?? []
    if (
      !ticket.turnInFlight &&
      !turns.some(
        (turn) =>
          (turn.state === 'queued' || turn.state === 'running') && turn.exec_state !== 'pending',
      )
    ) {
      for (const turn of turns) {
        if (
          turn.state !== 'queued' ||
          turn.exec_state !== 'pending' ||
          turn.stop ||
          terminalAdmissions.has(turn.turn_id) ||
          resolvedAdmissions.has(turn.turn_id)
        )
          continue
        admittedTurns.add(turn.turn_id)
        queuedAdmissions.add(turn.turn_id)
        deps.onFrame({ type: 'turn_state', turn_id: turn.turn_id, exec_state: 'pending' })
      }
    }
    let resolveReady: (ok: boolean) => void = () => {}
    const ready = new Promise<boolean>((resolve) => {
      resolveReady = resolve
    })
    let resolveAdmission: (ok: boolean) => void = () => {}
    const admission = new Promise<boolean>((resolve) => {
      resolveAdmission = resolve
    })
    const holder: { current: Live | null } = { current: null }
    const socket = deps.openSocket(withLastSeq(ticket.wsUrl, lastSeq), {
      onOpen: () => {
        if (holder.current && live === holder.current) ping(holder.current)
      },
      onMessage: (data) => {
        if (holder.current) onMessage(holder.current, data)
      },
      onClose: (code, reason) => {
        const current = holder.current
        if (!current || live !== current) return
        teardown()
        if (preparation) return
        handleClose(id, code, reason)
      },
    })
    const current: Live = {
      chatId: id,
      socket,
      ready,
      resolveReady,
      admission,
      resolveAdmission,
      admissionReady: false,
      runnerReady: false,
      attached: false,
      pingSentAt: null,
      confirmed: false,
      frameSeen: false,
      idlePongs: 0,
      heartbeat: setInterval(() => {
        if (live !== current || !socket.isOpen()) return
        if (current.pingSentAt === null) {
          ping(current)
          return
        }
        const deadline = stallDeadline(current)
        if (deadline !== null && Date.now() - current.pingSentAt >= deadline) dropSocket(current)
      }, HEARTBEAT_INTERVAL_MS),
    }
    holder.current = current
    live = current
    settleReopening(true)
  }

  const openConnection = async (
    id: string,
    wsUrl?: string,
    prepared: Preparation | null = null,
  ): Promise<void> => {
    if (preparation) teardown()
    clearPreparation()
    preparation = prepared
    gen += 1
    checkingAdmissions = false
    clearRetry()
    clearIdle()
    if (chatId !== id) settleReopening(false)
    clearStop()
    if (chatId !== id) {
      clearRunnerRecovery()
      lastSeq = undefined
      lastTurnId = null
      readOnly = false
      engineMissing = false
      readOnlyFromImport = false
      revoked = false
      stopLine = createStopLine()
      clearStopPoll()
      pending.clear()
      admittedTurns.clear()
      queuedAdmissions.clear()
      terminalAdmissions.clear()
      earlyPending.clear()
      resolvedAdmissions.clear()
      stopPendingSubmits.clear()
      requestedStops.clear()
      quiesce = null
      restart = null
    }
    attempts = 0
    startFailures = 0
    refused = false
    chatId = id
    if (readOnly || revoked) {
      settleReopening(false)
      return
    }
    status('connecting')
    const at = gen
    try {
      const ticket = wsUrl ? { wsUrl, turnInFlight: false } : await deps.mintTicket(id)
      if (at !== gen || chatId !== id) return
      connect(id, ticket)
    } catch (error: unknown) {
      if (at !== gen || chatId !== id) return
      if (preparation) {
        settleReopening(false)
        return
      }
      if (isTemporaryUnavailable(error)) {
        scheduleQuiesce(id, 'server_upgrading')
        return
      }
      if (isFatalStatus(error)) refuse(error)
      else rest()
    }
  }

  const open = (id: string, wsUrl?: string): Promise<void> => openConnection(id, wsUrl)

  const preconnect = (id: string, wsUrl: string): PreparedConnection => {
    const prepared: Preparation = { frames: new Map(), timer: null }
    void openConnection(id, wsUrl, prepared)
    prepared.timer = setTimeout(() => {
      prepared.timer = null
      if (preparation === prepared) teardown()
    }, READY_TIMEOUT_MS)
    return {
      runtimeReady: live?.ready ?? Promise.resolve(false),
      adopt: () => {
        if (preparation !== prepared || chatId !== id) return false
        const current = live
        clearPreparation()
        if (!current) return false
        deps.onConnected(false)
        status('connecting')
        const frames = [...prepared.frames.values()].sort(
          (a, b) => (frameSeq(a) ?? -1) - (frameSeq(b) ?? -1),
        )
        for (const frame of frames) onServerFrame(current, frame)
        if (current.runnerReady) status('open')
        else if (deps.requiresRuntimeReady?.() === true)
          status('starting', 'Getting the agent ready…')
        return true
      },
      close: () => {
        if (preparation === prepared) close()
      },
    }
  }

  const ensureReady = async (): Promise<Live | string | null> => {
    if (!chatId || preparation || readOnly || revoked || refused) return null
    const id = chatId
    if (!live && !reopening) {
      attempts = 0
      startFailures = 0
      await open(chatId)
    }
    if (!live && reopening) await reopening
    if (chatId !== id) return null
    const current = live
    if (!current) return SEND_FAILURE_COPY.droppedBeforeReady
    const ok = await Promise.race([
      current.ready,
      current.admission,
      new Promise<boolean | null>((resolve) => setTimeout(() => resolve(null), READY_TIMEOUT_MS)),
    ])
    if (ok === null) return SEND_FAILURE_COPY.notReady
    return ok && live === current && current.socket.isOpen()
      ? current
      : SEND_FAILURE_COPY.droppedBeforeReady
  }

  const failSend = (clientMsgId: string, text: string, copy: string | null) => {
    if (!pending.delete(clientMsgId)) return false
    if (copy) deps.onSendFailure(copy)
    deps.onUndelivered([{ clientMsgId, text }], false)
    return false
  }

  const awaitConnection = async (clientMsgId: string): Promise<Live | string | null> => {
    let current: Live | string | null = SEND_FAILURE_COPY.notReady
    let attempt: Promise<Live | string | null> | null = null
    let spent = 0
    let last = Date.now()
    while (pending.has(clientMsgId)) {
      attempt ??= ensureReady()
      const outcome = await Promise.race([
        attempt.then((result) => ({ result })),
        pauseForConnection(OUTBOX_RETRY_MS),
      ])
      const now = Date.now()
      if (deps.isOnline?.() !== false && !outage) spent += Math.min(now - last, OUTBOX_RETRY_MS * 2)
      last = now
      if (outcome) {
        attempt = null
        current = outcome.result
        if (typeof current !== 'string') return current
      }
      if (spent >= OUTBOX_DEADLINE_MS) return current
      if (outcome) await pauseForConnection(OUTBOX_RETRY_MS)
    }
    return current
  }

  const send = async (
    clientMsgId: string,
    text: string,
    artifacts: readonly { ref: string }[] = [],
    context: SendContext = {},
  ): Promise<boolean> => {
    stopPendingSubmits.delete(clientMsgId)
    pending.set(clientMsgId, text)
    waiting.add(clientMsgId)
    const current = await awaitConnection(clientMsgId)
    waiting.delete(clientMsgId)
    if (current === null || typeof current === 'string' || !pending.has(clientMsgId)) {
      return failSend(clientMsgId, text, typeof current === 'string' ? current : null)
    }
    const timeZone = localTimeZone()
    try {
      const frame: UserMsgWire = {
        type: 'user_msg',
        text,
        client_msg_id: clientMsgId,
        ...(current.admissionReady ? { admission_protocol: 1 as const } : {}),
        ...(artifacts.length > 0 ? { artifacts: artifacts.map(({ ref }) => ({ ref })) } : {}),
        ...(context.selection ? { selection: context.selection } : {}),
        ...(context.runId ? { reply_to_run_id: context.runId } : {}),
        ...(context.replyTo
          ? {
              reply_to: {
                turn_id: context.replyTo.turnId,
                text: context.replyTo.text,
                ...(context.replyTo.own ? { own: true } : {}),
              },
            }
          : {}),
        ...(context.about ? { about: context.about } : {}),
        ...(context.workingCopy ? { working_copy: context.workingCopy } : {}),
        ...(timeZone ? { timezone: timeZone } : {}),
      }
      if (current.admissionReady) {
        earlyPending.add(clientMsgId)
        deps.onAdmitting(clientMsgId)
      }
      current.socket.send(encodeClientFrame(frame))
    } catch {
      earlyPending.delete(clientMsgId)
      return failSend(clientMsgId, text, SEND_FAILURE_COPY.droppedBeforeSend)
    }
    return true
  }

  const turnBatches = (ids: string[]) =>
    Array.from({ length: Math.ceil(ids.length / STOP_MAX_TURNS) }, (_, index) =>
      ids.slice(index * STOP_MAX_TURNS, (index + 1) * STOP_MAX_TURNS),
    )

  const pollStop = (id: string, ids: string[], startedAt: number, attempt: number) => {
    clearStopPoll()
    const delay = stopPollDelay(startedAt, Date.now(), attempt)
    if (delay === null) return
    stopPoll = setTimeout(() => {
      stopPoll = null
      if (chatId !== id) return
      Promise.allSettled(turnBatches(ids).map((batch) => deps.turnStatus(id, batch))).then(
        (results) => {
          if (chatId !== id) return
          const entries = results.flatMap((result) => {
            if (result.status !== 'fulfilled') return []
            noteTurnStatus(id, result.value)
            return stopEntries(result.value.turns ?? [])
          })
          noteStops(entries)
          const fatal = results.some(
            (result) => result.status === 'rejected' && isFatalStatus(result.reason),
          )
          if (!fatal && requestedStops.size > 0)
            pollStop(id, [...requestedStops], startedAt, attempt + 1)
        },
      )
    }, delay)
  }

  const noteStops = (entries: readonly StopEntry[]) => {
    const copy = stopLine.merge(entries)
    for (const entry of entries) {
      if (stopLine.hasRequested([entry.turn_id])) requestedStops.add(entry.turn_id)
      else requestedStops.delete(entry.turn_id)
    }
    if (copy) deps.onStopCopy(copy, 'info')
  }

  const stopTargets = (id: string) => {
    const ids = new Set(deps.trackedTurnIds(id))
    for (const turnId of admittedTurns) ids.add(turnId)
    if (lastTurnId) ids.add(lastTurnId)
    return [...ids].filter((turnId) => !terminalAdmissions.has(turnId))
  }

  const sendFrame = (frame: ClientFrame): boolean => {
    const current = live
    if (preparation || !current || !current.socket.isOpen()) return false
    try {
      current.socket.send(encodeClientFrame(frame))
      return true
    } catch {
      return false
    }
  }

  const cancelOverHttp = (id: string, targets = stopTargets(id)) => {
    const batches = targets.length ? turnBatches(targets) : [[]]
    Promise.allSettled(batches.map((batch) => deps.cancelTurns(id, batch))).then((results) => {
      if (chatId !== id) return
      const responses = results.flatMap((result) =>
        result.status === 'fulfilled' ? [result.value] : [],
      )
      const turns = responses.flatMap((response) => response.turns)
      for (const turn of turns) {
        if (turn.state === 'stopped' || turn.state === 'finished') {
          const queued = admittedTurns.has(turn.turn_id)
          advanceAdmission(turn.turn_id, true)
          if (queued)
            deps.onFrame({
              type: 'turn_state',
              turn_id: turn.turn_id,
              stop: 'confirmed',
            })
        }
      }
      const entries: StopEntry[] = [
        ...turns.flatMap((t) => {
          const entry = t.state === 'not_found' ? null : stopEntryFromDecision(t)
          return entry ? [entry] : []
        }),
        ...results.flatMap((result, index) =>
          result.status === 'rejected'
            ? (batches[index] ?? []).map((turn_id) => ({
                turn_id,
                stop: 'unconfirmed' as const,
              }))
            : [],
        ),
      ]
      if (entries.length > 0) {
        stopLine.follow([...new Set([...requestedStops, ...entries.map((e) => e.turn_id)])])
        noteStops(entries)
        if (requestedStops.size > 0) pollStop(id, [...requestedStops], Date.now(), 0)
      }
      const failure = results.find((result) => result.status === 'rejected')
      if (failure?.status === 'rejected') {
        if (isFatalStatus(failure.reason)) deps.onRefused(failure.reason)
        else deps.onStopCopy(STOP_COPY.failed, 'error')
      } else if (entries.length === 0)
        deps.onStopCopy(stopSignalCopy(responses.at(-1)?.signal), 'warn')
    })
  }

  const withdrawWaiting = () => {
    const withdrawn = [...waiting].flatMap((clientMsgId) => {
      const text = pending.get(clientMsgId)
      pending.delete(clientMsgId)
      return text === undefined ? [] : [{ clientMsgId, text }]
    })
    nudgeWaiting()
    if (withdrawn.length > 0) deps.onUndelivered(withdrawn, false)
    return withdrawn.length > 0
  }

  const stop = () => {
    const id = chatId
    if (!id || preparation) return
    clearStop()
    if (withdrawWaiting() && admittedTurns.size === 0 && earlyPending.size === 0) {
      deps.onTurn(false)
      return
    }
    const current = live
    if (admittedTurns.size > 0 || (current?.admissionReady && pending.size > 0)) {
      for (const submit of pending.keys()) stopPendingSubmits.add(submit)
      const targets = stopTargets(id)
      if (targets.length > 0) cancelOverHttp(id, targets)
      return
    }
    if (current && current.socket.isOpen()) {
      current.socket.send(encodeClientFrame({ type: 'cancel' }))
      stopTimer = setTimeout(() => {
        stopTimer = null
        if (chatId === id) cancelOverHttp(id)
      }, STOP_FALLBACK_MS)
      return
    }
    cancelOverHttp(id)
  }

  const close = () => {
    clearPreparation()
    clearRunnerRecovery()
    gen += 1
    clearRetry()
    clearIdle()
    idleRound = 0
    settleReopening(false)
    clearStop()
    clearStopPoll()
    chatId = null
    for (const clientMsgId of waiting) pending.delete(clientMsgId)
    teardown()
    nudgeWaiting()
  }

  const drop = (clientMsgId: string) => {
    if (!waiting.has(clientMsgId) || !pending.delete(clientMsgId)) return false
    nudgeWaiting()
    return true
  }

  return {
    open,
    preconnect,
    send,
    stop,
    close,
    drop,
    wake,
    noteStops,
    noteAccepted,
    noteTurnStatus,
    sendFrame,
    isLive: () => live !== null && live.socket.isOpen(),
    isRuntimeReady: (id: string) => chatId === id && live?.runnerReady === true,
    pendingCount: () => pending.size,
    isQueued: (clientMsgId: string) => waiting.has(clientMsgId),
    lastSeq: () => lastSeq,
  }
}

export type ChatStream = ReturnType<typeof createChatStream>
