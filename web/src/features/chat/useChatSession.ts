import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react'
import type { ClientFrame, ServerFrame } from '../../api/chatFrames'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { isSelectionRefusal, selectionRefusalCopy } from './artifactTarget'
import { artifactLabel } from './artifactPick'
import {
  composeText,
  EMPTY_TAKEN,
  needsCarry,
  matchUpload,
  settleUploads,
  stripLines,
  toStash,
  type TakenAttachments,
} from './attachments'
import { browserSocket, chatApi, errorCode, errorStatus, type HistoryPage } from './api'
import { openMainConversation } from './useAgentLink'
import {
  chatErrorCopy,
  forbiddenCopy,
  HISTORY_COPY,
  isReadOnlyKind,
  OFFLINE_ANSWER_COPY,
  OFFLINE_APPROVAL_COPY,
  HISTORY_RETRY_WAIT,
  refusalCopy,
  RESTORE_COPY,
  SESSION_EXPIRED_COPY,
  undeliveredCopy,
  withDetail,
} from './errorCopy'
import { EMPTY_CONTEXT, isEmptyContext, type ComposerContext } from './composerContext'
import { quoteOf } from './contextSelection'
import { historyFingerprint } from './fingerprint'
import type { Journeys } from './journeys'
import {
  emptyTranscript,
  type ChatNotice,
  type CreatedSession,
  type NoticeTone,
  type TranscriptState,
} from './model'
import { readPending, settleAgainstRows, updatePending, writePending } from './pendingSubmits'
import { NO_EXTRAS, redirectToSignIn, stashDraftForSignIn, type SignInExtras } from './signIn'
import {
  createChatStream,
  type ChatStream,
  type OpenSocket,
  type StreamPhase,
  type StreamStatus,
} from './stream'
import { transcriptReducer } from './transcriptReducer'
import { uploadsApi, type UploadsApi } from './uploadsApi'
import {
  stopEntries,
  TURN_COPY,
  TURN_OUTCOME_COPY,
  turnStateReconcileAction,
  type StopEntry,
  frameLine,
} from './turnStatus'
import { createTurnWatcher, type TurnWatcher } from './turnWatcher'

export interface StatusLine {
  text: string
  tone: NoticeTone
}

export type ToolsSnapshot = Pick<
  CreatedSession,
  | 'agent_id'
  | 'tools_check'
  | 'tools_hidden_unavailable'
  | 'tools_label'
  | 'tools_limited'
  | 'tools_unavailable'
>

export interface ChatSessionOptions {
  api: ApiClient
  chatId: string | null
  brand: string
  viewerEmail: string | undefined
  newestFirst: boolean | null
  embeddedAgent: string | null
  agentConversations?: boolean
  journeys: Journeys
  onCreated: (chatId: string) => void
  onLeave: () => void
  onRestoreDraft: (text: string) => void
  onResubmitted: (text: string, taken: TakenAttachments, context: ComposerContext) => void
  draftText: () => string
  composerAttachments: () => TakenAttachments
  onRestoreAttachments: (taken: TakenAttachments) => void
  memoryOff: () => boolean
  pickedAgent: () => string | null
  onAgentRefused: () => void
  onRestoreContext: (taken: ComposerContext) => void
  onFrame?: (frame: ServerFrame) => void
  openSocket?: OpenSocket
}

export interface ChatSession {
  state: TranscriptState
  phase: StreamPhase
  line: StatusLine | null
  loading: boolean
  revalidating: boolean
  topNotice: ChatNotice | null
  hasOlder: boolean
  toolsNote: ToolsSnapshot | null
  loadOlder: () => void
  send: (text: string, taken?: TakenAttachments, context?: ComposerContext, reuse?: string) => void
  localExchange: (text: string, reply: string) => string
  localReply: (text: string) => void
  ensureChat: () => Promise<string>
  reconcile: (chatId: string) => Promise<boolean>
  currentChatId: () => string | null
  resend: (clientMsgId: string) => string
  discard: (clientMsgId: string) => void
  stop: () => void
  prewarm: () => void
  decide: (requestId: string, decision: 'allow' | 'deny') => void
  answer: (requestId: string, answers: Record<string, string>) => void
  dismissQuestion: (requestId: string) => void
}

const HISTORY_RETRY_MS = 3000
const BUSY_RETRY_MS = 2000
const PREWARM_GAP_MS = 20_000
const TURN_STATE_DEFER_MS = 2000

const historyKey = (chatId: string) => ['chat', 'history', chatId] as const

const isTransient = (error: unknown) => {
  const status = errorStatus(error)
  return status === 0 || status >= 500
}

