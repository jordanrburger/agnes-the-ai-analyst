import type { ServerFrame, ToolCallFrame } from '../../api/chatFrames'
import type { components } from '../../api/schema'
import { encodeClientFrame, parseServerFrame } from '../chat/frames'
import type { ApprovalCard, QuestionSpec } from '../chat/model'
import { approvalCard, questionSpecs } from '../chat/transcriptReducer'
import {
  PRE_PERSIST_KINDS,
  PREVIEW_NOUN,
  errorCopy,
  sessionStartError,
  type ErrorExtra,
  type PreviewPhase,
  type RanTool,
} from './previewCopy'

export type SessionExtras = Pick<
  components['schemas']['CreateSessionBody'],
  'profile' | 'profile_context' | 'title'
>

export interface PreviewMessage {
  role: 'user' | 'assistant'
  text: string
  pending: boolean
}

export interface PreviewQuestion {
  requestId: string
  questions: QuestionSpec[]
  refusal: string | null
}

export interface PreviewState {
  sessionId: string | null
  live: boolean
  msgs: PreviewMessage[]
  phase: PreviewPhase | null
  stream: string
  error: string | null
  errorKind: string | null
  question: PreviewQuestion | null
  approval: ApprovalCard | null
  ran: RanTool[]
}

export interface OpenedSession {
  id: string
  wsUrl: string
}

export interface PreviewSocket {
  send: (data: string) => void
  close: () => void
  isOpen: () => boolean
}

export interface PreviewSocketHandlers {
  onOpen: () => void
  onMessage: (data: string) => void
  onError: () => void
  onClose: () => void
}

export type PreviewFailure = 'cancelled' | 'stopped' | 'socket' | 'open' | 'refused'

export class PreviewError extends Error {
  constructor(
    readonly kind: PreviewFailure,
    message: string,
    readonly status = 0,
    readonly detail: { kind?: string; hint?: string } & ErrorExtra = {},
  ) {
    super(message)
  }
}

export interface PreviewTransport {
  create: (slug: string, extras: SessionExtras) => Promise<OpenedSession>
  ticket: (sessionId: string) => Promise<string>
  archive: (sessionId: string) => void
  connect: (wsUrl: string, handlers: PreviewSocketHandlers) => PreviewSocket
}

export interface PreviewOptions {
  transport: PreviewTransport
  resolveSlug: () => Promise<string | null>
  resolveLabel: string
  sessionKey: () => string
  onHandBack: (text: string) => void
  onUpdate: (state: PreviewState) => void
  noun?: string
  readOnly?: () => boolean
  sessionExtras?: () => SessionExtras
  onSession?: (sessionId: string, fresh: boolean) => void
  onAssistant?: (raw: string) => Promise<string | null>
  onToolCall?: (frame: ToolCallFrame) => void
  onDailyLimit?: () => void
  newSubmitId?: () => string
}

interface Pending {
  id: string
  text: string
  index: number
}

interface Inner {
  session: OpenedSession | null
  socket: PreviewSocket | null
  key: string | null
  msgs: PreviewMessage[]
  phase: PreviewPhase | null
  stream: string
  error: string | null
  errorKind: string | null
  question: PreviewQuestion | null
  approval: ApprovalCard | null
  pending: Pending | null
  ran: RanTool[]
}

interface OpenHandle {
  settled: boolean
  stopped: boolean
  fail: (error: PreviewError) => void
  done: () => void
}

const blank = (): Inner => ({
  session: null,
  socket: null,
  key: null,
  msgs: [],
  phase: null,
  stream: '',
  error: null,
  errorKind: null,
  question: null,
  approval: null,
  pending: null,
  ran: [],
})

export const BLANK_PREVIEW: PreviewState = {
  sessionId: null,
  live: false,
  msgs: [],
  phase: null,
  stream: '',
  error: null,
  errorKind: null,
  question: null,
  approval: null,
  ran: [],
}

const field = (source: object, key: string): unknown =>
  key in source ? Reflect.get(source, key) : undefined

const extraOf = (frame: object): ErrorExtra => ({
  open: field(frame, 'open'),
  cap: field(frame, 'cap'),
  retry_after_seconds: field(frame, 'retry_after_seconds'),
})

