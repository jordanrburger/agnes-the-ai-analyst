import type { ClientFrame, ServerFrame } from '../../api/chatFrames'
import { QUIESCE_COPY, RECONNECT_FAILED_COPY, SESSION_READ_ONLY_COPY } from './errorCopy'
import {
  encodeClientFrame,
  frameSeq,
  isReplayDuplicate,
  parseServerFrame,
  withLastSeq,
} from './frames'

export const RECONNECT_MAX_ATTEMPTS = 3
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
}

export interface UndeliveredSubmit {
  clientMsgId: string
  text: string
}

export interface StreamDeps {
  openSocket: OpenSocket
  mintTicket: (chatId: string) => Promise<Ticket>
  cancelTurns: (chatId: string, turnIds: string[]) => Promise<void>
  isTurnInFlight: () => boolean
  onFrame: (frame: ServerFrame) => void
  onFullRefresh: () => void
  onStatus: (status: StreamStatus) => void
  onUndelivered: (submits: UndeliveredSubmit[]) => void
  onTurn: (inFlight: boolean) => void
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
  let readOnly = false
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

  const restorePending = () => {
    if (pending.size === 0) return
    const submits = [...pending].map(([clientMsgId, text]) => ({ clientMsgId, text }))
    pending.clear()
    deps.onUndelivered(submits)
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

  const scheduleReconnect = (id: string) => {
    if (attempts >= RECONNECT_MAX_ATTEMPTS) {
      status('failed', RECONNECT_FAILED_COPY)
      deps.onTurn(false)
      restorePending()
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
      status('failed', RECONNECT_FAILED_COPY)
      deps.onTurn(false)
      restorePending()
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
        () => {
          if (at !== gen || chatId !== id) return
          onMintFailure()
        },
      )
    }, delay)
  }

  const handleClose = (id: string, code: number, reason: string) => {
    if (chatId !== id) return
    switch (closeAction(code, reason, readOnly)) {
      case 'read_only':
        markReadOnly(SESSION_READ_ONLY_COPY)
        return
      case 'rejected':
        status('failed', RECONNECT_FAILED_COPY)
        deps.onTurn(false)
        restorePending()
        return
      case 'shutting_down':
        status('closed')
        restorePending()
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
    restorePending()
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
        status('open')
        current.resolveReady(true)
        break
      case 'full_refresh':
        lastSeq = undefined
        deps.onFullRefresh()
        return
      case 'user_message_ack':
      case 'user_message_nack':
        settleSubmit(frame.client_msg_id)
        break
      case 'error':
        settleSubmit(frame.client_msg_id)
        if (frame.kind === 'session_plugins_changed') readOnly = true
        break
      case 'assistant_message':
        attempts = 0
        break
      case 'cancelled':
      case 'done':
        clearStop()
        break
      case 'cancel_result':
        clearStop()
        if (frame.outcome === 'no_runner' || frame.outcome === 'turn_changed') {
          cancelOverHttp(current.chatId)
        }
        break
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
    if (pending.size === 0) deps.onTurn(ticket.turnInFlight)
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

  const open = async (id: string, wsUrl?: string): Promise<void> => {
    gen += 1
    clearRetry()
    clearStop()
    if (chatId !== id) {
      lastSeq = undefined
      lastTurnId = null
      readOnly = false
      pending.clear()
      quiesce = null
    }
    attempts = 0
    chatId = id
    if (readOnly) return
    status('connecting')
    const at = gen
    try {
      const ticket = wsUrl ? { wsUrl, turnInFlight: false } : await deps.mintTicket(id)
      if (at !== gen || chatId !== id) return
      connect(id, ticket)
    } catch {
      if (at !== gen || chatId !== id) return
      scheduleReconnect(id)
    }
  }

  const ensureReady = async (): Promise<Live | null> => {
    if (!chatId || readOnly) return null
    if (!live) {
      attempts = 0
      await open(chatId)
    }
    const current = live
    if (!current) return null
    const ok = await Promise.race([
      current.ready,
      new Promise<boolean>((resolve) => setTimeout(() => resolve(false), READY_TIMEOUT_MS)),
    ])
    return ok && live === current ? current : null
  }

  const send = async (clientMsgId: string, text: string): Promise<boolean> => {
    pending.set(clientMsgId, text)
    const current = await ensureReady()
    if (!current || !pending.has(clientMsgId)) {
      if (pending.delete(clientMsgId)) deps.onUndelivered([{ clientMsgId, text }])
      return false
    }
    const frame: ClientFrame = { type: 'user_msg', text, client_msg_id: clientMsgId }
    current.socket.send(encodeClientFrame(frame))
    return true
  }

  const cancelOverHttp = (id: string) => {
    deps
      .cancelTurns(id, lastTurnId ? [lastTurnId] : [])
      .catch(() => status('failed', RECONNECT_FAILED_COPY))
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
    chatId = null
    teardown()
  }

  return {
    open,
    send,
    stop,
    close,
    pendingCount: () => pending.size,
    lastSeq: () => lastSeq,
  }
}

export type ChatStream = ReturnType<typeof createChatStream>