const errorMessage = (error: unknown) => (error instanceof Error ? error.message : String(error))

const newClientMsgId = () => crypto.randomUUID()

const messageText = (state: TranscriptState, clientMsgId: string) => {
  for (const item of state.items) {
    if (item.kind === 'message' && item.message.clientMsgId === clientMsgId) {
      return item.message.parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('')
    }
  }
  return ''
}

const lastPersistedId = (state: TranscriptState): string | null => {
  for (let i = state.items.length - 1; i >= 0; i -= 1) {
    const item = state.items[i]
    if (item?.kind === 'message' && item.message.persistedId) return item.message.persistedId
  }
  return null
}

const lastAnswerId = (state: TranscriptState): string | null => {
  for (let i = state.items.length - 1; i >= 0; i -= 1) {
    const item = state.items[i]
    if (item?.kind === 'message' && item.message.role === 'assistant') {
      return item.message.persistedId ?? null
    }
  }
  return null
}

const hasSending = (state: TranscriptState) =>
  state.items.some((i) => i.kind === 'message' && i.message.status === 'sending')

const lineFor = (status: StreamStatus): StatusLine | null | undefined => {
  if (status.phase === 'readOnly') return undefined
  if (status.message)
    return { text: status.message, tone: status.phase === 'failed' ? 'error' : 'info' }
  return status.phase === 'open' ? null : undefined
}

const carryUploads = async (api: UploadsApi, extras: TakenAttachments, chatId: string) => {
  const wanted = extras.uploads.filter((item) => needsCarry(item, chatId))
  if (wanted.length === 0) return
  const rows = await api.list()
  const matched = wanted.map((item) => {
    const row = matchUpload(rows, item)
    if (!row) throw new Error(`upload ${item.uploadName} not found`)
    return row
  })
  await Promise.all(matched.map((row) => api.attach(row.id, chatId)))
}

