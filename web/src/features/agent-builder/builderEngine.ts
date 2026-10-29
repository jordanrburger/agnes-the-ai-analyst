import type { ServerFrame, ToolCallFrame } from '../../api/chatFrames'
import type { components } from '../../api/schema'
import { parseServerFrame } from '../chat/frames'
import type { ApprovalCard, QuestionCard } from '../chat/model'
import type { OpenSocket, SocketLike } from '../chat/stream'
import { approvalCard, questionSpecs } from '../chat/transcriptReducer'
import { engineErrorCopy, type EnginePhase, type ErrorExtra } from './engineCopy'

export type SessionBody = components['schemas']['CreateSessionBody']

export interface EngineSession {
  id: string
  ws_url: string
}

export class EngineError extends Error {
  constructor(
    message: string,
    readonly kind: string = '',
    readonly status = 0,
  ) {
    super(message)
    this.name = 'EngineError'
  }
}

export class SessionRefused extends Error {
  constructor(
    readonly status: number,
    readonly kind: string,
    readonly hint: string,
    readonly extra: ErrorExtra = {},
  ) {
    super(hint || `HTTP ${status}`)
    this.name = 'SessionRefused'
  }
}

export interface EngineMessage {
  role: 'user' | 'assistant'
  text: string
  pending?: boolean
}

export interface EngineQuestion extends QuestionCard {
  refusal?: string
}

export interface EngineState {
  session: EngineSession | null
  connected: boolean
  msgs: EngineMessage[]
  phase: EnginePhase | null
  err: string | null
  errKind: string | null
  stream: string
  question: EngineQuestion | null
  approval: ApprovalCard | null
}

export const isBusy = (state: EngineState): boolean => state.phase !== null

export interface EngineDeps {
  createSession: (body: SessionBody) => Promise<EngineSession>
  ticket: (sessionId: string) => Promise<string>
  archive: (sessionId: string) => void
  openSocket: OpenSocket
  onPageHide: (listener: () => void) => void
  submitId: () => string
}

export interface EngineOptions {
  label: string
  noun: string
  resolveLabel: string
  resolveSlug: () => Promise<string | null> | string | null
  sessionKey: () => string
  sessionExtras?: () => Partial<SessionBody>
  onAssistant?: (raw: string) => Promise<string | null>
  onToolCall?: (frame: ToolCallFrame) => void
  onRefused?: (text: string) => void
  onHandBack: (text: string) => void
  onSession?: (session: EngineSession, info: { fresh: boolean }) => void
  readOnly?: () => boolean
  archiveOnLeave?: boolean
}

const blank = (): EngineState => ({
  session: null,
  connected: false,
  msgs: [],
  phase: null,
  err: null,
  errKind: null,
  stream: '',
  question: null,
  approval: null,
})

const PRE_PERSIST_KINDS = /^(daily_budget|max_session_tokens|rate_limit|sender_limit)/i

interface Pending {
  id: string
  text: string
  index: number
}

interface OpenHandle {
  settled: boolean
  stopped: boolean
  fail: (error: EngineError) => void
  done: () => void
}

interface Live {
  key: string | null
  socket: SocketLike | null
  pending: Pending | null
  answered: EngineQuestion | null
}

const cancelled = () =>
  new EngineError('The conversation was closed before it connected.', 'cancelled')
const stopped = () => new EngineError('Stopped before the session opened.', 'stopped')

function asEngineError(error: unknown): EngineError {
  if (error instanceof EngineError) return error
  return new EngineError(error instanceof Error ? error.message : String(error))
}

function extraOf(frame: ServerFrame): ErrorExtra {
  return 'retry_after_seconds' in frame ? { retry_after_seconds: frame.retry_after_seconds } : {}
}

