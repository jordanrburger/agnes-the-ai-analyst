import { useQueryClient } from '@tanstack/react-query'
import { splitViewContext } from './genui/viewContext'
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react'
import type { ClientFrame, ServerFrame, WorkingCopy } from '../../api/chatFrames'
import type { ApiClient } from '../../api/client'
import { claimNewVersion, releaseNewVersion } from '../../api/newVersion'
import { serverIsBack } from '../../api/reloadWhenBack'
import { toast } from '../../patterns/toast'
import { isSelectionRefusal, selectionRefusalCopy } from './artifactTarget'
import { artifactLabel } from './artifactPick'
import {
  composeText,
  EMPTY_TAKEN,
  isEmptyTaken,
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
  chatErrorRetryable,
  chatLimitCopy,
  chatLimitOf,
  forbiddenCopy,
  HISTORY_COPY,
  isReadOnlyKind,
  OFFLINE_ANSWER_COPY,
  OFFLINE_APPROVAL_COPY,
  PLUGIN_CHECK_FAILED_COPY,
  HISTORY_RETRY_WAIT,
  RESTARTING_NOTICE_ID,
  refusalCopy,
  RESTORE_COPY,
  SESSION_EXPIRED_COPY,
  undeliveredCopy,
  withDetail,
} from './errorCopy'
import { cardMsgId } from './automaticMessage'
import { EMPTY_CONTEXT, isEmptyContext, type ComposerContext } from './composerContext'
import { quoteOf } from './contextSelection'
import { historyFingerprint } from './fingerprint'
import { historyKey, takePrefetchedHistory } from './historyCache'
import { landingApi } from './landingApi'
import type { PluginCheckActions } from './NoticeRow'
import type { Journeys } from './journeys'
import {
  emptyTranscript,
  type ApprovalChoice,
  type HistoryMessage,
  type ChatNotice,
  type CreatedSession,
  type NoticeTone,
  type TranscriptState,
} from './model'
import {
  parsePending,
  pendingKey,
  readPending,
  resumable,
  settleAgainstRows,
  updatePending,
  writePending,
} from './pendingSubmits'
import { NO_EXTRAS, redirectToSignIn, stashDraftForSignIn, type SignInExtras } from './signIn'
import {
  createChatStream,
  isRuntimeReadyFrame,
  OUTBOX_DEADLINE_MS,
  type ChatStream,
  type OpenSocket,
  type PreparedConnection,
  type StreamPhase,
  type StreamStatus,
} from './stream'
import { ModelChoiceRefused } from './modelChoice'
import { WorkingCopyMissing } from './workflowPropose'
import {
  adminChangeFrames,
  outsideContentFrame,
  stopProofCandidates,
  transcriptReducer,
} from './transcriptReducer'
import { uploadsApi, type UploadsApi } from './uploadsApi'
import {
  STOP_COPY,
  STILL_WAITING_COPY,
  stopEntries,
  TURN_OUTCOME_COPY,
  turnStateReconcileAction,
  type StopEntry,
  frameLine,
} from './turnStatus'
import { createTurnWatcher, type TurnWatcher } from './turnWatcher'
import type { SteeringOutcome } from './steering'

export interface StatusLine {
  text: string
  tone: NoticeTone
  origin?: 'startup' | 'send'
  action?: { label: string; run: () => void }
}

export type ToolsSnapshot = Pick<
  CreatedSession,
  | 'agent_id'
  | 'tools_check'
  | 'tools_hidden_unavailable'
  | 'tools_label'
  | 'tools_limited'
  | 'tools_unavailable'
  | 'tools_scope'
>

export interface ChatSessionOptions {
  api: ApiClient
  chatId: string | null
  brand: string
  viewerEmail: string | undefined
  newestFirst: boolean | null
  embeddedAgent: string | null
  agentConversations?: boolean
  conversationPrewarm?: boolean
  backgroundRuns?: boolean
  adminChanges?: boolean
  pageSurface?: boolean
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
  adoptModel?: (chatId: string) => void
  applyModel?: (chatId: string) => Promise<void>
  onRestoreContext: (taken: ComposerContext) => void
  onFrame?: (frame: ServerFrame) => void
  workingCopy?: () => Promise<WorkingCopy | null>
  openSocket?: OpenSocket
  createSession?: () => Promise<CreatedSession>
}

interface PreparedSession {
  agent: string | undefined
  memoryOff: boolean
  claimed: boolean
  promise: Promise<CreatedSession>
  connection: PreparedConnection | null
  timer: ReturnType<typeof setTimeout> | null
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
  pluginCheck: PluginCheckActions
  send: (text: string, taken?: TakenAttachments, context?: ComposerContext, reuse?: string) => void
  sendFromCard: (text: string) => void
  localExchange: (text: string, reply: string) => string
  localReply: (text: string) => void
  ensureChat: () => Promise<string>
  reconcile: (chatId: string) => Promise<boolean>
  currentChatId: () => string | null
  resend: (clientMsgId: string) => string
  askAgain: (clientMsgId: string) => void
  discard: (clientMsgId: string) => void
  stop: () => void
  canSteer: boolean
  steeringPending: boolean
  steer: (text: string) => boolean
  prewarm: () => void
  invalidatePreparation: () => void
  preparationPending: boolean
  decide: (requestId: string, decision: ApprovalChoice, change?: string) => void
  answer: (requestId: string, answers: Record<string, string>) => void
  dismissQuestion: (requestId: string) => void
  decideAdminChange: (requestId: string, decision: 'run' | 'decline', digest: string) => void
  clearOutsideContent: () => Promise<void>
}

const ADMIN_CHANGE_FAILED_COPY = 'That did not go through. Try again.'

const ADMIN_CHANGE_REFUSED_COPY: Readonly<Record<number, string>> = {
  404: 'This change is no longer available.',
  409: 'This change was already decided or has changed since the card showed it.',
  410: 'This change expired before it was decided.',
}

const HISTORY_RETRY_MS = 3000
const BUSY_RETRY_MS = 2000
const RESTORE_RETRY_MS = 10_000
const PREWARM_GAP_MS = 20_000
const PREPARATION_TTL_MS = 50_000
const TURN_STATE_DEFER_MS = 2000

const isTransient = (error: unknown) => {
  const status = errorStatus(error)
  return status === 0 || status >= 500
}

const errorMessage = (error: unknown) => (error instanceof Error ? error.message : String(error))

const newClientMsgId = () => crypto.randomUUID()

