import type { ClientFrame, ServerFrame } from '../../api/chatFrames'
import type { ChatAbout } from '../../patterns/askHandoff'
import { errorStatus, type TurnCancel, type TurnStatus } from './api'
import {
  QUIESCE_COPY,
  RECONNECT_FAILED_COPY,
  SEND_FAILURE_COPY,
  SESSION_READ_ONLY_COPY,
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
  type StopEntry,
} from './turnStatus'

export interface SendContext {
  selection?: SelectionWire
  runId?: string
  about?: ChatAbout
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
} as const

export type StreamPhase =
  | 'idle'
  | 'connecting'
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

export type StopTone = 'info' | 'warn' | 'error'

const FATAL_STATUSES: ReadonlySet<number> = new Set([401, 403, 404])
export const isFatalStatus = (error: unknown) => FATAL_STATUSES.has(errorStatus(error))

export interface UndeliveredSubmit {
  clientMsgId: string
  text: string
}

export interface StreamDeps {
  openSocket: OpenSocket
  mintTicket: (chatId: string) => Promise<Ticket>
  cancelTurns: (chatId: string, turnIds: string[]) => Promise<TurnCancel>
  turnStatus: (chatId: string, turnIds: string[]) => Promise<TurnStatus>
  trackedTurnIds: (chatId: string) => string[]
  isTurnInFlight: () => boolean
  onFrame: (frame: ServerFrame) => void
  onFullRefresh: () => void
  onStatus: (status: StreamStatus) => void
  onUndelivered: (submits: UndeliveredSubmit[], note: boolean) => void
  onSendFailure: (copy: string) => void
  onStopCopy: (copy: string, tone: StopTone) => void
  onTicket: (chatId: string, ticket: Ticket) => void
  onOpenFailure: (error: unknown) => void
  onRefused: (error: unknown) => void
  onTurn: (inFlight: boolean) => void
  onConnected: (inFlight: boolean) => void
  onReadOnly: (message: string) => void
}

export type CloseAction =
  | 'rejected'
  | 'shutting_down'
  | 'read_only'
  | 'quiesce_retry'
  | 'final'
  | 'reconnect'

export const closeAction = (code: number, reason: string, readOnly: boolean): CloseAction => {
  if (readOnly || reason === 'session_plugins_changed') return 'read_only'
  if (code === CLOSE.sessionNotFound || code === CLOSE.refused) return 'rejected'
  if (code === CLOSE.shuttingDown) return 'shutting_down'
  if (code === CLOSE.tryAgainLater && reason in QUIESCE_COPY) return 'quiesce_retry'
  if (code === CLOSE.normal) return 'final'
  return 'reconnect'
}

export const reconnectDelay = (attempt: number) => 2 ** attempt * 1000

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
  pingSentAt: number | null
  confirmed: boolean
  frameSeen: boolean
  idlePongs: number
  heartbeat: ReturnType<typeof setInterval>
}