export function createBuilderEngine(deps: EngineDeps, opts: EngineOptions) {
  let state = blank()
  let live: Live = { key: null, socket: null, pending: null, answered: null }
  let pendingOpen: OpenHandle | null = null
  let leaveListening = false
  let epoch = 0
  const listeners = new Set<() => void>()

  const readOnly = () => opts.readOnly?.() ?? false
  const copy = (raw: unknown, kind: unknown, extra?: ErrorExtra) =>
    engineErrorCopy(raw, kind, opts.noun, extra, readOnly())

  const emit = () => listeners.forEach((listener) => listener())
  const set = (patch: Partial<EngineState>) => {
    state = { ...state, ...patch }
    emit()
  }
  const setPhase = (phase: EnginePhase | null) => set({ phase })

  function closeSocket(keep?: OpenHandle) {
    live.socket?.close()
    if (pendingOpen && pendingOpen !== keep) {
      const open = pendingOpen
      pendingOpen = null
      open.fail(cancelled())
    }
    live = { ...live, socket: null, key: null }
    state = { ...state, session: null, connected: false }
  }

  function refusalError(failure: unknown): EngineError {
    if (!(failure instanceof SessionRefused)) return asEngineError(failure)
    const { status, kind, hint, extra } = failure
    const message = kind
      ? copy(hint, kind, extra)
      : hint ||
        (status === 401 || status === 403
          ? 'Chat is not enabled on your account — an admin grants it to your group.'
          : `Could not start a preview session (HTTP ${status}).`)
    return new EngineError(message, kind, status)
  }

  function archive(sessionId: string) {
    deps.archive(sessionId)
  }

  function cancel(): boolean {
    if (pendingOpen && !live.socket?.isOpen()) {
      const open = pendingOpen
      pendingOpen = null
      open.stopped = true
      live.socket?.close()
      live = { ...live, socket: null }
      open.fail(stopped())
      set({ stream: '', phase: null, connected: false })
      return true
    }
    return sendFrame({ type: 'cancel' })
  }

  function reset() {
    if (isBusy(state)) cancel()
    closeSocket()
    state = blank()
    live = { key: null, socket: null, pending: null, answered: null }
    epoch += 1
  }

  function restart() {
    const sessionId = state.session?.id
    reset()
    emit()
    if (sessionId) archive(sessionId)
  }

  function watchLeave() {
    if (!opts.archiveOnLeave || leaveListening) return
    leaveListening = true
    deps.onPageHide(() => {
      if (state.session) restart()
    })
  }

  function sendFrame(frame: Record<string, unknown>): boolean {
    if (!live.socket?.isOpen()) return false
    live.socket.send(JSON.stringify(frame))
    return true
  }

  function takeBack(submitId: string | null | undefined) {
    const pending = live.pending
    if (!pending || (submitId && submitId !== pending.id)) return
    live = { ...live, pending: null }
    const row = state.msgs[pending.index]
    if (row && row.role === 'user' && row.text === pending.text)
      state = { ...state, msgs: state.msgs.filter((_, index) => index !== pending.index) }
    if (opts.onRefused) opts.onRefused(pending.text)
    else opts.onHandBack(pending.text)
  }

  function reopenAnswered(message: unknown, kind: unknown) {
    if (!live.answered) return
    const question = { ...live.answered, refusal: copy(message, kind) }
    live = { ...live, answered: null }
    set({ question })
  }

  function onFrame(frame: ServerFrame) {
    switch (frame.type) {
      case 'ready':
      case 'runner_ready': {
        const kind = state.phase?.kind
        if (
          (kind === 'starting' && frame.type === 'runner_ready') ||
          (!kind && frame.type === 'ready' && frame.turn_in_flight === true)
        )
          setPhase({ kind: 'thinking' })
        else emit()
        return
      }
      case 'token': {
        const kind = state.phase?.kind
        const stream = state.stream + (frame.text || '')
        if (kind === 'starting' || kind === 'tool' || kind === 'tool_input')
          set({ stream, phase: { kind: 'thinking' } })
        else set({ stream })
        return
      }
      case 'tool_result':
        if (state.phase?.kind === 'tool') setPhase({ kind: 'thinking' })
        return
      case 'assistant_message': {
        const raw = frame.content || state.stream || ''
        if (!opts.onAssistant) {
          set({ stream: '', msgs: [...state.msgs, { role: 'assistant', text: raw }], phase: null })
          return
        }
        const owner = epoch
        setPhase({ kind: 'processing' })
        const settle = (text: string) => {
          if (owner !== epoch) return
          set({ msgs: [...state.msgs, { role: 'assistant', text }], stream: '', phase: null })
        }
        opts.onAssistant(raw).then(
          (shown) => settle(shown ?? raw),
          () => settle(raw),
        )
        return
      }
      case 'done':
        if (state.phase && state.phase.kind !== 'processing') set({ stream: '', phase: null })
        return
      case 'activity':
        setPhase({ kind: frame.kind, tool: frame.tool ?? undefined })
        return
      case 'tool_call':
        setPhase({ kind: 'tool', tool: frame.tool })
        opts.onToolCall?.(frame)
        return
      case 'question_request': {
        const questions = questionSpecs(frame)
        if (!frame.request_id || questions.length === 0) return
        set({
          question: {
            kind: 'question',
            requestId: frame.request_id,
            questions,
            decision: null,
            answers: {},
            sending: false,
          },
        })
        return
      }
      case 'question_resolved':
        if (live.answered?.requestId === frame.request_id) live = { ...live, answered: null }
        if (state.question?.requestId === frame.request_id) set({ question: null })
        return
      case 'question_answer_refused':
        if (live.answered?.requestId === frame.request_id)
          reopenAnswered('', frame.reason)
        return
      case 'approval_request': {
        const card = approvalCard(frame)
        if (frame.request_id && card.kind === 'approval') set({ approval: card })
        return
      }
      case 'approval_resolved':
        if (state.approval?.requestId === frame.request_id) set({ approval: null })
        return
      case 'error': {
        if (live.answered && /^concurrency_cap$/i.test(frame.kind)) {
          reopenAnswered(frame.message, frame.kind)
          return
        }
        state = {
          ...state,
          err: copy(frame.message, frame.kind, extraOf(frame)),
          errKind: frame.kind,
          stream: '',
          phase: null,
        }
        const names =
          !!live.pending && !!frame.client_msg_id && frame.client_msg_id === live.pending.id
        if ((names && frame.persisted === false) || PRE_PERSIST_KINDS.test(frame.kind))
          takeBack(frame.client_msg_id)
        emit()
        return
      }
      case 'user_message_nack': {
        const reason = frame.reason
        const explained = !!reason && reason === (state.errKind ?? '')
        const keep =
          !!state.err &&
          (explained ||
            (/^sender_limit/i.test(reason) && PRE_PERSIST_KINDS.test(state.errKind ?? '')))
        if (!keep) state = { ...state, err: copy('', reason), errKind: reason }
        state = { ...state, stream: '', phase: null }
        takeBack(frame.client_msg_id)
        emit()
        return
      }
      case 'user_message_ack':
        if (live.pending && frame.client_msg_id === live.pending.id)
          live = { ...live, pending: null }
        return
      default:
        return
    }
  }

  function open(then: () => void, onFail: (error: EngineError) => void) {
    const own = epoch
    const handle: OpenHandle = {
      settled: false,
      stopped: false,
      fail: (error) => {
        if (handle.settled) return
        handle.settled = true
        onFail(error)
      },
      done: () => {
        handle.settled = true
        if (pendingOpen === handle) pendingOpen = null
      },
    }
    pendingOpen = handle
    const gone = () => own !== epoch || handle.stopped

    const attach = (session: EngineSession, fresh: boolean, key: string) => {
      if (gone()) throw cancelled()
      live = { ...live, key }
      state = { ...state, session }
      opts.onSession?.(session, { fresh })
      if (fresh) watchLeave()
      let opened = false
      let failed = false
      const failOpen = () => {
        if (opened || failed) return
        failed = true
        closeSocket(handle)
        state = { ...state, phase: null }
        const error = new EngineError(state.err || `${opts.noun} could not connect.`, 'socket')
        handle.done()
        handle.settled = false
        handle.fail(error)
      }
      const socket = deps.openSocket(session.ws_url, {
        onOpen: () => {
          if (stale()) return
          opened = true
          handle.done()
          set({ connected: true, phase: { kind: 'starting' } })
          then()
        },
        onMessage: (data) => {
          if (stale()) return
          const frame = parseServerFrame(data)
          if (frame) onFrame(frame)
        },
        onClose: () => {
          if (stale()) return
          if (!opened) {
            state = { ...state, err: `${opts.noun} lost its connection.` }
            failOpen()
            setPhase(null)
            return
          }
          live = { ...live, socket: null }
          state = { ...state, connected: false }
          if (isBusy(state)) state = { ...state, phase: null, stream: '' }
          if (state.question || state.approval)
            state = {
              ...state,
              question: null,
              approval: null,
              err: `${opts.noun} lost its connection before you could answer — send your message again.`,
            }
          emit()
        },
      })
      const stale = () => own !== epoch || live.socket !== socket
      live = { ...live, socket }
    }

    const fresh = async (slug: string, key: string) => {
      closeSocket(handle)
      state = { ...state, err: null }
      setPhase({ kind: 'opening' })
      const body: SessionBody = {
        surface: 'web',
        memory_off: false,
        ...(slug ? { agent_slug: slug } : {}),
        ...opts.sessionExtras?.(),
      }
      let session: EngineSession
      try {
        session = await deps.createSession(body)
      } catch (failure: unknown) {
        throw refusalError(failure)
      }
      if (gone()) {
        archive(session.id)
        throw cancelled()
      }
      attach(session, true, key)
    }

    Promise.resolve()
      .then(() => opts.resolveSlug())
      .then(async (slug) => {
        if (gone()) throw cancelled()
        if (slug === null) throw new EngineError('Nothing to preview yet.')
        const key = opts.sessionKey()
        if (state.session && live.socket && live.key === key) {
          handle.done()
          then()
          return
        }
        if (state.session && !live.socket && live.key === key) {
          const previous = state.session
          state = { ...state, err: null }
          setPhase({ kind: 'opening' })
          let wsUrl: string
          try {
            wsUrl = await deps.ticket(previous.id)
          } catch {
            if (gone()) throw cancelled()
            await fresh(slug, key)
            return
          }
          if (gone()) throw cancelled()
          attach({ ...previous, ws_url: wsUrl }, false, key)
          return
        }
        await fresh(slug, key)
      })
      .catch((failure: unknown) => {
        if (pendingOpen === handle) pendingOpen = null
        const error = asEngineError(failure)
        if (gone() || error.kind === 'cancelled') {
          handle.fail(error.kind === 'cancelled' ? error : cancelled())
          return
        }
        state = { ...state, err: error.message }
        handle.fail(error)
        setPhase(null)
      })
  }

  function send(text: string): Promise<boolean> {
    if (!text || isBusy(state)) return Promise.resolve(false)
    const row: EngineMessage = { role: 'user', text, pending: true }
    const owner = epoch
    state = {
      ...state,
      msgs: [...state.msgs, row],
      err: null,
      errKind: null,
      stream: '',
    }
    setPhase({ kind: 'resolving', label: opts.resolveLabel })
    return new Promise((resolve, reject) => {
      const unsent = (error: EngineError) => {
        if (owner === epoch) {
          state = { ...state, msgs: state.msgs.filter((entry) => entry !== row) }
          opts.onHandBack(text)
          emit()
        }
        reject(error)
      }
      open(() => {
        if (!live.socket?.isOpen()) {
          state = { ...state, err: `${opts.noun} is not connected.` }
          unsent(new EngineError(state.err ?? ''))
          setPhase(null)
          return
        }
        const id = deps.submitId()
        live.socket.send(JSON.stringify({ type: 'user_msg', text, client_msg_id: id }))
        const index = state.msgs.indexOf(row)
        live = { ...live, pending: { id, text, index } }
        state = {
          ...state,
          msgs: state.msgs.map((entry) => (entry === row ? { ...entry, pending: false } : entry)),
        }
        setPhase(state.phase?.kind === 'starting' ? state.phase : { kind: 'thinking' })
        resolve(true)
      }, unsent)
    })
  }

  function connect(): Promise<boolean> {
    return new Promise((resolve, reject) => {
      open(() => {
        setPhase(null)
        resolve(true)
      }, reject)
    })
  }

  function answerQuestion(requestId: string, answers: Record<string, string> | null) {
    const ok = sendFrame({
      type: 'question_answer',
      request_id: requestId,
      ...(answers ? { answers } : { dismissed: true }),
    })
    if (ok) {
      live = { ...live, answered: state.question }
      set({ question: null })
    }
    return ok
  }

  function decideApproval(requestId: string, decision: 'allow' | 'deny') {
    const ok = sendFrame({ type: 'approval_decision', request_id: requestId, decision })
    if (ok) set({ approval: null })
    return ok
  }

  function adopt(session: { id: string }) {
    if (!session.id) return
    closeSocket()
    live = { ...live, key: opts.sessionKey() }
    set({ session: { id: session.id, ws_url: '' }, err: null })
  }

  return {
    getState: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    send,
    connect,
    cancel,
    reset: () => {
      reset()
      emit()
    },
    restart,
    adopt,
    answerQuestion,
    decideApproval,
  }
}

export type BuilderEngine = ReturnType<typeof createBuilderEngine>