const laterTimestamp = (a: string, b: string): boolean => {
  const byMs = Date.parse(a) - Date.parse(b)
  return byMs > 0 || (byMs === 0 && a > b)
}

const latestFirstSeen = (sources: readonly { firstSeenAt?: string }[]): string | undefined =>
  sources.reduce<string | undefined>(
    (latest, source) =>
      source.firstSeenAt && (!latest || laterTimestamp(source.firstSeenAt, latest))
        ? source.firstSeenAt
        : latest,
    undefined,
  )

const messageText = (state: TranscriptState, clientMsgId: string) => {
  for (const item of state.items) {
    if (item.kind === 'message' && item.message.clientMsgId === clientMsgId) {
      return item.message.parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('')
    }
  }
  return ''
}

const ACCEPTED_REQUESTS_KEPT = 20

const turnQuestion = (state: TranscriptState, turnId: string) => {
  let last = ''
  for (const item of state.items) {
    if (item.kind !== 'message' || item.message.role !== 'user') continue
    const text = item.message.parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('')
    if (item.message.turnId === turnId) return text
    if (text.trim()) last = text
  }
  return last
}

const failureShown = (state: TranscriptState, turnId: string) => {
  const at = state.items.findIndex(
    (item) =>
      item.kind === 'message' &&
      item.message.role === 'assistant' &&
      item.message.turnId === turnId,
  )
  if (at === -1) return false
  for (const item of state.items.slice(at + 1)) {
    if (item.kind === 'message' && item.message.role === 'user') return false
    if (item.kind === 'notice' && item.notice.tone !== 'info') return true
  }
  return false
}