export const createChatStream = (deps: StreamDeps) => {
  let live: Live | null = null
  let chatId: string | null = null
  let lastSeq: number | undefined
  let attempts = 0
  let gen = 0
  let retryTimer: ReturnType<typeof setTimeout> | null = null
  let stopTimer: ReturnType<typeof setTimeout> | null = null
  let quiesce: { startedAt: number; attempt: number } | null = null
  let restart: { startedAt: number; attempt: number } | null = null
  let readOnly = false
  let revoked = false
  let stopLine = createStopLine()
  let stopPoll: ReturnType<typeof setTimeout> | null = null
  let lastTurnId: string | null = null
  const pending = new Map<string, string>()

  const status = (phase: StreamPhase, message?: string) => deps.onStatus({ phase, message })

  const clearRetry = () => {
    if (retryTimer !== null) clearTimeout(retryTimer)
    retryTimer = null
  }

  const clearStop = () => {
    if (stopTimer !== null) clearTimeout(stopTimer)
    stopTimer = null
  }

  const restorePending = (note: boolean) => {
    if (pending.size === 0) return
    const submits = [...pending].map(([clientMsgId, text]) => ({ clientMsgId, text }))
    pending.clear()
    deps.onUndelivered(submits, note)
  }

  const clearStopPoll = () => {
    if (stopPoll !== null) clearTimeout(stopPoll)
    stopPoll = null
  }

  const giveUp = () => {
    status('failed', RECONNECT_FAILED_COPY)
    deps.onTurn(false)
    restorePending(true)
  }

  const teardown = () => {
    if (!live) return
    const old = live
    live = null
    clearInterval(old.heartbeat)
    old.resolveReady(false)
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
    handleClose(current.chatId, ABNORMAL_CLOSE, '')
  }

  const scheduleRestartReconnect = (id: string) => {
    const now = Date.now()
    restart = restart ?? { startedAt: now, attempt: 0 }
    const delay = restartReconnectDelay(restart.startedAt, now, restart.attempt)
    if (delay === null) {
      restart = null
      giveUp()
      return
    }
    restart.attempt += 1
    status('reconnecting')
    reopenAfter(id, delay, () => scheduleRestartReconnect(id))
  }

  const scheduleReconnect = (id: string) => {
    if (restart) {
      scheduleRestartReconnect(id)
      return
    }
    if (attempts >= RECONNECT_MAX_ATTEMPTS) {
      giveUp()
      return
    }
    const delay = reconnectDelay(attempts)
    attempts += 1
    status('reconnecting')
    reopenAfter(id, delay, () => scheduleReconnect(id))
  }

  const scheduleQuiesce = (id: string, reason: string) => {
    const now = Date.now()
    quiesce = quiesce ?? { startedAt: now, attempt: 0 }
    const delay = quiesceDelay(quiesce.startedAt, now, quiesce.attempt)
    if (delay === null) {
      quiesce = null
      giveUp()
      return
    }
    quiesce.attempt += 1
    status('quiescing', QUIESCE_COPY[reason])
    reopenAfter(id, delay, () => scheduleQuiesce(id, reason))
  }

  const reopenAfter = (id: string, delay: number, onMintFailure: () => void) => {
    clearRetry()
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
          if (isFatalStatus(error)) giveUp()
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
    const action = closeAction(code, reason, readOnly)
    if (restart && (action === 'reconnect' || action === 'shutting_down')) {
      scheduleRestartReconnect(id)
      return
    }
    switch (action) {
      case 'read_only':
        markReadOnly(SESSION_READ_ONLY_COPY)
        return
      case 'rejected':
        giveUp()
        return
      case 'shutting_down':
        status('closed')
        restorePending(true)
        return
      case 'quiesce_retry':
        scheduleQuiesce(id, reason)
        return
      case 'final':
        status('closed')
        return
      case 'reconnect':
        scheduleReconnect(id)
    }
  }

  const markReadOnly = (message: string) => {
    readOnly = true
    clearRetry()
    clearStop()
    teardown()
    status('readOnly', message)
    deps.onTurn(false)
    restorePending(false)
    deps.onReadOnly(message)
  }

  const settleSubmit = (clientMsgId: string | null | undefined) => {
    if (clientMsgId) pending.delete(clientMsgId)
  }

  const onServerFrame = (current: Live, frame: ServerFrame) => {
    if (isReplayDuplicate(frame, lastSeq)) return
    const seq = frameSeq(frame)
    if (seq !== null && (lastSeq === undefined || seq > lastSeq)) lastSeq = seq
    if ('turn_id' in frame && typeof frame.turn_id === 'string') lastTurnId = frame.turn_id
    switch (frame.type) {
      case 'ready':
      case 'runner_ready':
        quiesce = null
        restart = null
        status('open')
        current.resolveReady(true)
        break
      case 'full_refresh':
        lastSeq = undefined
        deps.onFullRefresh()
        return
      case 'user_message_ack':
        settleSubmit(frame.client_msg_id)
        break
      case 'user_message_nack':
        settleSubmit(frame.client_msg_id)
        if (frame.reason === 'agent_access') revoked = true
        break
      case 'error':
        settleSubmit(frame.client_msg_id)
        if (frame.kind === 'session_plugins_changed') readOnly = true
        if (frame.kind === 'agent_access') revoked = true
        if (frame.kind === 'server_restarting')
          restart = restart ?? { startedAt: Date.now(), attempt: 0 }
        break
      case 'assistant_message':
        attempts = 0
        break
      case 'cancelled':
      case 'done':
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
    if (frame.type === 'pong' || (frame.type === 'ready' && frame.heartbeat === true)) {
      current.confirmed = true
    }
    if (frame.type === 'pong') {
      const idle = frame.turn_in_flight === false && deps.isTurnInFlight() && pending.size === 0
      current.idlePongs = idle ? current.idlePongs + 1 : 0
      if (current.idlePongs >= HEARTBEAT_IDLE_PONGS) dropSocket(current)
      return
    }
    current.idlePongs = 0
    onServerFrame(current, frame)
  }

  const connect = (id: string, ticket: Ticket) => {
    teardown()
    deps.onTicket(id, ticket)
    if (pending.size === 0) deps.onConnected(ticket.turnInFlight)
    let resolveReady: (ok: boolean) => void = () => {}
    const ready = new Promise<boolean>((resolve) => {
      resolveReady = resolve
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
        handleClose(id, code, reason)
      },
    })
    const current: Live = {
      chatId: id,
      socket,
      ready,
      resolveReady,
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
  }

  const open = async (id: string, wsUrl?: string, report = true): Promise<void> => {
    gen += 1
    clearRetry()
    clearStop()
    if (chatId !== id) {
      lastSeq = undefined
      lastTurnId = null
      readOnly = false
      revoked = false
      stopLine = createStopLine()
      clearStopPoll()
      pending.clear()
      quiesce = null
      restart = null
    }
    attempts = 0
    chatId = id
    if (readOnly || revoked) return
    status('connecting')
    const at = gen
    try {
      const ticket = wsUrl ? { wsUrl, turnInFlight: false } : await deps.mintTicket(id)
      if (at !== gen || chatId !== id) return
      connect(id, ticket)
    } catch (error: unknown) {
      if (at !== gen || chatId !== id) return
      status('closed')
      if (report) deps.onOpenFailure(error)
    }
  }

  const ensureReady = async (): Promise<Live | string | null> => {
    if (!chatId || readOnly || revoked) return null
    if (!live) {
      attempts = 0
      await open(chatId, undefined, false)
    }
    const current = live
    if (!current) return SEND_FAILURE_COPY.droppedBeforeReady
    const ok = await Promise.race([
      current.ready,
      new Promise<boolean | null>((resolve) => setTimeout(() => resolve(null), READY_TIMEOUT_MS)),
    ])
    if (ok === null) return SEND_FAILURE_COPY.notReady('server-ready timeout 30 s')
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

  const send = async (
    clientMsgId: string,
    text: string,
    artifacts: readonly { ref: string }[] = [],
    context: SendContext = {},
  ): Promise<boolean> => {
    pending.set(clientMsgId, text)
    const current = await ensureReady()
    if (current === null || typeof current === 'string' || !pending.has(clientMsgId)) {
      return failSend(clientMsgId, text, typeof current === 'string' ? current : null)
    }
    try {
      const frame: UserMsgWire = {
        type: 'user_msg',
        text,
        client_msg_id: clientMsgId,
        ...(artifacts.length > 0 ? { artifacts: artifacts.map(({ ref }) => ({ ref })) } : {}),
        ...(context.selection ? { selection: context.selection } : {}),
        ...(context.runId ? { reply_to_run_id: context.runId } : {}),
        ...(context.about ? { about: context.about } : {}),
      }
      current.socket.send(encodeClientFrame(frame))
    } catch {
      return failSend(clientMsgId, text, SEND_FAILURE_COPY.droppedBeforeSend)
    }
    return true
  }

  const pollStop = (id: string, ids: string[], startedAt: number, attempt: number) => {
    clearStopPoll()
    const delay = stopPollDelay(startedAt, Date.now(), attempt)
    if (delay === null) return
    stopPoll = setTimeout(() => {
      stopPoll = null
      if (chatId !== id) return
      deps.turnStatus(id, ids).then(
        (st) => {
          if (chatId !== id) return
          const copy = stopLine.merge(stopEntries(st.turns ?? []))
          if (copy) deps.onStopCopy(copy, 'info')
          if (stopLine.hasRequested(ids)) pollStop(id, ids, startedAt, attempt + 1)
        },
        (error: unknown) => {
          if (chatId === id && !isFatalStatus(error)) pollStop(id, ids, startedAt, attempt + 1)
        },
      )
    }, delay)
  }

  const noteStops = (entries: readonly StopEntry[]) => {
    const copy = stopLine.merge(entries)
    if (copy) deps.onStopCopy(copy, 'info')
  }

  const stopTargets = (id: string) => {
    const ids = new Set(deps.trackedTurnIds(id))
    if (lastTurnId) ids.add(lastTurnId)
    return [...ids].slice(0, 8)
  }

  const sendFrame = (frame: ClientFrame): boolean => {
    const current = live
    if (!current || !current.socket.isOpen()) return false
    try {
      current.socket.send(encodeClientFrame(frame))
      return true
    } catch {
      return false
    }
  }

  const cancelOverHttp = (id: string) => {
    deps.cancelTurns(id, stopTargets(id)).then(
      (response) => {
        if (chatId !== id) return
        const entries = response.turns.flatMap((t) => {
          const entry = t.state === 'not_found' ? null : stopEntryFromDecision(t)
          return entry ? [entry] : []
        })
        if (entries.length === 0) {
          deps.onStopCopy(stopSignalCopy(response.signal), 'warn')
          return
        }
        stopLine.follow(entries.map((e) => e.turn_id))
        noteStops(entries)
        const requested = entries.filter((e) => e.stop === 'requested').map((e) => e.turn_id)
        if (requested.length > 0) pollStop(id, requested, Date.now(), 0)
      },
      (error: unknown) => {
        if (chatId !== id) return
        if (isFatalStatus(error)) deps.onRefused(error)
        else deps.onStopCopy(STOP_COPY.failed, 'error')
      },
    )
  }

  const stop = () => {
    const id = chatId
    if (!id) return
    clearStop()
    const current = live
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
    gen += 1
    clearRetry()
    clearStop()
    clearStopPoll()
    chatId = null
    teardown()
  }

  return {
    open,
    send,
    stop,
    close,
    noteStops,
    sendFrame,
    isLive: () => live !== null && live.socket.isOpen(),
    pendingCount: () => pending.size,
    lastSeq: () => lastSeq,
  }
}

export type ChatStream = ReturnType<typeof createChatStream>