const randomSubmitId = () =>
  `bp-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

const cancelled = () =>
  new PreviewError('cancelled', 'The conversation was closed before it connected.')

export function createPreviewSession(options: PreviewOptions) {
  const {
    transport,
    resolveSlug,
    resolveLabel,
    sessionKey,
    onHandBack,
    onUpdate,
    noun = PREVIEW_NOUN,
    readOnly = () => false,
    sessionExtras = () => ({}),
    onSession,
    onAssistant,
    onToolCall,
    onDailyLimit,
    newSubmitId = randomSubmitId,
  } = options
  let s = blank()
  let answered: PreviewQuestion | null = null
  let pendingOpen: OpenHandle | null = null

  const view = (): PreviewState => ({
    sessionId: s.session?.id ?? null,
    live: s.socket !== null,
    msgs: s.msgs,
    phase: s.phase,
    stream: s.stream,
    error: s.error,
    errorKind: s.errorKind,
    question: s.question,
    approval: s.approval,
    ran: s.ran,
  })
  const publish = () => onUpdate(view())
  const setPhase = (phase: PreviewPhase | null) => {
    s.phase = phase
    publish()
  }
  const copy = (
    message: string | null | undefined,
    kind: string | null | undefined,
    extra?: object,
  ) => errorCopy(message, kind, noun, extra ? extraOf(extra) : undefined, readOnly())

  const closeSocket = (keep?: OpenHandle) => {
    s.socket?.close()
    if (pendingOpen && pendingOpen !== keep) {
      const handle = pendingOpen
      pendingOpen = null
      handle.fail(cancelled())
    }
    s.socket = null
    s.session = null
    s.key = null
  }

  const cancel = (): boolean => {
    if (pendingOpen && !s.socket?.isOpen()) {
      const handle = pendingOpen
      pendingOpen = null
      handle.stopped = true
      if (s.socket) {
        s.socket.close()
        s.socket = null
      }
      handle.fail(new PreviewError('stopped', 'Stopped before the session opened.'))
      s.stream = ''
      setPhase(null)
      return true
    }
    return sendFrame({ type: 'cancel' })
  }

  const reset = () => {
    if (s.phase !== null) cancel()
    closeSocket()
    s = blank()
    answered = null
  }

  const release = () => {
    closeSocket()
    s = blank()
    answered = null
  }

  const restart = () => {
    const id = s.session?.id
    reset()
    publish()
    if (id) transport.archive(id)
  }

  const sendFrame = (frame: Parameters<typeof encodeClientFrame>[0]): boolean => {
    if (!s.socket?.isOpen()) return false
    s.socket.send(encodeClientFrame(frame))
    return true
  }

  const takeBack = (submitId: string | null | undefined) => {
    const pending = s.pending
    if (!pending || (submitId && submitId !== pending.id)) return
    s.pending = null
    const row = s.msgs[pending.index]
    if (row && row.role === 'user' && row.text === pending.text)
      s.msgs = s.msgs.filter((_, index) => index !== pending.index)
    onHandBack(pending.text)
  }

  const reopen = (message: string | null | undefined, kind: string, extra?: object) => {
    if (!answered) return
    s.question = { ...answered, refusal: copy(message, kind, extra) }
    answered = null
    publish()
  }

  const finishAnswer = (owner: Inner, raw: string) => {
    if (!onAssistant) {
      s.stream = ''
      s.msgs = [...s.msgs, { role: 'assistant', text: raw, pending: false }]
      setPhase(null)
      return
    }
    setPhase({ kind: 'processing' })
    const push = (text: string) => {
      if (owner !== s) return
      s.msgs = [...s.msgs, { role: 'assistant', text, pending: false }]
    }
    onAssistant(raw)
      .then(
        (shown) => push(shown ?? raw),
        () => push(raw),
      )
      .then(() => {
        if (owner !== s) return
        s.stream = ''
        setPhase(null)
      })
  }

  const onFrame = (owner: Inner, frame: ServerFrame) => {
    const kind = s.phase?.kind
    switch (frame.type) {
      case 'ready':
      case 'runner_ready':
        if (
          (kind === 'starting' && frame.type === 'runner_ready') ||
          (!kind && frame.type === 'ready' && frame.turn_in_flight === true)
        )
          setPhase({ kind: 'thinking' })
        else publish()
        return
      case 'token':
        s.stream += frame.text || ''
        if (kind === 'starting' || kind === 'tool' || kind === 'tool_input')
          setPhase({ kind: 'thinking' })
        else publish()
        return
      case 'tool_result': {
        const callId = frame.tool_use_id || frame.id || null
        if (!callId || !s.ran.some((call) => call.id === callId))
          s.ran = [...s.ran, { id: callId, tool: frame.tool ?? '' }]
        if (kind === 'tool') setPhase({ kind: 'thinking' })
        else publish()
        return
      }
      case 'assistant_message':
        finishAnswer(owner, frame.content || s.stream || '')
        return
      case 'done':
        if (s.phase && kind !== 'processing') {
          s.stream = ''
          setPhase(null)
        }
        return
      case 'activity':
        setPhase(
          frame.kind === 'tool_input'
            ? { kind: 'tool_input', tool: frame.tool }
            : { kind: frame.kind === 'reaction' ? 'thinking' : frame.kind },
        )
        return
      case 'tool_call':
        setPhase({ kind: 'tool', tool: frame.tool })
        onToolCall?.(frame)
        return
      case 'question_request': {
        const questions = questionSpecs(frame)
        if (!frame.request_id || questions.length === 0) return
        s.question = { requestId: frame.request_id, questions, refusal: null }
        publish()
        return
      }
      case 'question_resolved':
        if (answered?.requestId === frame.request_id) answered = null
        if (s.question?.requestId === frame.request_id) {
          s.question = null
          publish()
        }
        return
      case 'question_answer_refused':
        if (answered?.requestId === frame.request_id) reopen('', frame.reason, frame)
        return
      case 'approval_request':
        if (!frame.request_id) return
        s.approval = approvalCard(frame)
        publish()
        return
      case 'approval_resolved':
        if (s.approval?.requestId === frame.request_id) {
          s.approval = null
          publish()
        }
        return
      case 'error': {
        if (answered && /^concurrency_cap$/i.test(frame.kind)) {
          reopen(frame.message, frame.kind, frame)
          return
        }
        s.error = copy(frame.message, frame.kind, frame)
        s.errorKind = frame.kind
        if (/^daily_budget/i.test(frame.kind)) onDailyLimit?.()
        s.stream = ''
        s.phase = null
        const names = !!s.pending && !!frame.client_msg_id && frame.client_msg_id === s.pending.id
        if ((names && frame.persisted === false) || PRE_PERSIST_KINDS.test(frame.kind))
          takeBack(frame.client_msg_id)
        publish()
        return
      }
      case 'user_message_nack': {
        const reason = frame.reason || ''
        const message = field(frame, 'message')
        const text = typeof message === 'string' ? message : ''
        const explained = !!reason && reason === s.errorKind
        const keep =
          !text.trim() &&
          !!s.error &&
          (explained ||
            (/^sender_limit/i.test(reason) && PRE_PERSIST_KINDS.test(s.errorKind ?? '')))
        if (!keep) {
          s.error = copy(text, reason, frame)
          s.errorKind = reason
        }
        s.stream = ''
        s.phase = null
        takeBack(frame.client_msg_id)
        publish()
        return
      }
      case 'user_message_ack':
        if (s.pending && frame.client_msg_id === s.pending.id) s.pending = null
        return
      default:
        return
    }
  }

  const open = (then: () => void, onFail: (error: PreviewError) => void) => {
    const own = s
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
    const gone = () => own !== s || handle.stopped

    const attach = (session: OpenedSession, fresh: boolean, key: string) => {
      if (gone()) throw cancelled()
      s.session = session
      s.key = key
      onSession?.(session.id, fresh)
      let opened = false
      let failed = false
      let socket: PreviewSocket | null = null
      const stale = () => own !== s || socket === null || own.socket !== socket
      const failOpen = () => {
        if (opened || failed) return
        failed = true
        closeSocket(handle)
        s.phase = null
        const error = new PreviewError('socket', s.error || `${noun} could not connect.`)
        handle.done()
        handle.settled = false
        handle.fail(error)
      }
      socket = transport.connect(session.wsUrl, {
        onOpen: () => {
          if (stale()) return
          opened = true
          handle.done()
          setPhase({ kind: 'starting' })
          then()
        },
        onMessage: (raw) => {
          if (stale()) return
          const frame = parseServerFrame(raw)
          if (frame) onFrame(own, frame)
        },
        onError: () => {
          if (stale()) return
          s.error = `${noun} lost its connection.`
          failOpen()
          setPhase(null)
        },
        onClose: () => {
          if (stale()) return
          if (opened) {
            s.socket = null
            if (s.phase !== null) {
              s.phase = null
              s.stream = ''
            }
            if (s.question || s.approval) {
              s.question = null
              s.approval = null
              s.error = `${noun} lost its connection before you could answer — send your message again.`
            }
          }
          failOpen()
          publish()
        },
      })
      s.socket = socket
    }

    const fresh = async (slug: string, key: string) => {
      closeSocket(handle)
      s.error = null
      setPhase({ kind: 'opening' })
      let session: OpenedSession
      try {
        session = await transport.create(slug, sessionExtras())
      } catch (failure) {
        if (failure instanceof PreviewError && failure.kind === 'refused')
          throw new PreviewError(
            'open',
            sessionStartError(failure.status, failure.detail, noun, readOnly()),
          )
        throw failure
      }
      if (gone()) {
        transport.archive(session.id)
        throw cancelled()
      }
      attach(session, true, key)
    }

    const run = async () => {
      const slug = await resolveSlug()
      if (gone()) throw cancelled()
      if (slug === null) throw new PreviewError('open', 'Nothing to preview yet.')
      const key = sessionKey()
      if (s.session && s.socket && s.key === key) {
        handle.done()
        then()
        return
      }
      if (s.session && !s.socket && s.key === key) {
        const previous = s.session
        s.error = null
        setPhase({ kind: 'opening' })
        let wsUrl: string
        try {
          wsUrl = await transport.ticket(previous.id)
        } catch {
          if (gone()) throw cancelled()
          await fresh(slug, key)
          return
        }
        if (gone()) throw cancelled()
        attach({ ...previous, wsUrl }, false, key)
        return
      }
      await fresh(slug, key)
    }

    run().catch((failure: unknown) => {
      if (pendingOpen === handle) pendingOpen = null
      const error =
        failure instanceof PreviewError
          ? failure
          : new PreviewError('open', failure instanceof Error ? failure.message : String(failure))
      if (gone() || error.kind === 'cancelled') {
        handle.fail(error.kind === 'cancelled' ? error : cancelled())
        return
      }
      s.error = error.message
      handle.fail(error)
      setPhase(null)
    })
  }

  const send = (text: string): Promise<boolean> => {
    if (!text || s.phase !== null) return Promise.resolve(false)
    const own = s
    const index = s.msgs.length
    s.msgs = [...s.msgs, { role: 'user', text, pending: true }]
    s.error = null
    s.errorKind = null
    s.stream = ''
    s.ran = []
    setPhase({ kind: 'resolving', label: resolveLabel })
    return new Promise((resolve, reject) => {
      const unsent = (error: PreviewError) => {
        if (own === s) {
          s.msgs = s.msgs.filter((_, at) => at !== index)
          onHandBack(text)
        }
        reject(error)
      }
      open(() => {
        const socket = s.socket
        if (!socket?.isOpen()) {
          s.error = `${noun} is not connected.`
          unsent(new PreviewError('socket', s.error))
          setPhase(null)
          return
        }
        const id = newSubmitId()
        socket.send(encodeClientFrame({ type: 'user_msg', text, client_msg_id: id }))
        s.pending = { id, text, index }
        s.msgs = s.msgs.map((row, at) => (at === index ? { ...row, pending: false } : row))
        setPhase(s.phase?.kind === 'starting' ? s.phase : { kind: 'thinking' })
        resolve(true)
      }, unsent)
    })
  }

  const answerQuestion = (answers: Record<string, string> | null): boolean => {
    const question = s.question
    if (!question) return false
    const ok = sendFrame(
      answers
        ? { type: 'question_answer', request_id: question.requestId, answers }
        : { type: 'question_answer', request_id: question.requestId, dismissed: true },
    )
    if (ok) {
      answered = question
      s.question = null
      publish()
    }
    return ok
  }

  const decideApproval = (decision: 'allow' | 'deny'): boolean => {
    const approval = s.approval
    if (!approval) return false
    const ok = sendFrame({ type: 'approval_decision', request_id: approval.requestId, decision })
    if (ok) {
      s.approval = null
      publish()
    }
    return ok
  }

  return {
    state: view,
    send,
    cancel,
    reset,
    release,
    restart,
    answerQuestion,
    decideApproval,
  }
}

export type PreviewSession = ReturnType<typeof createPreviewSession>