const outcomeLine = (
  outcome: string,
  question: string,
  sendAgain: (text: string) => void,
  shown = false,
): StatusLine | null => {
  const text = TURN_OUTCOME_COPY[outcome]
  if (!text || (outcome === 'interrupted' && shown)) return null
  const label =
    outcome === 'not_answered' ? 'Send again' : outcome === 'interrupted' ? 'Ask again' : null
  return label && question.trim()
    ? { text, tone: 'info', action: { label, run: () => sendAgain(question) } }
    : { text, tone: 'info' }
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

const reloadPage = () => window.location.reload()

const clearSendLine = (previous: StatusLine | null): StatusLine | null =>
  previous?.origin === 'send' ? null : previous

const lineFor = (status: StreamStatus): StatusLine | null | undefined => {
  if (status.phase === 'readOnly') return undefined
  if (status.message)
    return {
      text: status.message,
      tone: status.phase === 'failed' ? 'error' : 'info',
      ...(status.phase === 'starting' ? { origin: 'startup' as const } : {}),
    }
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
  conversationPrewarm = false,
  backgroundRuns = false,
  adminChanges = false,
  pageSurface = false,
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
  adoptModel,
  applyModel,
  onRestoreContext,
  onFrame: onFrameOption,
  workingCopy,
  openSocket = browserSocket,
  createSession,
}: ChatSessionOptions): ChatSession => {
  const client = useMemo(() => chatApi(api), [api])
  const uploads = useMemo(() => uploadsApi(api), [api])
  const landing = useMemo(() => landingApi(api), [api])
  const prepared = useRef<PreparedSession | null>(null)
  const submitExtras = useRef(new Map<string, TakenAttachments>())
  const submitContext = useRef(new Map<string, ComposerContext>())
  const streamRef = useRef<ChatStream | null>(null)
  const stopCandidates = useRef<{ chatId: string; ids: string[] } | null>(null)
  const creating = useRef<Promise<string> | null>(null)
  const queryClient = useQueryClient()
  const [state, dispatch] = useReducer(transcriptReducer, emptyTranscript)
  const [phase, setPhase] = useState<StreamPhase>('idle')
  const [preparationPending, setPreparationPending] = useState(false)
  const preparationEpoch = useRef(0)
  const preparationTarget = useRef<string | null>(null)
  const preparationExpired = useRef(false)
  const preparationTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [line, setLine] = useState<StatusLine | null>(null)
  const sendRef = useRef<
    (text: string, taken?: TakenAttachments, context?: ComposerContext) => void
  >(() => {})
  const acceptedRequests = useRef(
    new Map<string, { taken: TakenAttachments; context: ComposerContext }>(),
  )
  const sendAgain = useCallback((turnId: string, text: string) => {
    const request = acceptedRequests.current.get(turnId)
    setLine(null)
    sendRef.current(text, request?.taken ?? EMPTY_TAKEN, request?.context ?? EMPTY_CONTEXT)
  }, [])
  const [loading, setLoading] = useState(chatId !== null)
  const [revalidating, setRevalidating] = useState(false)
  const [topNotice, setTopNotice] = useState<ChatNotice | null>(null)
  const [cursor, setCursor] = useState<string | null>(null)
  const [toolsNotes, setToolsNotes] = useState<Readonly<Record<string, ToolsSnapshot>>>({})
  const [steeringCapability, setSteeringCapability] = useState({ chatId, supported: false })
  const [steeringPending, setSteeringPending] = useState(false)
  const steering = useRef<{
    chatId: string
    id: string
    text: string
    turnId: string
    persisted: boolean
    unconfirmed?: boolean
  } | null>(null)
  const live = useRef({
    state,
    brand,
    chatId,
    client,
    viewerEmail,
    newestFirst,
    embeddedAgent,
    agentConversations,
    conversationPrewarm,
    backgroundRuns,
    adminChanges,
    pageSurface,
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
    adoptModel,
    applyModel,
    onRestoreContext,
    onFrame: onFrameOption,
    createSession,
    workingCopy,
  })
  const created = useRef<string | null>(null)
  const carried = useRef<ChatNotice | null>(null)
  const fallbackAgent = useRef<string | null>(null)
  const fingerprint = useRef('')
  const adminLoaded = useRef<string | null>(null)
  const recheck = useRef(false)
  const historyFailed = useRef<string | null>(null)
  const olderBusy = useRef(false)
  const olderFailed = useRef(false)
  const olderLoaded = useRef(false)
  const prewarmed = useRef(new Map<string, number>())
  const ownLine = useRef<string | null>(null)
  const answerWait = useRef<{ timer: ReturnType<typeof setTimeout> | null } | null>(null)
  const resendRef = useRef<(clientMsgId: string) => string>(() => '')
  const resumeQueue = useRef(new Set<string>())
  const restoreRef = useRef<(id: string) => Promise<void>>(async () => {})
  const mounted = useRef(true)
  const historyRequest = useRef(0)
  const opening = useRef<string | null>(null)
  const deferred = useRef(new Set<ReturnType<typeof setTimeout>>())

  const defer = useCallback((id: string, run: () => void, delay: number) => {
    const timer = setTimeout(() => {
      deferred.current.delete(timer)
      if (mounted.current && live.current.chatId === id) run()
    }, delay)
    deferred.current.add(timer)
  }, [])

  const versionClaim = useRef<(() => boolean) | null>(null)
  useEffect(() => {
    if (!pageSurface) return undefined
    const claim = () => {
      const restarting = live.current.state.items.some(
        (item) => item.kind === 'notice' && item.notice.id === RESTARTING_NOTICE_ID,
      )
      if (!mounted.current || !restarting) return false
      dispatch({ type: 'newVersion', brand: live.current.brand, reload: reloadPage })
      return true
    }
    versionClaim.current = claim
    const release = claimNewVersion(claim)
    return () => {
      versionClaim.current = null
      release()
    }
  }, [pageSurface])

  const readHistory = useCallback(async (id: string) => {
    const request = ++historyRequest.current
    const current = () =>
      mounted.current && live.current.chatId === id && request === historyRequest.current
    try {
      const page = await live.current.client.messages(id, live.current.newestFirst === true)
      return current() ? page : null
    } catch (error: unknown) {
      if (current()) throw error
      return null
    }
  }, [])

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
      conversationPrewarm,
      backgroundRuns,
      adminChanges,
      pageSurface,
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
      adoptModel,
      applyModel,
      onRestoreContext,
      onFrame: onFrameOption,
      createSession,
      workingCopy,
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

  const receiveSteering = useCallback(
    (
      id: string,
      outcome: Pick<SteeringOutcome, 'client_msg_id' | 'status' | 'reason'> & {
        message_id?: string | null
      },
      persisted: boolean,
    ) => {
      const pending = steering.current
      if (!pending || pending.chatId !== id || pending.id !== outcome.client_msg_id) return
      if (persisted) pending.persisted = true
      const settled =
        pending.unconfirmed && (outcome.status === 'requested' || outcome.status === 'unconfirmed')
      if (outcome.status === 'unconfirmed') pending.unconfirmed = true
      dispatch({
        type: 'frame',
        frame: { type: 'steer_result', turn_id: pending.turnId, ...outcome },
        now: Date.now(),
        brand: live.current.brand,
      })
      if (settled) return
      if (outcome.status === 'requested') {
        setLine({ text: 'Update requested — waiting for the agent', tone: 'info' })
        return
      }
      setSteeringPending(false)
      if (outcome.status === 'delivered') {
        setLine({ text: 'Update delivered to the current answer', tone: 'info' })
      } else {
        if (!pending.persisted && outcome.status === 'rejected') {
          live.current.onRestoreDraft(pending.text)
        }
        setLine({
          text:
            outcome.reason === 'too_late'
              ? 'The answer already finished. Send your change as a follow-up.'
              : outcome.status === 'unconfirmed'
                ? 'Update not confirmed. Check the answer before sending it again.'
                : 'Could not update this answer. Send your change as a follow-up.',
          tone: 'warn',
        })
      }
      if (outcome.status !== 'unconfirmed') steering.current = null
    },
    [],
  )

  const reconcileSteering = useCallback(
    (id: string, messages: readonly HistoryMessage[]) => {
      const pending = steering.current
      if (!pending || pending.chatId !== id) return
      for (const row of messages) {
        if (row.role !== 'user' || row.client_msg_id !== `steer:${pending.id}`) continue
        for (const part of row.parts ?? []) {
          if (part.type === 'text' && part.steering)
            receiveSteering(id, { ...part.steering, message_id: row.id }, true)
        }
      }
    },
    [receiveSteering],
  )

  const loadAdminState = useCallback(async (id: string) => {
    const { client: current } = live.current
    try {
      const [rows, outside] = await Promise.all([
        current.adminChanges(id),
        current.outsideContent(id),
      ])
      if (!mounted.current || live.current.chatId !== id) return
      const brandNow = live.current.brand
      for (const frame of adminChangeFrames(rows))
        dispatch({ type: 'frame', frame, now: Date.now(), brand: brandNow })
      dispatch({
        type: 'frame',
        frame: outsideContentFrame(outside),
        now: Date.now(),
        brand: brandNow,
      })
    } catch {
      if (adminLoaded.current === id) adminLoaded.current = null
    }
  }, [])

  const applyHistory = useCallback(
    (id: string, page: HistoryPage) => {
      if (live.current.chatId !== id) return
      reconcileSteering(id, page.messages)
      stopCandidates.current = { chatId: id, ids: stopProofCandidates(page.messages) }
      const admitted = new Set(
        readPending(id)
          .filter((submit) => submit.admission)
          .map((submit) => submit.id),
      )
      const own = page.messages.filter(
        (row) =>
          row.role === 'user' &&
          (!row.sender_email ||
            row.sender_email === live.current.viewerEmail ||
            (!!row.client_msg_id && admitted.has(row.client_msg_id))),
      )
      streamRef.current?.noteAccepted(
        id,
        own.flatMap((row) =>
          row.client_msg_id && row.turn_id
            ? [{ clientMsgId: row.client_msg_id, turnId: row.turn_id }]
            : [],
        ),
      )
      updatePending(id, (submits) => settleAgainstRows(submits, own, live.current.viewerEmail))
      for (const row of own) {
        if (row.client_msg_id) {
          submitExtras.current.delete(row.client_msg_id)
          submitContext.current.delete(row.client_msg_id)
        }
      }
      const print = historyFingerprint(page.messages)
      queryClient.setQueryData(historyKey(id), page)
      if (print !== fingerprint.current) {
        fingerprint.current = print
        dispatch({ type: 'history', messages: page.messages, brand: live.current.brand })
      }
      if (!olderLoaded.current) setCursor(page.nextCursor)
      if (live.current.adminChanges && adminLoaded.current !== id) {
        adminLoaded.current = id
        void loadAdminState(id)
      }
    },
    [queryClient, reconcileSteering, loadAdminState],
  )

  const reconcile = useCallback(
    async (id: string): Promise<boolean> => {
      if (opening.current === id) return true
      try {
        const page = await readHistory(id)
        if (!page) return true
        reconcileSteering(id, page.messages)
        if (historyFingerprint(page.messages) === fingerprint.current) return true
        if (live.current.state.turnInFlight || hasSending(live.current.state)) {
          if (live.current.backgroundRuns)
            dispatch({ type: 'canonicalPosts', messages: page.messages })
          return false
        }
        applyHistory(id, page)
        return true
      } catch (error: unknown) {
        handleAccess(error)
        return false
      }
    },
    [applyHistory, handleAccess, reconcileSteering, readHistory],
  )

  const showHeld = useCallback((id: string) => {
    const held = readPending(id).filter((s) => !streamRef.current?.isQueued(s.id))
    if (held.length === 0) return
    const now = Date.now()
    dispatch({
      type: 'restoreUnsent',
      submits: held.map((s) => ({ clientMsgId: s.id, text: s.text })),
    })
    for (const s of held) if (!s.unsent && resumable(s, now)) resumeQueue.current.add(s.id)
  }, [])

  const restorePending = useCallback(
    async (id: string) => {
      const stored = readPending(id)
      const first = stored[0]
      if (!first) return
      try {
        const rows = await live.current.client.after(id, first.afterMessageId)
        if (live.current.chatId !== id) return
        const rest = settleAgainstRows(readPending(id), rows, live.current.viewerEmail)
        const now = Date.now()
        const resume = new Set(rest.filter((s) => resumable(s, now)).map((s) => s.id))
        writePending(
          id,
          rest.map((s) => (resume.has(s.id) ? s : { ...s, unsent: true })),
        )
        const shown = rest.filter((s) => !streamRef.current?.isQueued(s.id))
        if (shown.length === 0) return
        dispatch({
          type: 'restoreUnsent',
          submits: shown.map((s) => ({ clientMsgId: s.id, text: s.text })),
        })
        for (const s of shown) if (resume.has(s.id)) resumeQueue.current.add(s.id)
        if (rest.some((s) => !s.unsent && !resume.has(s.id))) {
          notice({ tone: 'warn', text: undeliveredCopy(live.current.brand) })
        }
      } catch (error: unknown) {
        if (errorStatus(error) === 401) expire(stored.map((s) => s.text))
        else {
          if (live.current.chatId === id) showHeld(id)
          defer(id, () => void restoreRef.current(id), RESTORE_RETRY_MS)
        }
      }
    },
    [expire, notice, defer, showHeld],
  )

  const retryHistory = useCallback(
    (id: string, quiet: boolean) => {
      if (live.current.chatId !== id || historyFailed.current !== id) return
      const current = live.current.state
      if (current.turnInFlight || hasSending(current)) {
        if (current.turnInFlight && !hasSending(current))
          setTopNotice({ id: 'history-failed', tone: 'info', text: HISTORY_RETRY_WAIT })
        else if (!quiet) {
          ownLine.current = HISTORY_RETRY_WAIT
          setLine({ text: HISTORY_RETRY_WAIT, tone: 'info' })
        }
        defer(id, () => retryHistory(id, quiet), BUSY_RETRY_MS)
        return
      }
      const clearWait = () => setLine((prev) => (prev?.text === HISTORY_RETRY_WAIT ? null : prev))
      readHistory(id).then(
        (page) => {
          if (!page) return
          historyFailed.current = null
          clearWait()
          setTopNotice(null)
          applyHistory(id, page)
          void restoreRef.current(id)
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
    [applyHistory, handleAccess, defer, readHistory],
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

  const settleAnswerWait = () => {
    const wait = answerWait.current
    if (!wait) return
    if (wait.timer !== null) clearTimeout(wait.timer)
    answerWait.current = null
    if (ownLine.current === STILL_WAITING_COPY) ownLine.current = null
    setLine((prev) => (prev?.text === STILL_WAITING_COPY ? null : prev))
  }

  const awaitAnswer = () => {
    if (answerWait.current) {
      if (answerWait.current.timer === null)
        setLine((previous) => previous ?? { text: STILL_WAITING_COPY, tone: 'info' })
      return
    }
    const wait: { timer: ReturnType<typeof setTimeout> | null } = { timer: null }
    const arm = () => {
      wait.timer = setTimeout(() => {
        if (answerWait.current !== wait) return
        if (!navigator.onLine || document.hidden) {
          arm()
          return
        }
        wait.timer = null
        ownLine.current = STILL_WAITING_COPY
        setLine({ text: STILL_WAITING_COPY, tone: 'info' })
      }, OUTBOX_DEADLINE_MS)
    }
    answerWait.current = wait
    arm()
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
        if (turnState === 'possibly_running' || turnState === 'uncertain') {
          awaitAnswer()
          return
        }
        settleAnswerWait()
        if (turnState === 'running') {
          ownLine.current = null
          if (!live.current.state.turnInFlight) dispatch({ type: 'turn', inFlight: true })
          return
        }
        const own = ownLine.current
        ownLine.current = null
        setLine((prev) => (prev && prev.text === own ? null : prev))
      },
      onRefused: (error) => handlers.current.handleAccess(error),
      onTurnOutcome: (turn) => {
        const id = live.current.chatId
        if (id) holder.stream?.noteTurnStatus(id, { state: 'idle', turns: [turn] })
        const outcome =
          turn.stop || turn.state === 'stopped'
            ? null
            : outcomeLine(
                turn.state,
                turnQuestion(live.current.state, turn.turn_id),
                (text) => sendAgain(turn.turn_id, text),
                failureShown(live.current.state, turn.turn_id),
              )
        if (outcome) setLine(outcome)
      },
      onStopTurns: (turns, id) => {
        if (live.current.chatId !== id) return
        holder.stream?.noteTurnStatus(id, { state: 'idle', turns })
        noteStops(stopEntries(turns))
        dispatch({ type: 'turnStatus', turns })
      },
    })

    const stream: ChatStream = createChatStream({
      openSocket,
      requiresRuntimeReady: () => live.current.conversationPrewarm,
      mintTicket: (id) =>
        live.current.client.ticket(
          id,
          [
            ...new Set([
              ...watcher.trackedIds(id),
              ...(stopCandidates.current?.chatId === id ? stopCandidates.current.ids : []),
            ]),
          ].slice(0, 20),
        ),
      cancelTurns: (id, turnIds) => live.current.client.cancel(id, turnIds),
      turnStatus: (id, turnIds) => live.current.client.status(id, turnIds),
      trackedTurnIds: (id) => watcher.trackedIds(id),
      isTurnInFlight: () => live.current.state.turnInFlight,
      isExecutionInFlight: () =>
        !!live.current.state.activeTurnId ||
        live.current.state.items.some(
          (item) => item.kind === 'message' && item.message.streaming === true,
        ),
      onFrame: (frame) => handlers.current.onFrame(frame),
      onFullRefresh: () => {
        const id = live.current.chatId
        if (!id) return
        readHistory(id).then(
          (page) => {
            if (page) handlers.current.applyHistory(id, page)
          },
          (error: unknown) => {
            if (!handlers.current.handleAccess(error)) {
              setLine({ text: `Could not load history: ${errorMessage(error)}`, tone: 'warn' })
            }
          },
        )
      },
      onStatus: (status) => {
        if (
          status.phase === 'closed' ||
          status.phase === 'failed' ||
          status.phase === 'readOnly' ||
          status.phase === 'idle'
        ) {
          const pending = steering.current
          if (pending)
            receiveSteering(
              pending.chatId,
              { client_msg_id: pending.id, status: 'unconfirmed' },
              false,
            )
          setPreparationPending(false)
          if (preparationTimer.current !== null) clearTimeout(preparationTimer.current)
          preparationTimer.current = null
          setLine((previous) => (previous?.origin === 'startup' ? null : previous))
        }
        if ((status.phase === 'reconnecting' || status.phase === 'quiescing') && !status.message)
          setLine((previous) => (previous?.origin === 'startup' ? null : previous))
        if (status.phase === 'failed' && live.current.pageSurface)
          dispatch({ type: 'dropNotice', id: RESTARTING_NOTICE_ID })
        setPhase(status.phase)
        const next =
          preparationExpired.current && status.phase === 'starting' ? null : lineFor(status)
        if (next !== undefined)
          setLine((previous) =>
            previous?.text === STILL_WAITING_COPY && (next === null || next.origin === 'startup')
              ? previous
              : next,
          )
      },
      onAdmitting: (clientMsgId) => {
        const id = live.current.chatId
        if (id)
          updatePending(id, (submits) =>
            submits.map((submit) =>
              submit.id === clientMsgId ? { ...submit, admission: true } : submit,
            ),
          )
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
      onSendFailure: (copy) => setLine({ text: copy, tone: 'error', origin: 'send' }),
      onStopCopy: (copy, tone) => {
        if (copy === STOP_COPY.confirmed)
          setLine((prev) => (prev?.text.startsWith('Stop') ? null : prev))
        else setLine({ text: copy, tone })
      },
      onTicket: (id, ticket) => {
        if (ticket.turnStatus) watcher.observe(id, ticket.turnStatus)
        dispatch({ type: 'serverBack' })
      },
      onRefused: (error) => handlers.current.handleAccess(error),
      onTurn: (inFlight) => dispatch({ type: 'turn', inFlight }),
      onConnected: (inFlight) => dispatch({ type: 'connected', inFlight }),
      onReadOnly: (text) => dispatch({ type: 'readOnly', text }),
      isHidden: () => document.visibilityState === 'hidden',
      isOnline: () => navigator.onLine,
      waitForServer: () => serverIsBack(),
    })
    holder.stream = stream
    return { stream, watcher }
  })

  streamRef.current = stream

  const onFrame = (frame: ServerFrame) => {
    const id = live.current.chatId
    switch (frame.type) {
      case 'ready':
      case 'runner_ready':
        if (frame.type === 'ready' && typeof frame.steering_supported === 'boolean') {
          setSteeringCapability({ chatId: id, supported: frame.steering_supported })
        }
        if (!isRuntimeReadyFrame(frame, live.current.conversationPrewarm)) break
        preparationExpired.current = false
        setPreparationPending(false)
        if (preparationTimer.current !== null) clearTimeout(preparationTimer.current)
        preparationTimer.current = null
        watcher.stop()
        settleAnswerWait()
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
      case 'context_cleared':
        historyRequest.current += 1
        if (id) queryClient.removeQueries({ queryKey: historyKey(id), exact: true })
        setLoading(false)
        setRevalidating(false)
        break
      case 'steer_result': {
        if (id) receiveSteering(id, frame, !!frame.message_id)
        break
      }
      case 'token':
        if (frame.text.trim()) live.current.journeys.mark('chat_first_token')
        break
      case 'user_message_ack':
      case 'user_message_nack':
        if (id && frame.client_msg_id) {
          const done = frame.client_msg_id
          updatePending(id, (list) => list.filter((s) => s.id !== done))
          if (frame.type === 'user_message_ack') {
            if (frame.turn_id) {
              const accepted = acceptedRequests.current
              accepted.set(frame.turn_id, {
                taken: { uploads: [], artifacts: submitExtras.current.get(done)?.artifacts ?? [] },
                context: submitContext.current.get(done) ?? EMPTY_CONTEXT,
              })
              for (const key of accepted.keys()) {
                if (accepted.size <= ACCEPTED_REQUESTS_KEPT) break
                accepted.delete(key)
              }
            }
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
          else if (
            frame.persisted !== false &&
            !(frame.persisted && chatErrorRetryable(frame.kind))
          ) {
            submitExtras.current.delete(done)
            submitContext.current.delete(done)
          }
        }
        live.current.journeys.cancel('chat_first_token')
        break
      case 'cancelled':
      case 'done':
        if (steering.current?.chatId === id) {
          receiveSteering(id, { client_msg_id: steering.current.id, status: 'unconfirmed' }, false)
        }
        live.current.journeys.end('chat_first_token')
        void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
        document.dispatchEvent(new CustomEvent('agnes:turn-end'))
        if (id && historyFailed.current === id) defer(id, () => retryHistory(id, true), 1000)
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
    if (
      steering.current?.chatId === id &&
      steering.current.turnId === frame.turn_id &&
      (frame.outcome || frame.stop === 'confirmed')
    )
      receiveSteering(id, { client_msg_id: steering.current.id, status: 'unconfirmed' }, false)
    if (frame.stop) {
      stream.noteStops([
        { turn_id: frame.turn_id, stop: frame.stop, state: frame.outcome ?? undefined },
      ])
      if (frame.stop === 'confirmed') watcher.untrack(id, frame.turn_id)
    } else {
      const outcome =
        frame.outcome && frame.outcome !== 'stopped'
          ? outcomeLine(
              frame.outcome,
              turnQuestion(live.current.state, frame.turn_id),
              (text) => sendAgain(frame.turn_id, text),
              failureShown(live.current.state, frame.turn_id),
            )
          : null
      if (outcome) setLine(outcome)
    }
    const attempt = () => {
      if (live.current.chatId !== id) return
      const action = turnStateReconcileAction({
        outcome: frame.outcome,
        late: frame.late,
        busy: live.current.state.turnInFlight || stream.pendingCount() > 0,
      })
      if (action === 'now') void reconcile(id)
      if (action === 'defer') defer(id, attempt, TURN_STATE_DEFER_MS)
    }
    attempt()
  }

  useEffect(() => {
    handlers.current = { reconcile, handleAccess, applyHistory, notice, onFrame }
  })

  useEffect(() => {
    mounted.current = true
    const timers = deferred.current
    return () => {
      mounted.current = false
      historyRequest.current += 1
      for (const timer of timers) clearTimeout(timer)
      timers.clear()
      stream.close()
    }
  }, [stream])

  useEffect(() => {
    const onBackgroundResult = (event: Event) => {
      const id = live.current.chatId
      if (
        !live.current.backgroundRuns ||
        !id ||
        !(event instanceof CustomEvent) ||
        event.detail?.chat_id !== id
      )
        return
      void reconcile(id)
      void queryClient.invalidateQueries({
        queryKey: ['chat', 'agent-runs'],
        predicate: (query) => query.queryKey[3] === id,
      })
    }
    window.addEventListener('agnes:background-result-ready', onBackgroundResult)
    return () => window.removeEventListener('agnes:background-result-ready', onBackgroundResult)
  }, [queryClient, reconcile])

  useEffect(() => {
    const onVisibility = () => {
      watcher.visibilityChanged()
      if (document.visibilityState === 'visible') stream.wake()
    }
    const onWake = () => stream.wake()
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('online', onWake)
    window.addEventListener('pageshow', onWake)
    window.addEventListener('focus', onWake)
    return () => {
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('online', onWake)
      window.removeEventListener('pageshow', onWake)
      window.removeEventListener('focus', onWake)
      watcher.stop()
    }
  }, [watcher, stream])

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
        showHeld(id)
        setTopNotice({
          id: 'history-failed',
          tone: 'warn',
          text: HISTORY_COPY.failed,
          action: { label: 'Retry', run: () => retryHistory(id, false) },
        })
        defer(id, () => retryHistory(id, true), HISTORY_RETRY_MS)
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
    [expire, leaveWith, retryHistory, stream, defer, showHeld],
  )

  const modeKnown = newestFirst !== null

  useEffect(() => {
    live.current.chatId = chatId
    if (created.current === chatId && chatId !== null) return
    if (chatId === null && creating.current !== null) return
    historyRequest.current += 1
    for (const timer of deferred.current) clearTimeout(timer)
    deferred.current.clear()
    dispatch({ type: 'reset' })
    if (versionClaim.current) releaseNewVersion(versionClaim.current)
    stream.close()
    watcher.stop()
    settleAnswerWait()
    resumeQueue.current.clear()
    fingerprint.current = ''
    adminLoaded.current = null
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
    opening.current = chatId
    const fresh = takePrefetchedHistory(queryClient, chatId)
    const prefetching = queryClient.getQueryState(historyKey(chatId))?.fetchStatus === 'fetching'
    const first = fresh
      ? Promise.resolve(fresh)
      : prefetching
        ? queryClient
            .query({
              queryKey: historyKey(chatId),
              queryFn: () =>
                live.current.client.messages(chatId, live.current.newestFirst === true),
            })
            .then((page) => {
              takePrefetchedHistory(queryClient, chatId)
              return live.current.chatId === chatId ? page : null
            })
        : readHistory(chatId)
    first.then(
      (page) => {
        if (cancelled || !page) return
        opening.current = null
        applyHistory(chatId, page)
        setLoading(false)
        setRevalidating(false)
        live.current.journeys.end('chat_open')
        recheck.current = true
        void restorePending(chatId)
        void stream.open(chatId)
      },
      (error: unknown) => {
        if (cancelled) return
        opening.current = null
        historyFailure(chatId, error)
      },
    )
    return () => {
      cancelled = true
      if (opening.current === chatId) opening.current = null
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
    readHistory,
  ])

  const releasePrepared = useCallback(() => {
    preparationEpoch.current += 1
    preparationTarget.current = null
    preparationExpired.current = false
    setPreparationPending(false)
    if (preparationTimer.current !== null) clearTimeout(preparationTimer.current)
    preparationTimer.current = null
    const unused = prepared.current
    prepared.current = null
    if (!unused || unused.claimed) return
    if (unused.timer !== null) clearTimeout(unused.timer)
    unused.connection?.close()
    void unused.promise.then((row) => landing.release(row.id)).catch(() => {})
  }, [landing])

  useEffect(() => releasePrepared, [releasePrepared])

  useEffect(() => {
    if (chatId !== null && chatId !== preparationTarget.current) releasePrepared()
  }, [chatId, releasePrepared])

  const beginPreparation = useCallback(
    (id: string | null) => {
      const epoch = ++preparationEpoch.current
      preparationTarget.current = id
      preparationExpired.current = false
      setPreparationPending(id === null || !stream.isRuntimeReady(id))
      if (preparationTimer.current !== null) clearTimeout(preparationTimer.current)
      preparationTimer.current = setTimeout(() => {
        preparationTimer.current = null
        if (epoch !== preparationEpoch.current) return
        preparationExpired.current = true
        setPreparationPending(false)
        setLine((previous) => (previous?.origin === 'startup' ? null : previous))
      }, PREPARATION_TTL_MS)
      return epoch
    },
    [stream],
  )

  const createChat = useCallback(async (): Promise<string> => {
    const agent = fallbackAgent.current ?? live.current.pickedAgent() ?? undefined
    if (agent && agent === live.current.embeddedAgent && live.current.agentConversations) {
      const mainId = await openMainConversation(live.current.client, agent)
      if (mainId) {
        live.current.adoptModel?.(mainId)
        created.current = mainId
        live.current.chatId = mainId
        live.current.journeys.end('chat_new')
        live.current.onCreated(mainId)
        await stream.open(mainId)
        return mainId
      }
    }
    const memoryOff = !agent && live.current.memoryOff()
    let warm = prepared.current
    if (warm && (warm.agent !== agent || warm.memoryOff !== memoryOff)) {
      releasePrepared()
      warm = null
    }
    if (warm) {
      warm.claimed = true
      if (warm.timer !== null) clearTimeout(warm.timer)
      prepared.current = null
    }
    const session = await (warm?.promise ??
      live.current.createSession?.() ??
      live.current.client.create(agent, memoryOff))
    fallbackAgent.current = null
    const id = session.id
    if (live.current.conversationPrewarm && !stream.isRuntimeReady(id)) beginPreparation(id)
    if (warm) preparationTarget.current = id
    live.current.adoptModel?.(id)
    created.current = id
    live.current.chatId = id
    setToolsNotes((prev) => ({ ...prev, [session.id]: session }))
    live.current.journeys.end('chat_new')
    live.current.onCreated(id)
    if (!warm?.connection?.adopt())
      await stream.open(id, warm?.connection ? undefined : session.ws_url)
    return id
  }, [stream, releasePrepared, beginPreparation])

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
      let copy: WorkingCopy | null
      try {
        id = await ensureChat()
        await live.current.applyModel?.(id)
        await carryUploads(uploads, extras, id)
        copy = (await live.current.workingCopy?.()) ?? null
      } catch (error: unknown) {
        const stripped = stripLines(text, extras.uploads)
        const typed = splitViewContext(stripped)?.question ?? stripped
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
        if (error instanceof ModelChoiceRefused) {
          live.current.onRestoreDraft(typed)
          return
        }
        if (errorStatus(error) === 404 && errorCode(error) === 'agent_not_found') {
          live.current.onRestoreDraft(typed)
          live.current.onAgentRefused()
          return
        }
        const b = live.current.brand
        const message = errorMessage(error)
        const code = errorCode(error)
        live.current.onRestoreDraft(typed)
        if (code === 'concurrency_cap') {
          setLine({ text: chatLimitCopy(chatLimitOf(error)), tone: 'warn' })
          return
        }
        const refusal =
          error instanceof WorkingCopyMissing
            ? { text: `${error.message} Your question is back in the box.`, tone: 'warn' as const }
            : refusalCopy(b, errorStatus(error), code, message)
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
          at: Date.now(),
          plain: isEmptyTaken(extras) && isEmptyContext(context),
        },
      ])
      await stream.send(clientMsgId, text, extras.artifacts, {
        ...(context.selection ? { selection: context.selection } : {}),
        ...(context.run ? { runId: context.run.runId } : {}),
        ...(context.about ? { about: context.about.about } : {}),
        ...(copy ? { workingCopy: copy } : {}),
        ...(context.reply
          ? {
              replyTo: {
                turnId: context.reply.turnId,
                text: context.reply.text,
                ...(context.reply.own ? { own: true } : {}),
              },
            }
          : {}),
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
      fromCard?: boolean,
    ) => {
      const clientMsgId = reuse ?? (fromCard ? cardMsgId() : newClientMsgId())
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
          ...(context.reply
            ? { quote: context.reply.text }
            : context.selection
              ? { quote: quoteOf(context.selection) }
              : {}),
          ...(context.about ? { about: context.about.about } : {}),
        })
        setLine(clearSendLine)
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
    resendRef.current = resend
    restoreRef.current = restorePending
  })

  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      const id = live.current.chatId
      if (!id || event.key !== pendingKey(id)) return
      const stored = new Map(parsePending(event.newValue).map((s) => [s.id, s]))
      const stopped: string[] = []
      let settled = false
      for (const item of live.current.state.items) {
        const clientMsgId = item.kind === 'message' ? item.message.clientMsgId : undefined
        if (!clientMsgId || !stream.isQueued(clientMsgId)) continue
        const entry = stored.get(clientMsgId)
        if (entry && !entry.unsent) continue
        if (!stream.drop(clientMsgId)) continue
        if (entry) stopped.push(clientMsgId)
        else settled = true
      }
      if (stopped.length > 0) dispatch({ type: 'undelivered', clientMsgIds: stopped })
      if (settled) void handlers.current.reconcile(id)
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [stream])

  useEffect(() => {
    const queue = resumeQueue.current
    if (queue.size === 0) return
    for (const item of state.items) {
      const id = item.kind === 'message' ? item.message.clientMsgId : undefined
      if (!id || !queue.has(id)) continue
      queue.delete(id)
      resendRef.current(id)
    }
  }, [state])

  const sendFromCard = useCallback(
    (text: string) => send(text, EMPTY_TAKEN, EMPTY_CONTEXT, undefined, true),
    [send],
  )

  const resend = useCallback(
    (clientMsgId: string) => {
      const text = messageText(live.current.state, clientMsgId)
      const extras = submitExtras.current.get(clientMsgId) ?? EMPTY_TAKEN
      if (!text && extras.artifacts.length === 0) return ''
      const context = submitContext.current.get(clientMsgId) ?? EMPTY_CONTEXT
      dispatch({ type: 'resend', clientMsgId })
      setLine(clearSendLine)
      deliver(clientMsgId, text, extras, context).catch(() => {})
      live.current.onResubmitted(stripLines(text, extras.uploads), extras, context)
      return text
    },
    [deliver],
  )

  const askAgain = useCallback(
    (clientMsgId: string) => {
      const text = messageText(live.current.state, clientMsgId)
      const extras = submitExtras.current.get(clientMsgId) ?? EMPTY_TAKEN
      const context = submitContext.current.get(clientMsgId) ?? EMPTY_CONTEXT
      if (!text && extras.artifacts.length === 0) return
      submitExtras.current.delete(clientMsgId)
      submitContext.current.delete(clientMsgId)
      send(text, extras, context)
    },
    [send],
  )

  const discard = useCallback((clientMsgId: string) => {
    const id = live.current.chatId
    if (id) updatePending(id, (list) => list.filter((s) => s.id !== clientMsgId))
    submitExtras.current.delete(clientMsgId)
    submitContext.current.delete(clientMsgId)
    dispatch({ type: 'discard', clientMsgId })
  }, [])

  const stop = useCallback(() => stream.stop(), [stream])

  const reopenAfterPluginCheck = useCallback(
    (id: string, refusal: ChatNotice) => {
      for (const item of live.current.state.items)
        if (item.kind === 'notice' && item.notice.pluginsCheck)
          dispatch({ type: 'dropNotice', id: item.notice.id })
      const refused = refusal.resendId
      void stream.open(id).then(() => {
        if (refused) resend(refused)
      })
    },
    [stream, resend],
  )

  const pluginCheck = useMemo<PluginCheckActions>(
    () => ({
      continueWithoutPlugins: (refusal) => {
        const id = live.current.chatId
        if (!id) return
        client.continueWithoutPlugins(id).then(
          () => reopenAfterPluginCheck(id, refusal),
          () =>
            dispatch({
              type: 'notice',
              notice: {
                id: `note-${crypto.randomUUID()}`,
                tone: 'warn',
                text: PLUGIN_CHECK_FAILED_COPY,
              },
            }),
        )
      },
      retry: (refusal) => {
        const id = live.current.chatId
        if (id) reopenAfterPluginCheck(id, refusal)
      },
    }),
    [client, reopenAfterPluginCheck],
  )

  useEffect(() => {
    steering.current = null
    setSteeringPending(false)
  }, [chatId])

  const executingTurn = state.items.find(
    (item) =>
      item.kind === 'message' && item.message.role === 'assistant' && item.message.streaming,
  )
  const steeringTurnId =
    executingTurn?.kind === 'message' ? executingTurn.message.turnId : undefined
  const canSteer =
    steeringCapability.chatId === chatId &&
    steeringCapability.supported &&
    state.turnInFlight &&
    phase === 'open' &&
    !!steeringTurnId &&
    !state.readOnly
  const steer = useCallback(
    (text: string) => {
      const id = live.current.chatId
      if (!id || !canSteer || !steeringTurnId || steeringPending || !text.trim()) return false
      const clientMsgId = newClientMsgId()
      if (
        !stream.sendFrame({
          type: 'steer',
          turn_id: steeringTurnId,
          text,
          client_msg_id: clientMsgId,
        })
      ) {
        setLine({
          text: 'Connection lost. Wait for chat to reconnect, then try the update again.',
          tone: 'warn',
        })
        return false
      }
      steering.current = {
        chatId: id,
        id: clientMsgId,
        text,
        turnId: steeringTurnId,
        persisted: false,
      }
      setSteeringPending(true)
      setLine({ text: 'Update requested — waiting for the agent', tone: 'info' })
      dispatch({
        type: 'steer',
        clientMsgId,
        turnId: steeringTurnId,
        text,
        at: new Date().toISOString(),
      })
      return true
    },
    [canSteer, steeringTurnId, steeringPending, stream],
  )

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
        submitted: frame.type === 'approval_decision' ? frame.decision : 'allow',
      })
    },
    [stream],
  )

  const decide = useCallback(
    (requestId: string, decision: ApprovalChoice, change?: string) =>
      sendDecisionFrame(
        requestId,
        {
          type: 'approval_decision',
          request_id: requestId,
          decision,
          ...(decision === 'deny' && change ? { change } : {}),
        },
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

  const decideAdminChange = useCallback(
    (requestId: string, decision: 'run' | 'decline', digest: string) => {
      dispatch({ type: 'decisionSending', requestId, sending: true })
      void live.current.client.decideAdminChange(requestId, decision, digest).then(
        (outcome) =>
          dispatch({
            type: 'frame',
            frame: { type: 'admin_change_resolved', request_id: requestId, state: outcome.state },
            now: Date.now(),
            brand: live.current.brand,
          }),
        (error: unknown) => {
          dispatch({ type: 'decisionSending', requestId, sending: false })
          toast.error(ADMIN_CHANGE_REFUSED_COPY[errorStatus(error)] ?? ADMIN_CHANGE_FAILED_COPY, {
            timeout: 6000,
          })
        },
      )
    },
    [],
  )

  const clearOutsideContent = useCallback(async () => {
    const id = live.current.chatId
    if (!id) return
    try {
      const { client: current } = live.current
      const seenUpTo = latestFirstSeen(live.current.state.outsideContent.sources)
      const outcome = await current.clearOutsideContent(id, seenUpTo)
      const remaining = outcome.tainted ? await current.outsideContent(id) : null
      dispatch({
        type: 'frame',
        frame: remaining
          ? outsideContentFrame(remaining)
          : { type: 'outside_content', tainted: false, sources: [] },
        now: Date.now(),
        brand: live.current.brand,
      })
    } catch {
      toast.error(ADMIN_CHANGE_FAILED_COPY, { timeout: 6000 })
    }
  }, [])

  const prewarm = useCallback(() => {
    const id = live.current.chatId
    if (live.current.state.readOnly) return
    if (!id) {
      if (!live.current.conversationPrewarm || live.current.embeddedAgent || creating.current)
        return
      const agent = live.current.pickedAgent() ?? undefined
      const memoryOff = !agent && live.current.memoryOff()
      if (
        prepared.current &&
        (prepared.current.agent !== agent || prepared.current.memoryOff !== memoryOff)
      )
        releasePrepared()
      if (prepared.current) return
      const epoch = beginPreparation(null)
      const warm: PreparedSession = {
        agent,
        memoryOff,
        claimed: false,
        promise: live.current.client.create(agent, memoryOff),
        connection: null,
        timer: null,
      }
      prepared.current = warm
      warm.timer = setTimeout(() => {
        if (prepared.current === warm && !warm.claimed) releasePrepared()
      }, PREPARATION_TTL_MS)
      void warm.promise
        .then((row) => {
          if (prepared.current === warm && !warm.claimed) {
            preparationTarget.current = row.id
            warm.connection = stream.preconnect(row.id, row.ws_url)
            void warm.connection.runtimeReady.then(() => {
              if (epoch !== preparationEpoch.current) return
              setPreparationPending(false)
              if (preparationTimer.current !== null) clearTimeout(preparationTimer.current)
              preparationTimer.current = null
            })
            prewarmed.current.set(row.id, Date.now())
            return live.current.client.prepare(row.id).catch(() => {
              prewarmed.current.delete(row.id)
            })
          }
        })
        .catch(() => {
          if (prepared.current === warm) releasePrepared()
        })
      return
    }
    const last = prewarmed.current.get(id) ?? 0
    if (Date.now() - last < PREWARM_GAP_MS) return
    prewarmed.current.set(id, Date.now())
    if (live.current.conversationPrewarm) beginPreparation(id)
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
  }, [releasePrepared, stream, beginPreparation])

  useEffect(() => {
    if (conversationPrewarm && !embeddedAgent) prewarm()
    else releasePrepared()
  }, [conversationPrewarm, chatId, embeddedAgent, prewarm, releasePrepared])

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
    pluginCheck,
    localExchange,
    localReply,
    toolsNote: chatId ? (toolsNotes[chatId] ?? null) : null,
    loadOlder,
    send,
    sendFromCard,
    ensureChat,
    reconcile,
    currentChatId,
    resend,
    askAgain,
    discard,
    stop,
    canSteer,
    steeringPending,
    steer,
    prewarm,
    invalidatePreparation: releasePrepared,
    preparationPending,
    decide,
    answer,
    dismissQuestion,
    decideAdminChange,
    clearOutsideContent,
  }
}