export const useChatSession = ({
  api,
  chatId,
  brand,
  viewerEmail,
  newestFirst,
  embeddedAgent,
  agentConversations = false,
  journeys,
  onCreated,
  onLeave,
  onRestoreDraft,
  onResubmitted,
  draftText,
  composerAttachments,
  onRestoreAttachments,
  memoryOff,
  pickedAgent,
  onAgentRefused,
  onRestoreContext,
  onFrame: onFrameOption,
  openSocket = browserSocket,
}: ChatSessionOptions): ChatSession => {
  const client = useMemo(() => chatApi(api), [api])
  const uploads = useMemo(() => uploadsApi(api), [api])
  const submitExtras = useRef(new Map<string, TakenAttachments>())
  const submitContext = useRef(new Map<string, ComposerContext>())
  const creating = useRef<Promise<string> | null>(null)
  const queryClient = useQueryClient()
  const [state, dispatch] = useReducer(transcriptReducer, emptyTranscript)
  const [phase, setPhase] = useState<StreamPhase>('idle')
  const [line, setLine] = useState<StatusLine | null>(null)
  const [loading, setLoading] = useState(chatId !== null)
  const [revalidating, setRevalidating] = useState(false)
  const [topNotice, setTopNotice] = useState<ChatNotice | null>(null)
  const [cursor, setCursor] = useState<string | null>(null)
  const [toolsNotes, setToolsNotes] = useState<Readonly<Record<string, ToolsSnapshot>>>({})
  const live = useRef({
    state,
    brand,
    chatId,
    client,
    viewerEmail,
    newestFirst,
    embeddedAgent,
    agentConversations,
    journeys,
    onCreated,
    onLeave,
    onRestoreDraft,
    onResubmitted,
    draftText,
    composerAttachments,
    onRestoreAttachments,
    memoryOff,
    pickedAgent,
    onAgentRefused,
    onRestoreContext,
    onFrame: onFrameOption,
  })
  const created = useRef<string | null>(null)
  const carried = useRef<ChatNotice | null>(null)
  const fallbackAgent = useRef<string | null>(null)
  const fingerprint = useRef('')
  const recheck = useRef(false)
  const historyFailed = useRef<string | null>(null)
  const olderBusy = useRef(false)
  const olderFailed = useRef(false)
  const olderLoaded = useRef(false)
  const prewarmed = useRef(new Map<string, number>())
  const ownLine = useRef<string | null>(null)

  useEffect(() => {
    live.current = {
      ...live.current,
      state,
      brand,
      client,
      viewerEmail,
      newestFirst,
      embeddedAgent,
      agentConversations,
      journeys,
      onCreated,
      onLeave,
      onRestoreDraft,
      onResubmitted,
      draftText,
      composerAttachments,
      onRestoreAttachments,
      memoryOff,
      pickedAgent,
      onAgentRefused,
      onRestoreContext,
      onFrame: onFrameOption,
    }
  })

  const notice = useCallback(
    (value: Omit<ChatNotice, 'id'> & { id?: string }) =>
      dispatch({
        type: 'notice',
        notice: { id: value.id ?? `note-${crypto.randomUUID()}`, ...value },
      }),
    [],
  )

  const expire = useCallback(
    (lost: readonly string[] = [], extras: SignInExtras = NO_EXTRAS) => {
      queryClient.removeQueries({ queryKey: ['chat', 'history'] })
      const composer = live.current.composerAttachments()
      stashDraftForSignIn(live.current.chatId, [...lost, live.current.draftText()], {
        attachments: [...toStash(composer.uploads), ...extras.attachments],
        artifacts: [...composer.artifacts, ...extras.artifacts],
      })
      setLine({ text: SESSION_EXPIRED_COPY, tone: 'error' })
      redirectToSignIn()
    },
    [queryClient],
  )

  const handleAccess = useCallback(
    (error: unknown, lost: readonly string[] = [], extras: SignInExtras = NO_EXTRAS) => {
      const status = errorStatus(error)
      if (status === 401) {
        expire(lost, extras)
        return true
      }
      if (status === 403) {
        setLine({ text: forbiddenCopy(live.current.brand, errorCode(error)), tone: 'error' })
        return true
      }
      return false
    },
    [expire],
  )

  const leaveWith = useCallback(
    (note: ChatNotice, status: StatusLine | null, toastText: string) => {
      carried.current = note
      toast.error(toastText, { timeout: 6000 })
      live.current.onLeave()
      if (status) setLine(status)
    },
    [],
  )

  const applyHistory = useCallback(
    (id: string, page: HistoryPage) => {
      if (live.current.chatId !== id) return
      const print = historyFingerprint(page.messages)
      queryClient.setQueryData(historyKey(id), page)
      if (print !== fingerprint.current) {
        fingerprint.current = print
        dispatch({ type: 'history', messages: page.messages, brand: live.current.brand })
      }
      if (!olderLoaded.current) setCursor(page.nextCursor)
    },
    [queryClient],
  )

  const reconcile = useCallback(
    async (id: string): Promise<boolean> => {
      try {
        const page = await live.current.client.messages(id, live.current.newestFirst === true)
        if (live.current.chatId !== id) return true
        if (historyFingerprint(page.messages) === fingerprint.current) return true
        if (live.current.state.turnInFlight || hasSending(live.current.state)) return false
        applyHistory(id, page)
        return true
      } catch (error: unknown) {
        handleAccess(error)
        return false
      }
    },
    [applyHistory, handleAccess],
  )

  const restorePending = useCallback(
    async (id: string) => {
      const stored = readPending(id)
      const first = stored[0]
      if (!first) return
      try {
        const rows = await live.current.client.after(id, first.afterMessageId)
        if (live.current.chatId !== id) return
        const rest = settleAgainstRows(stored, rows, live.current.viewerEmail)
        writePending(
          id,
          rest.map((s) => ({ ...s, unsent: true })),
        )
        if (rest.length === 0) return
        dispatch({
          type: 'restoreUnsent',
          submits: rest.map((s) => ({ clientMsgId: s.id, text: s.text })),
        })
        if (rest.some((s) => !s.unsent)) {
          notice({ tone: 'warn', text: undeliveredCopy(live.current.brand) })
        }
      } catch (error: unknown) {
        if (errorStatus(error) === 401) expire(stored.map((s) => s.text))
      }
    },
    [expire, notice],
  )

  const retryHistory = useCallback(
    (id: string, quiet: boolean) => {
      if (live.current.chatId !== id || historyFailed.current !== id) return
      const current = live.current.state
      if (current.turnInFlight || hasSending(current)) {
        if (!quiet) {
          ownLine.current = HISTORY_RETRY_WAIT
          setLine({ text: HISTORY_RETRY_WAIT, tone: 'info' })
        }
        setTimeout(() => retryHistory(id, quiet), BUSY_RETRY_MS)
        return
      }
      const clearWait = () => setLine((prev) => (prev?.text === HISTORY_RETRY_WAIT ? null : prev))
      live.current.client.messages(id, live.current.newestFirst === true).then(
        (page) => {
          if (live.current.chatId !== id) return
          historyFailed.current = null
          clearWait()
          setTopNotice(null)
          applyHistory(id, page)
        },
        (error: unknown) => {
          if (live.current.chatId !== id || handleAccess(error)) return
          clearWait()
          setTopNotice({
            id: 'history-failed',
            tone: 'warn',
            text: HISTORY_COPY.failedAgain,
            action: { label: 'Retry', run: () => retryHistory(id, false) },
          })
          if (!quiet) toast.warning(HISTORY_COPY.retryToast)
        },
      )
    },
    [applyHistory, handleAccess],
  )

  const loadOlder = useCallback(() => {
    const id = live.current.chatId
    if (!id || !cursor || olderBusy.current || olderFailed.current) return
    olderBusy.current = true
    live.current.client.older(id, cursor).then(
      (page) => {
        olderBusy.current = false
        if (live.current.chatId !== id) return
        setTopNotice(null)
        olderLoaded.current = true
        setCursor(page.nextCursor)
        dispatch({ type: 'prepend', messages: page.messages, brand: live.current.brand })
      },
      (error: unknown) => {
        olderBusy.current = false
        if (live.current.chatId !== id || handleAccess(error)) return
        olderFailed.current = true
        setTopNotice({
          id: 'older-failed',
          tone: 'warn',
          text: HISTORY_COPY.older,
          action: {
            label: 'Retry',
            run: () => {
              olderFailed.current = false
              setTopNotice(null)
            },
          },
        })
      },
    )
  }, [cursor, handleAccess])

  const handlers = useRef({
    reconcile,
    handleAccess,
    applyHistory,
    notice,
    onFrame: (_frame: ServerFrame) => {},
  })

  const giveBack = (clientMsgId: string) => {
    const extras = submitExtras.current.get(clientMsgId)
    if (extras) live.current.onRestoreAttachments(extras)
    const context = submitContext.current.get(clientMsgId)
    if (context) live.current.onRestoreContext(context)
  }

  const giveBackRefused = (clientMsgId: string) => {
    const typed = stripLines(
      messageText(live.current.state, clientMsgId),
      submitExtras.current.get(clientMsgId)?.uploads ?? [],
    )
    if (typed) live.current.onRestoreDraft(typed)
    giveBack(clientMsgId)
  }

  const [{ stream, watcher }] = useState(() => {
    const holder: { stream: ChatStream | null } = { stream: null }
    const noteStops = (entries: StopEntry[]) => holder.stream?.noteStops(entries)
    const watcher: TurnWatcher = createTurnWatcher({
      fetchStatus: (id, ids) => live.current.client.status(id, ids),
      isHidden: () => document.hidden,
      socketLive: () => holder.stream?.isLive() ?? false,
      currentChatId: () => live.current.chatId,
      submitPending: () => (holder.stream?.pendingCount() ?? 0) > 0,
      renderedAssistantId: () => lastAnswerId(live.current.state),
      reconcile: (id) => handlers.current.reconcile(id),
      onState: (turnState) => {
        if (turnState === 'running') {
          ownLine.current = null
          if (!live.current.state.turnInFlight) dispatch({ type: 'turn', inFlight: true })
          return
        }
        const copy = TURN_COPY[turnState]
        if (copy) {
          ownLine.current = copy
          setLine({ text: copy, tone: 'info' })
        } else {
          const own = ownLine.current
          ownLine.current = null
          setLine((prev) => (prev && prev.text === own ? null : prev))
        }
      },
      onRefused: (error) => handlers.current.handleAccess(error),
      onTurnOutcome: (turn) => {
        const copy = turn.stop ? null : TURN_OUTCOME_COPY[turn.state]
        if (copy) setLine({ text: copy, tone: 'info' })
      },
      onStopTurns: (turns) => noteStops(stopEntries(turns)),
    })

    const stream: ChatStream = createChatStream({
      openSocket,
      mintTicket: (id) => live.current.client.ticket(id, watcher.trackedIds(id)),
      cancelTurns: (id, turnIds) => live.current.client.cancel(id, turnIds),
      turnStatus: (id, turnIds) => live.current.client.status(id, turnIds),
      trackedTurnIds: (id) => watcher.trackedIds(id),
      isTurnInFlight: () => live.current.state.turnInFlight,
      onFrame: (frame) => handlers.current.onFrame(frame),
      onFullRefresh: () => {
        const id = live.current.chatId
        if (!id) return
        live.current.client.messages(id, live.current.newestFirst === true).then(
          (page) => handlers.current.applyHistory(id, page),
          (error: unknown) => {
            if (!handlers.current.handleAccess(error)) {
              setLine({ text: `Could not load history: ${errorMessage(error)}`, tone: 'warn' })
            }
          },
        )
      },
      onStatus: (status) => {
        setPhase(status.phase)
        const next = lineFor(status)
        if (next !== undefined) setLine(next)
      },
      onUndelivered: (submits, note) => {
        const id = live.current.chatId
        dispatch({ type: 'undelivered', clientMsgIds: submits.map((s) => s.clientMsgId) })
        if (id) {
          const ids = new Set(submits.map((s) => s.clientMsgId))
          updatePending(id, (list) => list.map((s) => (ids.has(s.id) ? { ...s, unsent: true } : s)))
        }
        if (note)
          handlers.current.notice({ tone: 'warn', text: undeliveredCopy(live.current.brand) })
        const last = submits[submits.length - 1]
        if (last) {
          const extras = submitExtras.current.get(last.clientMsgId) ?? EMPTY_TAKEN
          live.current.onRestoreDraft(stripLines(last.text, extras.uploads))
        }
        for (const submit of submits) giveBack(submit.clientMsgId)
        live.current.journeys.cancel('chat_first_token')
      },
      onSendFailure: (copy) => setLine({ text: copy, tone: 'error' }),
      onStopCopy: (copy, tone) => setLine({ text: copy, tone }),
      onTicket: (id, ticket) => {
        if (ticket.turnStatus) watcher.observe(id, ticket.turnStatus)
      },
      onOpenFailure: (error) => {
        if (handlers.current.handleAccess(error)) return
        const detail = errorMessage(error)
        handlers.current.notice({
          tone: 'warn',
          text: withDetail(RESTORE_COPY.resumeNote, detail),
        })
        setLine({ text: `Could not resume chat: ${detail}`, tone: 'error' })
      },
      onRefused: (error) => handlers.current.handleAccess(error),
      onTurn: (inFlight) => dispatch({ type: 'turn', inFlight }),
      onConnected: (inFlight) => dispatch({ type: 'connected', inFlight }),
      onReadOnly: (text) => dispatch({ type: 'readOnly', text }),
    })
    holder.stream = stream
    return { stream, watcher }
  })

  const onFrame = (frame: ServerFrame) => {
    const id = live.current.chatId
    switch (frame.type) {
      case 'ready':
      case 'runner_ready':
        watcher.stop()
        if (
          recheck.current &&
          id &&
          frame.type === 'ready' &&
          frame.turn_in_flight === false &&
          !live.current.state.turnInFlight &&
          stream.pendingCount() === 0
        ) {
          recheck.current = false
          void reconcile(id)
        }
        break
      case 'token':
        if (frame.text.trim()) live.current.journeys.mark('chat_first_token')
        break
      case 'user_message_ack':
      case 'user_message_nack':
        if (id && frame.client_msg_id) {
          const done = frame.client_msg_id
          updatePending(id, (list) => list.filter((s) => s.id !== done))
          if (frame.type === 'user_message_ack') {
            submitExtras.current.delete(done)
            submitContext.current.delete(done)
          } else {
            const context = submitContext.current.get(done)
            giveBackRefused(done)
            if (context?.selection && isSelectionRefusal(frame.reason)) {
              handlers.current.notice({ tone: 'warn', text: selectionRefusalCopy(frame.reason) })
            }
          }
        }
        break
      case 'error':
        if (id && frame.client_msg_id) {
          const done = frame.client_msg_id
          updatePending(id, (list) => list.filter((s) => s.id !== done))
          if (/^artifact/i.test(frame.kind)) giveBackRefused(done)
          else if (frame.persisted !== false) {
            submitExtras.current.delete(done)
            submitContext.current.delete(done)
          }
        }
        live.current.journeys.cancel('chat_first_token')
        break
      case 'done':
        live.current.journeys.end('chat_first_token')
        void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
        document.dispatchEvent(new CustomEvent('agnes:turn-end'))
        if (id && historyFailed.current === id) setTimeout(() => retryHistory(id, true), 1000)
        break
      case 'turn_state':
        handleTurnState(frame)
        break
    }
    const status = frameLine(frame)
    if (status) setLine(status)
    live.current.onFrame?.(frame)
    dispatch({ type: 'frame', frame, now: Date.now(), brand: live.current.brand })
  }

  const handleTurnState = (frame: Extract<ServerFrame, { type: 'turn_state' }>) => {
    const id = live.current.chatId
    if (!id) return
    if (frame.stop) {
      stream.noteStops([
        { turn_id: frame.turn_id, stop: frame.stop, state: frame.outcome ?? undefined },
      ])
      if (frame.stop === 'confirmed') watcher.untrack(id, frame.turn_id)
    } else {
      const copy = frame.outcome ? TURN_OUTCOME_COPY[frame.outcome] : undefined
      if (copy) setLine({ text: copy, tone: 'info' })
    }
    const attempt = () => {
      if (live.current.chatId !== id) return
      const action = turnStateReconcileAction({
        outcome: frame.outcome,
        late: frame.late,
        busy: live.current.state.turnInFlight || stream.pendingCount() > 0,
      })
      if (action === 'now') void reconcile(id)
      if (action === 'defer') setTimeout(attempt, TURN_STATE_DEFER_MS)
    }
    attempt()
  }

  useEffect(() => {
    handlers.current = { reconcile, handleAccess, applyHistory, notice, onFrame }
  })

  useEffect(() => () => stream.close(), [stream])

  useEffect(() => {
    const onVisibility = () => watcher.visibilityChanged()
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      watcher.stop()
    }
  }, [watcher])

  const historyFailure = useCallback(
    (id: string, error: unknown) => {
      setLoading(false)
      setRevalidating(false)
      live.current.journeys.cancel('chat_open')
      if (errorStatus(error) === 401) {
        expire()
        return
      }
      if (errorStatus(error) === 403) {
        leaveWith(
          { id: 'restore-denied', tone: 'error', text: RESTORE_COPY.deniedNote },
          { text: forbiddenCopy(live.current.brand, ''), tone: 'error' },
          RESTORE_COPY.deniedToast,
        )
        return
      }
      if (isTransient(error)) {
        historyFailed.current = id
        setTopNotice({
          id: 'history-failed',
          tone: 'warn',
          text: HISTORY_COPY.failed,
          action: { label: 'Retry', run: () => retryHistory(id, false) },
        })
        setTimeout(() => retryHistory(id, true), HISTORY_RETRY_MS)
        recheck.current = true
        void stream.open(id)
        return
      }
      const agent = live.current.embeddedAgent
      if (agent) {
        fallbackAgent.current = agent
        carried.current = null
        toast.error(RESTORE_COPY.embeddedToast, { timeout: 6000 })
        live.current.onLeave()
        return
      }
      leaveWith(
        {
          id: 'restore-failed',
          tone: 'error',
          text: withDetail(RESTORE_COPY.failedNote, errorMessage(error)),
        },
        { text: RESTORE_COPY.failedStatus, tone: 'error' },
        RESTORE_COPY.failedToast,
      )
    },
    [expire, leaveWith, retryHistory, stream],
  )

  const modeKnown = newestFirst !== null

  useEffect(() => {
    live.current.chatId = chatId
    if (created.current === chatId && chatId !== null) return
    dispatch({ type: 'reset' })
    stream.close()
    watcher.stop()
    fingerprint.current = ''
    recheck.current = false
    historyFailed.current = null
    olderFailed.current = false
    olderLoaded.current = false
    setTopNotice(null)
    setCursor(null)
    setRevalidating(false)
    const note = carried.current
    carried.current = null
    if (note) dispatch({ type: 'notice', notice: note })
    else setLine(null)
    if (!chatId) {
      created.current = null
      setLoading(false)
      live.current.journeys.end('chat_new')
      return
    }
    if (!modeKnown) {
      setLoading(true)
      return
    }
    let cancelled = false
    const cached = queryClient.getQueryData<HistoryPage>(historyKey(chatId))
    if (cached) {
      fingerprint.current = historyFingerprint(cached.messages)
      dispatch({ type: 'history', messages: cached.messages, brand: live.current.brand })
      setCursor(cached.nextCursor)
      setLoading(false)
      setRevalidating(true)
    } else setLoading(true)
    live.current.client.messages(chatId, live.current.newestFirst === true).then(
      (page) => {
        if (cancelled) return
        applyHistory(chatId, page)
        setLoading(false)
        setRevalidating(false)
        live.current.journeys.end('chat_open')
        recheck.current = true
        void restorePending(chatId)
        void stream.open(chatId)
      },
      (error: unknown) => {
        if (!cancelled) historyFailure(chatId, error)
      },
    )
    return () => {
      cancelled = true
    }
  }, [
    chatId,
    modeKnown,
    stream,
    watcher,
    queryClient,
    applyHistory,
    restorePending,
    historyFailure,
  ])

  const sendRef = useRef<
    (text: string, taken?: TakenAttachments, context?: ComposerContext) => void
  >(() => {})

  const createChat = useCallback(async (): Promise<string> => {
    const agent = fallbackAgent.current ?? live.current.pickedAgent() ?? undefined
    if (agent && agent === live.current.embeddedAgent && live.current.agentConversations) {
      const mainId = await openMainConversation(live.current.client, agent)
      if (mainId) {
        created.current = mainId
        live.current.chatId = mainId
        live.current.journeys.end('chat_new')
        live.current.onCreated(mainId)
        await stream.open(mainId)
        return mainId
      }
    }
    const session = await live.current.client.create(agent, !agent && live.current.memoryOff())
    fallbackAgent.current = null
    const id = session.id
    created.current = id
    live.current.chatId = id
    setToolsNotes((prev) => ({ ...prev, [session.id]: session }))
    live.current.journeys.end('chat_new')
    live.current.onCreated(id)
    await stream.open(id, session.ws_url)
    return id
  }, [stream])

  const ensureChat = useCallback((): Promise<string> => {
    const known = live.current.chatId
    if (known) return Promise.resolve(known)
    creating.current ??= createChat().finally(() => {
      creating.current = null
    })
    return creating.current
  }, [createChat])

  const currentChatId = useCallback(() => live.current.chatId, [])

  const deliver = useCallback(
    async (
      clientMsgId: string,
      text: string,
      extras: TakenAttachments,
      context: ComposerContext = EMPTY_CONTEXT,
    ) => {
      let id: string
      try {
        id = await ensureChat()
        await carryUploads(uploads, extras, id)
      } catch (error: unknown) {
        const typed = stripLines(text, extras.uploads)
        dispatch({ type: 'discard', clientMsgId })
        dispatch({ type: 'undelivered', clientMsgIds: [clientMsgId] })
        dispatch({ type: 'discard', clientMsgId })
        live.current.journeys.cancel('chat_first_token')
        submitExtras.current.delete(clientMsgId)
        const stash = {
          attachments: toStash(extras.uploads),
          artifacts: extras.artifacts,
        }
        if (handleAccess(error, [typed], stash)) return
        live.current.onRestoreAttachments(extras)
        live.current.onRestoreContext(context)
        if (errorStatus(error) === 404 && errorCode(error) === 'agent_not_found') {
          live.current.onRestoreDraft(typed)
          live.current.onAgentRefused()
          return
        }
        const b = live.current.brand
        const message = errorMessage(error)
        const code = errorCode(error)
        const refusal = refusalCopy(b, errorStatus(error), code, message)
        setLine({
          text: chatErrorCopy(b, message, code || 'session_create_failed'),
          tone: 'error',
        })
        live.current.onRestoreDraft(typed)
        const noteId = `create-${clientMsgId}`
        notice({
          id: noteId,
          tone: refusal.tone,
          text: refusal.text,
          action: {
            label: 'Try again',
            run: () => {
              dispatch({ type: 'dropNotice', id: noteId })
              live.current.onResubmitted(typed, extras, context)
              sendRef.current(typed, extras, context)
            },
          },
        })
        return
      }
      updatePending(id, (list) => [
        ...list.filter((s) => s.id !== clientMsgId),
        {
          id: clientMsgId,
          text,
          afterMessageId: lastPersistedId(live.current.state),
          unsent: false,
        },
      ])
      await stream.send(clientMsgId, text, extras.artifacts, {
        ...(context.selection ? { selection: context.selection } : {}),
        ...(context.run ? { runId: context.run.runId } : {}),
        ...(context.about ? { about: context.about.about } : {}),
      })
    },
    [stream, handleAccess, notice, ensureChat, uploads],
  )

  const send = useCallback(
    (
      text: string,
      taken: TakenAttachments = EMPTY_TAKEN,
      context: ComposerContext = EMPTY_CONTEXT,
      reuse?: string,
    ) => {
      const clientMsgId = reuse ?? newClientMsgId()
      live.current.journeys.start('chat_first_token')
      const begin = (body: string, extras: TakenAttachments) => {
        if (extras.uploads.length > 0 || extras.artifacts.length > 0)
          submitExtras.current.set(clientMsgId, extras)
        if (!isEmptyContext(context)) submitContext.current.set(clientMsgId, context)
        dispatch({
          type: 'send',
          clientMsgId,
          ...(reuse ? { reuse: true } : {}),
          text: body,
          at: new Date().toISOString(),
          artifacts: extras.artifacts.map(artifactLabel),
          ...(context.selection ? { quote: quoteOf(context.selection) } : {}),
          ...(context.about ? { about: context.about.about } : {}),
        })
        deliver(clientMsgId, body, extras, context).catch(() => {})
      }
      if (taken.uploads.length === 0) {
        begin(text, taken)
        return
      }
      settleUploads(taken.uploads).then(
        ({ ready, failed }) => {
          for (const item of taken.uploads) {
            if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
          }
          const body = composeText(text, ready)
          const nothingToSend = !body && taken.artifacts.length === 0
          if (failed.length > 0) {
            const subject =
              failed.length === 1
                ? `${failed[0]?.uploadName ?? 'The file'} didn't`
                : `${failed.length} attachments didn't`
            toast.error(
              `${subject} upload — ${nothingToSend ? 'nothing was sent.' : 'sending without it.'}`,
              { timeout: 6000 },
            )
          }
          if (nothingToSend) {
            live.current.journeys.cancel('chat_first_token')
            live.current.onRestoreAttachments({ uploads: failed, artifacts: [] })
            live.current.onRestoreContext(context)
            if (text) live.current.onRestoreDraft(text)
            return
          }
          begin(body, { uploads: ready, artifacts: taken.artifacts })
        },
        () => live.current.journeys.cancel('chat_first_token'),
      )
    },
    [deliver],
  )

  useEffect(() => {
    sendRef.current = send
  })

  const resend = useCallback(
    (clientMsgId: string) => {
      const text = messageText(live.current.state, clientMsgId)
      if (!text) return ''
      const extras = submitExtras.current.get(clientMsgId) ?? EMPTY_TAKEN
      const context = submitContext.current.get(clientMsgId) ?? EMPTY_CONTEXT
      dispatch({ type: 'resend', clientMsgId })
      deliver(clientMsgId, text, extras, context).catch(() => {})
      live.current.onResubmitted(stripLines(text, extras.uploads), extras, context)
      return text
    },
    [deliver],
  )

  const discard = useCallback((clientMsgId: string) => {
    const id = live.current.chatId
    if (id) updatePending(id, (list) => list.filter((s) => s.id !== clientMsgId))
    submitExtras.current.delete(clientMsgId)
    submitContext.current.delete(clientMsgId)
    dispatch({ type: 'discard', clientMsgId })
  }, [])

  const stop = useCallback(() => stream.stop(), [stream])

  const sendDecisionFrame = useCallback(
    (requestId: string, frame: ClientFrame, offline: string) => {
      if (!stream.sendFrame(frame)) {
        setLine({ text: offline, tone: 'warn' })
        return
      }
      dispatch({
        type: 'decisionSending',
        requestId,
        sending: true,
        submitted:
          frame.type === 'approval_decision' && frame.decision === 'deny' ? 'deny' : 'allow',
      })
    },
    [stream],
  )

  const decide = useCallback(
    (requestId: string, decision: 'allow' | 'deny') =>
      sendDecisionFrame(
        requestId,
        { type: 'approval_decision', request_id: requestId, decision },
        OFFLINE_APPROVAL_COPY,
      ),
    [sendDecisionFrame],
  )

  const answer = useCallback(
    (requestId: string, answers: Record<string, string>) =>
      sendDecisionFrame(
        requestId,
        { type: 'question_answer', request_id: requestId, answers },
        OFFLINE_ANSWER_COPY,
      ),
    [sendDecisionFrame],
  )

  const dismissQuestion = useCallback(
    (requestId: string) =>
      sendDecisionFrame(
        requestId,
        { type: 'question_answer', request_id: requestId, dismissed: true },
        OFFLINE_ANSWER_COPY,
      ),
    [sendDecisionFrame],
  )

  const prewarm = useCallback(() => {
    const id = live.current.chatId
    if (!id || live.current.state.readOnly) return
    const last = prewarmed.current.get(id) ?? 0
    if (Date.now() - last < PREWARM_GAP_MS) return
    prewarmed.current.set(id, Date.now())
    live.current.client.prepare(id).catch((error: unknown) => {
      const code = errorCode(error)
      if (isReadOnlyKind(code)) {
        dispatch({
          type: 'readOnly',
          text: chatErrorCopy(live.current.brand, '', code),
        })
        return
      }
      prewarmed.current.delete(id)
    })
  }, [])

  const localExchange = useCallback((text: string, reply: string) => {
    const clientMsgId = newClientMsgId()
    dispatch({
      type: 'localExchange',
      clientMsgId,
      text,
      reply,
      at: new Date().toISOString(),
    })
    return clientMsgId
  }, [])

  const localReply = useCallback((text: string) => {
    dispatch({ type: 'localReply', id: newClientMsgId(), text, at: new Date().toISOString() })
  }, [])

  return {
    state,
    phase,
    line,
    loading,
    revalidating,
    topNotice,
    hasOlder: cursor !== null,
    localExchange,
    localReply,
    toolsNote: chatId ? (toolsNotes[chatId] ?? null) : null,
    loadOlder,
    send,
    ensureChat,
    reconcile,
    currentChatId,
    resend,
    discard,
    stop,
    prewarm,
    decide,
    answer,
    dismissQuestion,
  }
}
