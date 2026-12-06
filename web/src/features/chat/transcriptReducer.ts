import type {
  AdminChangeDoneFrame,
  AdminChangeRequestFrame,
  AdminChangeResolvedFrame,
  ApprovalRequestFrame,
  AssistantMessageFrame,
  ContextClearedFrame,
  OutsideContentFrame,
  QuestionRequestFrame,
  ErrorFrame,
  JsonValue,
  ServerFrame,
  StoredToolCall,
  ToolCallFrame,
  ToolResultFrame,
} from '../../api/chatFrames'
import type { ChatAbout } from '../../patterns/askHandoff'
import {
  AGENT_ACCESS_COPY,
  canResumeError,
  chatErrorCopy,
  chatErrorDetail,
  chatErrorRetryable,
  isEngineMissing,
  chatErrorTone,
  isReadOnlyKind,
  pluginCheckDetail,
  PLUGINS_UNVERIFIABLE,
  PLUGINS_UNVERIFIABLE_NOTICE,
  CONTINUE_WITHOUT_PLUGINS,
  RESTARTING_NOTICE_ID,
  STALE_PROBLEM_COPY,
  updatedCopy,
} from './errorCopy'
import type {
  AdminChangeDecisionCard,
  AdminChangeDoneItem,
  AdminChangeOutcome,
  ApprovalCard,
  ApprovalDecision,
  ChatMessage,
  ChatNotice,
  ContextCleared,
  DecisionCard,
  QuestionSpec,
  HistoryMessage,
  MessagePart,
  ToolPart,
  ToolState,
  TranscriptItem,
  TranscriptState,
  ApprovalChoice,
} from './model'
import { artifactsFromHistory } from './artifactStrip'
import { emptyTranscript } from './model'
import { isFailedResult, sentToCard } from './toolText'
import { mergeSteering } from './steering'
import type { TurnRecord } from './turnStatus'

export type TranscriptAction =
  | { type: 'reset' }
  | { type: 'history'; messages: readonly HistoryMessage[]; brand: string }
  | { type: 'canonicalPosts'; messages: readonly HistoryMessage[] }
  | { type: 'turnStatus'; turns: readonly TurnRecord[] }
  | {
      type: 'send'
      clientMsgId: string
      text: string
      at: string
      reuse?: boolean
      artifacts?: readonly string[]
      quote?: string
      about?: ChatAbout
    }
  | { type: 'localExchange'; clientMsgId: string; text: string; reply: string; at: string }
  | { type: 'localReply'; id: string; text: string; at: string }
  | { type: 'steer'; clientMsgId: string; text: string; turnId: string; at: string }
  | { type: 'resend'; clientMsgId: string }
  | { type: 'serverBack' }
  | { type: 'discard'; clientMsgId: string }
  | { type: 'undelivered'; clientMsgIds: readonly string[] }
  | { type: 'frame'; frame: ServerFrame; now: number; brand: string }
  | { type: 'notice'; notice: ChatNotice }
  | { type: 'turn'; inFlight: boolean }
  | { type: 'connected'; inFlight: boolean }
  | { type: 'readOnly'; text: string }
  | { type: 'prepend'; messages: readonly HistoryMessage[]; brand: string }
  | { type: 'restoreUnsent'; submits: readonly { clientMsgId: string; text: string }[] }
  | { type: 'dropNotice'; id: string }
  | { type: 'newVersion'; brand: string; reload: () => void }
  | {
      type: 'decisionSending'
      requestId: string
      sending: boolean
      submitted?: ApprovalChoice
    }

type HistoryPart = NonNullable<HistoryMessage['parts']>[number]
type StoredPart = Exclude<HistoryPart, { type: 'context_cleared' } | { type: 'continued_from' }>
type FramePart = NonNullable<AssistantMessageFrame['parts']>[number]

const SENDER_LIMIT_NACK =
  /^(message_(too_long|empty)|daily_budget_exhausted|max_session_tokens_exhausted|rate_limit_exceeded)$/

const INTERRUPTED_TOOL_RESULT =
  'Tool interrupted before a completion result was received; effects may have occurred.'

const requestedStop = (row: HistoryMessage) =>
  row.role === 'assistant' &&
  row.tool_calls?.some((call) => call.interrupted === true && call.reason === 'stopped_by_user') ===
    true

const stoppedParts = (parts: readonly (HistoryPart | MessagePart)[]) =>
  !parts.some((part) => part.type === 'tool' && part.state === 'output-error') ||
  parts.some(
    (part) =>
      part.type === 'tool' &&
      part.state === 'output-error' &&
      part.result === INTERRUPTED_TOOL_RESULT,
  )

export const stopProofCandidates = (messages: readonly HistoryMessage[]) => {
  const answered = new Set(
    messages.filter((row) => row.role === 'assistant').map((row) => row.turn_id),
  )
  return [
    ...new Set(
      [...messages]
        .reverse()
        .flatMap((row) =>
          row.turn_id &&
          ((row.role === 'user' &&
            !answered.has(row.turn_id) &&
            !row.parts?.some((part) => part.type === 'text' && part.steering)) ||
            (requestedStop(row) && stoppedParts(historyToMessage(row)?.parts ?? [])))
            ? [row.turn_id]
            : [],
        ),
    ),
  ]
}

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const toolState = (
  state: string,
  isError: boolean | null | undefined,
  result: JsonValue | undefined,
): ToolState =>
  state !== 'input-available' && sentToCard(result)
    ? 'output-available'
    : state === 'output-error' || (result !== undefined && isFailedResult(isError, result))
      ? 'output-error'
      : state === 'output-available'
        ? 'output-available'
        : 'input-available'

const APPROVAL_DECISIONS: readonly ApprovalDecision[] = [
  'allow',
  'allow_session',
  'deny',
  'timeout',
  'cancelled',
  'unattended',
  'superseded',
]

const asApproval = (value: string | null | undefined): ApprovalDecision | undefined =>
  APPROVAL_DECISIONS.find((d) => d === value)

const fromStoredPart = (part: StoredPart | FramePart): MessagePart =>
  part.type === 'text'
    ? { type: 'text', text: part.text }
    : {
        type: 'tool',
        tool: part.tool,
        tool_use_id: part.tool_use_id,
        state: toolState(part.state, part.is_error, part.result),
        args: part.args ?? {},
        result: part.result,
        approval: asApproval(part.approval),
        ...(part.approval_action ? { approvalAction: part.approval_action } : {}),
      }

const fromStoredCall = (call: StoredToolCall, key: string): ToolPart => ({
  type: 'tool',
  tool: call.tool ?? 'tool',
  tool_use_id: key,
  state: call.interrupted ? 'output-error' : 'output-available',
  args: isRecord(call.args) ? call.args : {},
})

const producerRunId = (row: HistoryMessage): string | undefined => {
  if (row.role !== 'assistant') return undefined
  const producer = /^agent_post:run:([A-Za-z0-9_-]+):[^:]+$/.exec(row.client_msg_id ?? '')
  if (row.client_msg_id !== null && row.client_msg_id !== undefined && !producer) return undefined
  for (const part of row.parts ?? []) {
    if (part.type !== 'text') continue
    const background = 'background_run_result' in part
    if (
      background &&
      producer &&
      row.client_msg_id !== `agent_post:run:${producer[1]}:background-result-v1`
    )
      continue
    const marker = background ? part.background_run_result : part.scheduled_run_result
    if (
      marker !== null &&
      typeof marker === 'object' &&
      !Array.isArray(marker) &&
      'v' in marker &&
      marker.v === 1 &&
      'run_id' in marker &&
      typeof marker.run_id === 'string' &&
      /^run_[A-Za-z0-9_-]+$/.test(marker.run_id) &&
      (!producer || marker.run_id === producer[1])
    )
      return marker.run_id
  }
  return undefined
}

export const historyToMessage = (row: HistoryMessage): ChatMessage | null => {
  if (row.role !== 'user' && row.role !== 'assistant') return null
  const stored =
    row.parts?.flatMap((part) =>
      part.type === 'context_cleared' || part.type === 'continued_from'
        ? []
        : [fromStoredPart(part)],
    ) ?? []
  const calls =
    stored.length === 0
      ? (row.tool_calls ?? []).flatMap((c, i) =>
          c.tool ? [fromStoredCall(c, `${row.id}-${i}`)] : [],
        )
      : []
  const text: MessagePart[] =
    stored.length === 0 && row.content ? [{ type: 'text', text: row.content }] : []
  return {
    id: row.id,
    persistedId: row.id,
    role: row.role,
    parts: [...calls, ...text, ...stored],
    createdAt: row.created_at ?? undefined,
    senderEmail: row.sender_email ?? undefined,
    senderAgent: row.sender_agent ?? undefined,
    clientMsgId: row.client_msg_id ?? undefined,
    producerRunId: producerRunId(row),
    steering:
      row.role === 'user'
        ? row.parts?.flatMap((part) =>
            part.type === 'text' && part.steering ? [part.steering] : [],
          )[0]
        : undefined,
    turnId: row.turn_id ?? undefined,
    ...(requestedStop(row) ? { stopRequested: true } : {}),
    agentQuestion: row.role === 'assistant' ? (row.agent_question ?? undefined) : undefined,
    files: row.role === 'assistant' && row.files?.length ? row.files : undefined,
    sources: row.role === 'assistant' ? (row.sources ?? undefined) : undefined,
    standing:
      row.role === 'user'
        ? (row.standing_instruction_events ?? []).map((e) => ({
            instructionId: e.instruction_id,
            revisionId: e.revision_id,
            action: e.action,
            text: e.text,
            undone: e.undone,
            undoable: e.undoable,
          }))
        : undefined,
  }
}

const textField = (marker: Record<string, unknown>, key: string) => {
  const value = marker[key]
  return typeof value === 'string' ? value : ''
}

const interruptionNotice = (row: HistoryMessage, brand: string): ChatNotice | null => {
  const marker = (row.tool_calls ?? []).find((c) => c.interrupted === true)
  if (!marker) return null
  const reason = marker.reason ?? ''
  const id = `interrupted-${row.id}`
  if (reason === 'turn_failed') {
    const kind = textField(marker, 'error_kind')
    const message = textField(marker, 'error_message')
    const text = chatErrorCopy(brand, message, kind)
    return {
      id,
      tone: chatErrorTone(message, kind),
      text,
      details: chatErrorDetail(message, kind, text) || undefined,
      retry: chatErrorRetryable(kind) && !isEngineMissing(message, kind),
      ...(isEngineMissing(message, kind) ? { cause: 'engine' as const } : {}),
      ...(kind === AWAITING_IMPORT ? { cause: 'awaiting_import' as const } : {}),
    }
  }
  const text =
    reason === 'human_input_timeout'
      ? chatErrorCopy(brand, row.content ?? '', 'human_input_timeout')
      : reason === 'turn_paused'
        ? chatErrorCopy(brand, '', 'turn_paused')
        : reason === 'subprocess_crashed'
          ? 'The sandbox stopped at this point. Everything above is what ran before it stopped.'
          : reason === 'server_restarting'
            ? 'The server restarted at this point. Everything above is what ran before it restarted.'
            : (row.content ?? '').trim()
              ? 'This answer was interrupted before it finished.'
              : `This answer was interrupted before ${brand} wrote anything — ask again to retry.`
  const reask = reason !== 'human_input_timeout' && reason !== 'turn_paused'
  return { id, tone: 'warn', text, ...(reask ? { reask } : {}) }
}

const noticeItem = (notice: ChatNotice): TranscriptItem => ({ kind: 'notice', notice })

const AWAITING_IMPORT = 'session_awaiting_import'

// Without a chat engine the server cannot hand a conversation over, and reports
// that as "awaiting import". The engine notice is the real cause, so it wins.
const isEngineNotice = (item: TranscriptItem) =>
  item.kind === 'notice' && item.notice.cause === 'engine'

const isAwaitingImportNotice = (item: TranscriptItem) =>
  item.kind === 'notice' && item.notice.cause === 'awaiting_import'

const isClearedRow = (row: HistoryMessage) =>
  row.role === 'system' && (row.parts ?? []).some((part) => part.type === 'context_cleared')

const clearedItem = (cleared: ContextCleared): TranscriptItem => ({ kind: 'cleared', cleared })

const continuedItem = (row: HistoryMessage): TranscriptItem | null => {
  if (row.role !== 'system') return null
  const part = (row.parts ?? []).find((p) => p.type === 'continued_from')
  if (!part || part.type !== 'continued_from') return null
  return {
    kind: 'continued',
    continued: {
      id: row.id,
      sourceSessionId: part.source_session_id,
      sourceMessageId: part.source_message_id,
      sourceTitle: part.source_title,
      at: part.at,
    },
  }
}

const clearReason = (row: HistoryMessage) =>
  (row.parts ?? []).some(
    (part) => part.type === 'context_cleared' && part.reason === 'length_limit',
  )
    ? ('length_limit' as const)
    : undefined

const historyItems = (row: HistoryMessage, brand: string): TranscriptItem[] => {
  const continued = continuedItem(row)
  if (continued) return [continued]
  if (isClearedRow(row)) {
    const reason = clearReason(row)
    return [
      clearedItem({
        id: row.id,
        createdAt: row.created_at ?? undefined,
        clientMsgId: row.client_msg_id ?? undefined,
        ...(reason ? { reason } : {}),
      }),
    ]
  }
  const message = historyToMessage(row)
  const note = row.role === 'assistant' ? interruptionNotice(row, brand) : null
  const contentIsFallback = (row.parts ?? []).length === 0
  const shown =
    message && note && contentIsFallback
      ? { ...message, parts: message.parts.filter((p) => p.type === 'tool') }
      : message
  return [
    ...(shown && (shown.parts.length > 0 || shown.stopRequested)
      ? [messageItem(note?.retry ? { ...shown, status: 'failed' } : shown)]
      : []),
    ...(note ? [noticeItem(note)] : []),
  ]
}

const messageItem = (message: ChatMessage): TranscriptItem => ({ kind: 'message', message })

const isCancelMarker = (row: HistoryMessage): boolean =>
  row.role === 'assistant' && (row.tool_calls ?? []).some((c) => c.cancelled === true)

const stoppedNotice = (row: HistoryMessage): TranscriptItem =>
  noticeItem({ id: `stopped-${row.id}`, tone: 'info', text: 'This answer was stopped.' })

const splitHistoryRows = (
  rows: readonly HistoryMessage[],
  brand: string,
  holdTrailing: boolean,
): { items: TranscriptItem[]; held: TranscriptItem | null } => {
  const items: TranscriptItem[] = []
  let pending: TranscriptItem | null = null
  const flush = () => {
    if (pending) items.push(pending)
    pending = null
  }
  for (const row of rows) {
    if (isCancelMarker(row)) {
      flush()
      pending = stoppedNotice(row)
      continue
    }
    if (pending && row.role === 'user') flush()
    items.push(...historyItems(row, brand))
    if (pending && row.role === 'assistant' && ((row.content ?? '').trim() || row.parts?.length)) {
      flush()
    }
  }
  const held = holdTrailing ? pending : null
  if (!held) flush()
  return { items, held }
}

const historyRowItems = (rows: readonly HistoryMessage[], brand: string): TranscriptItem[] =>
  splitHistoryRows(rows, brand, false).items

const placeHeldNotice = (
  items: readonly TranscriptItem[],
  held: TranscriptItem | null,
): TranscriptItem[] => {
  if (!held) return [...items]
  const answer = items.findIndex(
    (i) =>
      i.kind === 'message' &&
      i.message.role === 'assistant' &&
      i.message.persistedId !== undefined &&
      i.message.parts.length > 0,
  )
  const user = items.findIndex((i) => i.kind === 'message' && i.message.role === 'user')
  const at =
    answer === -1
      ? user === -1
        ? items.length
        : user
      : user !== -1 && user < answer
        ? user
        : answer + 1
  return [...items.slice(0, at), held, ...items.slice(at)]
}

const openAssistantIndex = (items: readonly TranscriptItem[]): number => {
  const last = items.length - 1
  const item = items[last]
  return item?.kind === 'message' && item.message.role === 'assistant' && item.message.streaming
    ? last
    : -1
}

const withOpenAssistant = (
  state: TranscriptState,
  seed: { id: string; turnId?: string; createdAt: string },
  change: (message: ChatMessage) => ChatMessage,
): TranscriptItem[] => {
  const index = openAssistantIndex(state.items)
  if (index === -1) {
    const fresh: ChatMessage = {
      id: seed.id,
      role: 'assistant',
      parts: [],
      streaming: true,
      arrivedLive: true,
      turnId: seed.turnId,
      createdAt: seed.createdAt,
    }
    return [...state.items, messageItem(change(fresh))]
  }
  return state.items.map((item, i) =>
    i === index && item.kind === 'message' ? messageItem(change(item.message)) : item,
  )
}

const mapMessages = (
  items: readonly TranscriptItem[],
  match: (message: ChatMessage) => boolean,
  change: (message: ChatMessage) => ChatMessage | null,
): TranscriptItem[] =>
  items.flatMap((item) => {
    if (item.kind !== 'message' || !match(item.message)) return [item]
    const next = change(item.message)
    return next ? [messageItem(next)] : []
  })

const hasMessage = (items: readonly TranscriptItem[], clientMsgId: string) =>
  items.some(
    (item) =>
      item.kind === 'message' &&
      item.message.role === 'user' &&
      item.message.clientMsgId === clientMsgId,
  )

const dropOpenAssistant = (items: readonly TranscriptItem[]): TranscriptItem[] =>
  items.filter(
    (i) =>
      !(i.kind === 'message' && i.message.role === 'assistant' && i.message.streaming === true),
  )

const waitingIn = (turnIds: ReadonlySet<string>) => (m: ChatMessage) =>
  m.waiting === true && m.turnId !== undefined && turnIds.has(m.turnId)

const takeWaiting = (items: readonly TranscriptItem[], turnIds: ReadonlySet<string>) =>
  mapMessages(items, waitingIn(turnIds), (m) => ({ ...m, waiting: false }))

const withoutText = (m: ChatMessage): ChatMessage | null => {
  const parts = m.parts.filter((part) => part.type !== 'text')
  return parts.length > 0 ? { ...m, parts } : null
}

const restartsFor = (turnIds: ReadonlySet<string>) => (m: ChatMessage) =>
  m.role === 'assistant' &&
  m.streaming === true &&
  !(m.turnId !== undefined && turnIds.has(m.turnId))

const restartOpenAnswer = (items: readonly TranscriptItem[], turnIds: ReadonlySet<string>) =>
  mapMessages(items, restartsFor(turnIds), withoutText)

const openAnswerLast = (
  items: readonly TranscriptItem[],
  turnIds: ReadonlySet<string>,
): TranscriptItem[] => {
  const index = items
    .map((item) => item.kind === 'message' && restartsFor(turnIds)(item.message))
    .lastIndexOf(true)
  const open = items[index]
  if (index === -1 || index === items.length - 1 || !open) return [...items]
  return [...items.slice(0, index), ...items.slice(index + 1), open]
}

const onFollowUpTaken = (state: TranscriptState, turnIds: readonly string[]): TranscriptState => {
  const taken = new Set(turnIds)
  const items = openAnswerLast(takeWaiting(restartOpenAnswer(state.items, taken), taken), taken)
  const changed =
    items.length !== state.items.length || items.some((item, i) => item !== state.items[i])
  return changed ? { ...state, items } : state
}

const hasOpenDecision = (state: TranscriptState) =>
  Object.values(state.decisions).some((c) => c.decision === null)

const closeOpenAssistant = (items: readonly TranscriptItem[]): TranscriptItem[] =>
  mapMessages(
    items,
    (m) => m.role === 'assistant' && m.streaming === true,
    (m) => ({ ...m, streaming: false }),
  )

const appendText = (parts: readonly MessagePart[], text: string): MessagePart[] => {
  const last = parts[parts.length - 1]
  if (last?.type === 'text')
    return [...parts.slice(0, -1), { type: 'text', text: last.text + text }]
  return [...parts, { type: 'text', text }]
}

const liveId = (state: TranscriptState, frame: { id?: string | null; turn_id?: string | null }) =>
  `live-${frame.turn_id ?? frame.id ?? state.items.length}`

const seedFor = (
  state: TranscriptState,
  frame: { id?: string | null; turn_id?: string | null },
  now: number,
) => ({
  id: liveId(state, frame),
  turnId: frame.turn_id ?? undefined,
  createdAt: new Date(now).toISOString(),
})

const onToolCall = (state: TranscriptState, frame: ToolCallFrame, now: number) => {
  const id = frame.tool_use_id ?? `${frame.tool}-${frame.seq ?? now}`
  return withOpenAssistant(state, seedFor(state, frame, now), (message) =>
    message.parts.some((p) => p.type === 'tool' && p.tool_use_id === id)
      ? message
      : {
          ...message,
          parts: [
            ...message.parts,
            {
              type: 'tool',
              tool: frame.tool,
              tool_use_id: id,
              state: 'input-available',
              args: frame.args,
              approval: asApproval(frame.approval),
              startedAt: now,
            },
          ],
        },
  )
}

const settleTool = (part: ToolPart, frame: ToolResultFrame, now: number): ToolPart => ({
  ...part,
  state: isFailedResult(frame.is_error, frame.result) ? 'output-error' : 'output-available',
  result: frame.result,
  endedAt: now,
})

const onToolResult = (state: TranscriptState, frame: ToolResultFrame, now: number) => {
  const id = frame.tool_use_id
  if (!id) return state.items
  return mapMessages(
    state.items,
    (m) => m.streaming === true && m.parts.some((p) => p.type === 'tool' && p.tool_use_id === id),
    (m) => ({
      ...m,
      parts: m.parts.map((p) =>
        p.type === 'tool' && p.tool_use_id === id ? settleTool(p, frame, now) : p,
      ),
    }),
  )
}

const withToolApproval = (
  items: readonly TranscriptItem[],
  toolUseId: string | undefined,
  approval: ToolPart['approval'],
) =>
  toolUseId
    ? mapMessages(
        items,
        (m) => m.parts.some((p) => p.type === 'tool' && p.tool_use_id === toolUseId),
        (m) => ({
          ...m,
          parts: m.parts.map((p) =>
            p.type === 'tool' && p.tool_use_id === toolUseId ? { ...p, approval } : p,
          ),
        }),
      )
    : [...items]

const insertDecision = (parts: readonly MessagePart[], requestId: string, toolUseId?: string) => {
  const at = toolUseId
    ? parts.findIndex((p) => p.type === 'tool' && p.tool_use_id === toolUseId)
    : -1
  const part: MessagePart = { type: 'decision', requestId }
  return at === -1 ? [...parts, part] : [...parts.slice(0, at + 1), part, ...parts.slice(at + 1)]
}

const decisionHost = (state: TranscriptState, toolUseId: string | undefined) =>
  toolUseId
    ? state.items.findIndex(
        (i) =>
          i.kind === 'message' &&
          i.message.parts.some((p) => p.type === 'tool' && p.tool_use_id === toolUseId),
      )
    : -1

const addDecision = (
  state: TranscriptState,
  card: DecisionCard,
  frame: { id?: string | null; turn_id?: string | null; parked?: boolean | null },
  now: number,
): TranscriptState => {
  if (state.decisions[card.requestId]) return state
  const toolUseId = card.kind === 'approval' ? card.toolUseId : undefined
  const host = decisionHost(state, toolUseId)
  const placed =
    host === -1
      ? withOpenAssistant(state, seedFor(state, frame, now), (m) => ({
          ...m,
          parts: insertDecision(m.parts, card.requestId),
        }))
      : state.items.map((item, i) =>
          i === host && item.kind === 'message'
            ? messageItem({
                ...item.message,
                parts: insertDecision(item.message.parts, card.requestId, toolUseId),
              })
            : item,
        )
  return {
    ...state,
    turnInFlight: frame.parked === true && host !== -1 ? state.turnInFlight : true,
    activity: null,
    decisions: { ...state.decisions, [card.requestId]: card },
    activeTurnId: frame.turn_id ?? state.activeTurnId,
    items: card.kind === 'approval' ? withToolApproval(placed, toolUseId, 'waiting') : placed,
  }
}

export const approvalCard = (frame: ApprovalRequestFrame): ApprovalCard => ({
  kind: 'approval',
  requestId: frame.request_id,
  tool: frame.tool === 'tool' ? '' : frame.tool,
  command: frame.command,
  commandCut: frame.command_cut === true,
  plan: frame.plan ?? '',
  preview: frame.preview ?? undefined,
  toolUseId: frame.tool_use_id ?? frame.request_id,
  decision: null,
  sending: false,
  sessionAllowed: frame.allow_session !== false && !frame.plan,
  alwaysAsks: frame.always_asks === true,
  durable: frame.durable === true,
})

const asText = (value: unknown): string => (typeof value === 'string' ? value : '')

const asCount = (value: unknown): number => (typeof value === 'number' ? value : 0)

export const adminChangeCard = (frame: AdminChangeRequestFrame): AdminChangeDecisionCard => {
  const preview: Record<string, unknown> = frame.preview ?? {}
  const why = Array.isArray(preview.why) ? preview.why.filter((l) => typeof l === 'string') : []
  const query = Array.isArray(preview.query)
    ? preview.query.flatMap((pair): string[][] =>
        Array.isArray(pair) ? [pair.map((part) => asText(part))] : [],
      )
    : []
  return {
    kind: 'admin_change',
    requestId: frame.request_id,
    digest: frame.digest ?? asText(preview.digest),
    expiresAt: frame.expires_at ?? (asText(preview.expires_at) || undefined),
    summary: asText(preview.summary),
    category: asText(preview.category_label) || asText(preview.category),
    askReason: why,
    authority: asText(preview.authority),
    askedBy: asText(preview.asked_by),
    method: asText(preview.method),
    path: asText(preview.path),
    query,
    body: typeof preview.body === 'string' ? preview.body : null,
    bodyFields: asCount(preview.body_fields),
    hiddenFields: asCount(preview.hidden_fields),
    bodyTruncated: preview.body_truncated === true,
    identicalRanAt: asText(preview.identical_ran_at) || undefined,
    decision: null,
    sending: false,
  }
}

const ADMIN_OUTCOMES: ReadonlySet<string> = new Set([
  'approved',
  'executed',
  'failed',
  'declined',
  'expired',
])

const asAdminOutcome = (value: string): AdminChangeOutcome | null =>
  ADMIN_OUTCOMES.has(value) ? (value as AdminChangeOutcome) : null

const turnHost = (items: readonly TranscriptItem[], turnId: string | null | undefined): number => {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const item = items[i]
    if (
      item?.kind === 'message' &&
      item.message.role === 'assistant' &&
      item.message.turnId === turnId
    )
      return i
  }
  return -1
}

const addAdminChangeCard = (
  state: TranscriptState,
  card: AdminChangeDecisionCard,
  frame: AdminChangeRequestFrame,
  now: number,
): TranscriptState => {
  if (state.decisions[card.requestId]) return state
  const part: MessagePart = { type: 'decision', requestId: card.requestId }
  const open = openAssistantIndex(state.items)
  const byTurn = frame.turn_id ? turnHost(state.items, frame.turn_id) : -1
  const host = open !== -1 ? open : byTurn !== -1 ? byTurn : lastAnswerIndex(state.items)
  const items =
    host === -1
      ? [
          ...state.items,
          messageItem({
            id: `admin-change-${card.requestId}`,
            role: 'assistant',
            parts: [part],
            turnId: frame.turn_id ?? undefined,
            createdAt: new Date(now).toISOString(),
          }),
        ]
      : state.items.map((item, i) =>
          i === host && item.kind === 'message'
            ? messageItem({ ...item.message, parts: [...item.message.parts, part] })
            : item,
        )
  return { ...state, items, decisions: { ...state.decisions, [card.requestId]: card } }
}

const settleAdminChange = (
  state: TranscriptState,
  frame: AdminChangeResolvedFrame,
): TranscriptState => {
  const outcome = asAdminOutcome(frame.state)
  if (!outcome) return state
  return settleDecision(state, frame.request_id, (card) =>
    card.kind === 'admin_change'
      ? {
          ...card,
          decision: outcome,
          resultStatus: frame.result_status ?? undefined,
          stateReason: frame.state_reason ?? undefined,
          sending: false,
        }
      : card,
  )
}

const placeAdminDone = (
  items: readonly TranscriptItem[],
  done: AdminChangeDoneItem,
): TranscriptItem[] => {
  if (items.some((i) => i.kind === 'admin_change_done' && i.requestId === done.requestId))
    return [...items]
  const open = openAssistantIndex(items)
  if (open !== -1) return [...items.slice(0, open), done, ...items.slice(open)]
  const host = done.turnId ? turnHost(items, done.turnId) : -1
  return host === -1
    ? [...items, done]
    : [...items.slice(0, host + 1), done, ...items.slice(host + 1)]
}

const addAdminDone = (state: TranscriptState, frame: AdminChangeDoneFrame): TranscriptState => ({
  ...state,
  items: placeAdminDone(state.items, {
    kind: 'admin_change_done',
    requestId: frame.request_id,
    summary: frame.summary ?? '',
    status: frame.status ?? null,
    failed: frame.failed === true,
    turnId: frame.turn_id ?? undefined,
  }),
})

const keepAdminDone = (
  previous: readonly TranscriptItem[],
  items: TranscriptItem[],
): TranscriptItem[] =>
  previous.reduce<TranscriptItem[]>(
    (out, item) => (item.kind === 'admin_change_done' ? placeAdminDone(out, item) : out),
    items,
  )

interface StoredAdminChange {
  request_id: string
  state: string
  state_reason?: string | null
  category?: string | null
  policy?: string | null
  expires_at?: string | null
  digest?: string | null
  preview?: Record<string, unknown> | null
  turn_id?: string | null
  created_at?: string | null
  result_status?: number | null
}

export const adminChangeFrames = (rows: readonly StoredAdminChange[]): ServerFrame[] =>
  [...rows]
    .sort((a, b) => (a.created_at ?? '').localeCompare(b.created_at ?? ''))
    .flatMap((row): ServerFrame[] => {
      if (row.policy === 'allow') {
        return [
          {
            type: 'admin_change_done',
            request_id: row.request_id,
            summary: asText(row.preview?.summary),
            category: row.category,
            status: row.result_status,
            failed: row.state === 'failed',
            turn_id: row.turn_id,
          },
        ]
      }
      const request: ServerFrame = {
        type: 'admin_change_request',
        request_id: row.request_id,
        digest: row.digest,
        expires_at: row.expires_at,
        preview: row.preview,
        turn_id: row.turn_id,
      }
      return row.state === 'pending'
        ? [request]
        : [
            request,
            {
              type: 'admin_change_resolved',
              request_id: row.request_id,
              state: row.state,
              result_status: row.result_status,
              state_reason: row.state_reason,
              turn_id: row.turn_id,
            },
          ]
    })

export const outsideContentFrame = (stored: {
  tainted: boolean
  sources: readonly { kind: string; label: string; first_seen_at?: string | null }[]
}): ServerFrame => ({
  type: 'outside_content',
  tainted: stored.tainted,
  sources: stored.sources.map((s) => ({
    source_kind: s.kind,
    source_label: s.label,
    first_seen_at: s.first_seen_at ?? null,
  })),
})

const onOutsideContent = (state: TranscriptState, frame: OutsideContentFrame): TranscriptState => ({
  ...state,
  outsideContent: {
    tainted: frame.tainted,
    sources: (frame.sources ?? []).flatMap((source) => {
      const kind = asText(source.source_kind)
      const label = asText(source.source_label)
      return kind || label
        ? [{ kind, label, firstSeenAt: asText(source.first_seen_at) || undefined }]
        : []
    }),
  },
})

export const questionSpecs = (frame: QuestionRequestFrame): QuestionSpec[] =>
  frame.questions.flatMap((q) =>
    q.question
      ? [
          {
            question: q.question,
            header: q.header ?? undefined,
            multiSelect: q.multiSelect === true,
            options: (q.options ?? []).flatMap((o) =>
              o.label
                ? [
                    {
                      label: o.label,
                      description: o.description ?? undefined,
                      preview: typeof o.preview === 'string' && o.preview ? o.preview : undefined,
                    },
                  ]
                : [],
            ),
          },
        ]
      : [],
  )

const settleDecision = (
  state: TranscriptState,
  requestId: string,
  change: (card: DecisionCard) => DecisionCard,
): TranscriptState => {
  const card = state.decisions[requestId]
  return card ? { ...state, decisions: { ...state.decisions, [requestId]: change(card) } } : state
}

const cancelOpenDecisions = (state: TranscriptState): TranscriptState => {
  const open = Object.values(state.decisions).filter(
    (c) =>
      c.kind !== 'admin_change' && c.decision === null && !(c.kind === 'approval' && c.durable),
  )
  if (open.length === 0) return state
  const decisions = { ...state.decisions }
  let items = state.items
  for (const card of open) {
    if (card.kind === 'admin_change') continue
    decisions[card.requestId] = { ...card, decision: 'cancelled', sending: false }
    if (card.kind === 'approval') items = withToolApproval(items, card.toolUseId, 'cancelled')
  }
  return { ...state, decisions, items }
}

const keepDecisions = (fresh: MessagePart[], live: readonly MessagePart[]): MessagePart[] =>
  live.reduce<MessagePart[]>((out, part, index) => {
    if (part.type !== 'decision') return out
    if (out.some((p) => p.type === 'decision' && p.requestId === part.requestId)) return out
    const anchor = live
      .slice(0, index)
      .reverse()
      .find((p) => p.type === 'tool')
    return insertDecision(
      out,
      part.requestId,
      anchor?.type === 'tool' ? anchor.tool_use_id : undefined,
    )
  }, fresh)

const keepTiming = (fresh: MessagePart, live: readonly MessagePart[]): MessagePart => {
  if (fresh.type !== 'tool') return fresh
  const match = live.find((p) => p.type === 'tool' && p.tool_use_id === fresh.tool_use_id)
  return match?.type === 'tool'
    ? {
        ...fresh,
        startedAt: match.startedAt,
        endedAt: match.endedAt,
        approval: fresh.approval ?? match.approval,
      }
    : fresh
}

const lastAnswerIndex = (items: readonly TranscriptItem[]): number => {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const item = items[i]
    if (item?.kind !== 'message') continue
    return item.message.role === 'assistant' ? i : -1
  }
  return -1
}

const finalise = (message: ChatMessage, frame: AssistantMessageFrame): ChatMessage => {
  const stored = frame.parts?.map(fromStoredPart) ?? []
  const hasText = message.parts.some((p) => p.type === 'text' && p.text.trim() !== '')
  const parts =
    stored.length > 0
      ? keepDecisions(
          stored.map((p) => keepTiming(p, message.parts)),
          message.parts,
        )
      : hasText || !frame.content
        ? message.parts
        : appendText(message.parts, frame.content)
  return {
    ...message,
    parts,
    streaming: false,
    turnId: frame.turn_id ?? message.turnId,
    ...(message.stopRequested || frame.interrupted_reason === 'stopped_by_user'
      ? { stopRequested: true }
      : {}),
    senderEmail: frame.sender_email ?? message.senderEmail,
    sources: frame.sources ?? message.sources,
  }
}

const silentAnswer = (items: readonly TranscriptItem[], frame: AssistantMessageFrame): boolean => {
  if (
    frame.content.trim() ||
    frame.parts?.length ||
    frame.tool_calls?.length ||
    frame.interrupted_reason ||
    frame.interrupted_message
  )
    return false
  const open = items[openAssistantIndex(items)]
  return open === undefined || (open.kind === 'message' && open.message.parts.length === 0)
}

const onAssistantMessage = (state: TranscriptState, frame: AssistantMessageFrame, now: number) => {
  if (openAssistantIndex(state.items) === -1) {
    const index = lastAnswerIndex(state.items)
    const item = state.items[index]
    const sameTurn =
      item?.kind === 'message' &&
      (!frame.turn_id || !item.message.turnId || item.message.turnId === frame.turn_id)
    if (sameTurn) {
      return state.items.map((it, i) =>
        i === index && it.kind === 'message' ? messageItem(finalise(it.message, frame)) : it,
      )
    }
  }
  return withOpenAssistant(state, seedFor(state, frame, now), (message) => finalise(message, frame))
}

const notice = (state: TranscriptState, value: ChatNotice): TranscriptItem[] => [
  ...closeOpenAssistant(state.items),
  { kind: 'notice', notice: value },
]

const endTurn = (state: TranscriptState, items: TranscriptItem[]): TranscriptState => ({
  ...state,
  items: mapMessages(
    items,
    (message) => message.steering?.status === 'requested',
    (message) => ({
      ...message,
      status: undefined,
      steering: message.steering ? { ...message.steering, status: 'unconfirmed' } : undefined,
    }),
  ),
  turnInFlight: (state.queuedTurnIds?.length ?? 0) > 0,
  activeTurnId: undefined,
  activity: state.queuedTurnIds?.length ? { kind: 'starting', tool: null } : null,
})

const setDelivery = (
  items: readonly TranscriptItem[],
  clientMsgId: string | null | undefined,
  status: ChatMessage['status'],
  messageId?: string | null,
  turnId?: string | null,
) =>
  clientMsgId
    ? mapMessages(
        items,
        (m) => m.role === 'user' && m.clientMsgId === clientMsgId,
        (m) => ({
          ...m,
          status,
          persistedId: messageId ?? m.persistedId,
          turnId: turnId ?? m.turnId,
        }),
      )
    : [...items]

const knownMessage = (items: readonly TranscriptItem[], id: string | null | undefined) =>
  !!id &&
  items.some((i) =>
    i.kind === 'cleared'
      ? i.cleared.id === id
      : i.kind === 'message' && (i.message.persistedId === id || i.message.id === id),
  )

const onContextCleared = (state: TranscriptState, frame: ContextClearedFrame): TranscriptState => {
  const id = frame.message_id ?? frame.id ?? `cleared-${state.items.length}`
  if (frame.reason) {
    if (knownMessage(state.items, id)) return state
    const divider = clearedItem({
      id,
      createdAt: frame.created_at ?? undefined,
      reason: frame.reason,
    })
    const sending = state.items.findIndex(
      (item) =>
        item.kind === 'message' && item.message.role === 'user' && !item.message.persistedId,
    )
    const items =
      sending === -1
        ? [...state.items, divider]
        : [...state.items.slice(0, sending), divider, ...state.items.slice(sending)]
    return { ...state, items }
  }
  const items = mapMessages(
    state.items,
    (m) =>
      m.role === 'user' &&
      ((!!frame.client_msg_id && m.clientMsgId === frame.client_msg_id) || m.persistedId === id),
    () => null,
  )
  if (knownMessage(items, id))
    return items.length === state.items.length ? state : { ...state, items }
  return endTurn(state, [
    ...closeOpenAssistant(items),
    clearedItem({
      id,
      createdAt: frame.created_at ?? undefined,
      clientMsgId: frame.client_msg_id ?? undefined,
    }),
  ])
}

const answeredTurn = (items: readonly TranscriptItem[], turnId: string | null | undefined) =>
  !!turnId &&
  items.some(
    (i) =>
      i.kind === 'message' &&
      i.message.role === 'assistant' &&
      i.message.turnId === turnId &&
      i.message.persistedId !== undefined,
  )

const onError = (state: TranscriptState, frame: ErrorFrame, now: number, brand: string) => {
  const kind = frame.kind
  if (kind === 'context_clear_refused') {
    const items = frame.client_msg_id
      ? mapMessages(
          state.items,
          (m) => m.role === 'user' && m.clientMsgId === frame.client_msg_id,
          () => null,
        )
      : [...state.items]
    const refused = [
      ...items,
      noticeItem({
        id: `notice-${frame.id ?? frame.seq ?? now}`,
        tone: 'info',
        text: chatErrorCopy(brand, frame.message ?? '', kind),
      }),
    ]
    return frame.reason === 'turn_running' ? { ...state, items: refused } : endTurn(state, refused)
  }
  if (kind === 'agent_access') {
    const delivered =
      frame.client_msg_id && frame.persisted === false
        ? setDelivery(state.items, frame.client_msg_id, 'failed')
        : [...state.items]
    return endTurn(
      state,
      notice(
        { ...state, items: delivered },
        { id: `notice-${frame.id ?? frame.seq ?? now}`, tone: 'warn', text: AGENT_ACCESS_COPY },
      ),
    )
  }
  if (kind === 'companion_access') {
    return {
      ...endTurn(state, closeOpenAssistant(state.items)),
      companionClosed: frame.reason ?? '',
    }
  }
  if (isIdleCrash(state, kind))
    return { ...state, items: withoutRestartNotice(state.items), heldRestartNotice: undefined }
  if (kind === 'server_restarting' && !answerUnderway(state))
    return { ...state, heldRestartNotice: chatErrorCopy(brand, '', kind) }
  const raw = frame.message ?? ''
  const resumable = canResumeError(kind, frame.resumable)
  const answersSubmit = kind === 'delivery_failed' || !!frame.client_msg_id
  if (
    !answersSubmit &&
    (!state.turnInFlight ||
      (!state.activeTurnId && (state.queuedTurnIds?.length ?? 0) > 0 && !frame.turn_id)) &&
    !hasSending(state) &&
    kind === 'subprocess_crashed' &&
    frame.auto_respawn === true
  )
    return state
  const answerIndex = lastAnswerIndex(state.items)
  const answer = state.items[answerIndex]
  const staleTurn =
    !!frame.turn_id &&
    (state.activeTurnId
      ? frame.turn_id !== state.activeTurnId
      : state.items.some(
          (item) =>
            item.kind === 'message' &&
            item.message.role === 'assistant' &&
            item.message.turnId === frame.turn_id,
        ))
  if (
    !answersSubmit &&
    ((staleTurn && !isReadOnlyKind(kind)) ||
      ((!state.turnInFlight || (!state.activeTurnId && (state.queuedTurnIds?.length ?? 0) > 0)) &&
        /^(engine_error|subprocess_crashed)$/.test(kind) &&
        !(
          kind === 'subprocess_crashed' &&
          state.items.some(
            (item) => item.kind === 'notice' && item.notice.id === RESTARTING_NOTICE_ID,
          )
        )))
  ) {
    const at = openAssistantIndex(state.items)
    const index = at === -1 ? state.items.length : at
    return {
      ...state,
      items: [
        ...state.items.slice(0, index),
        noticeItem({
          id: `notice-${frame.id ?? frame.seq ?? now}`,
          tone: 'info',
          text: STALE_PROBLEM_COPY,
          details: chatErrorDetail(raw, kind, STALE_PROBLEM_COPY) || undefined,
          retry: false,
        }),
        ...state.items.slice(index),
      ],
    }
  }
  const engine = isEngineMissing(raw, kind)
  if (kind === AWAITING_IMPORT && state.items.some(isEngineNotice))
    return { ...endTurn(state, state.items), restartInterruptedTurn: false }
  const retry = chatErrorRetryable(kind) && !engine
  const currentAnswer =
    answer?.kind === 'message' &&
    (answer.message.streaming ||
      (!!state.activeTurnId && answer.message.turnId === state.activeTurnId))
  const delivered =
    answersSubmit && frame.client_msg_id
      ? setDelivery(state.items, frame.client_msg_id, frame.persisted ? undefined : 'failed')
      : state.items.map((item, index) =>
          state.turnInFlight &&
          currentAnswer &&
          retry &&
          index === answerIndex &&
          item.kind === 'message'
            ? messageItem({ ...item.message, status: 'failed' })
            : item,
        )
  const text =
    kind === PLUGINS_UNVERIFIABLE
      ? PLUGINS_UNVERIFIABLE_NOTICE
      : chatErrorCopy(brand, raw, kind, {
          canResume: resumable,
          persisted: !!frame.persisted,
          retryAfterSeconds: frame.retry_after_seconds,
        })
  const restarting = kind === 'server_restarting'
  const withoutPlugins = !!frame.actions?.includes(CONTINUE_WITHOUT_PLUGINS)
  const misread = engine ? delivered.filter(isAwaitingImportNotice) : []
  const base = withoutRestartNotice(
    misread.length ? delivered.filter((item) => !isAwaitingImportNotice(item)) : delivered,
  )
  const items = notice(
    { ...state, items: base },
    {
      id: restarting ? RESTARTING_NOTICE_ID : `notice-${frame.id ?? frame.seq ?? now}`,
      tone: chatErrorTone(raw, kind),
      text,
      details: restarting
        ? undefined
        : kind === PLUGINS_UNVERIFIABLE
          ? pluginCheckDetail(raw, withoutPlugins)
          : chatErrorDetail(raw, kind, text) || undefined,
      resumable,
      retry,
      resendId: frame.client_msg_id && !frame.persisted ? frame.client_msg_id : undefined,
      ...(kind === PLUGINS_UNVERIFIABLE
        ? {
            pluginsCheck: {
              withoutPlugins,
            },
          }
        : {}),
      askAgainId: frame.client_msg_id && frame.persisted && retry ? frame.client_msg_id : undefined,
      ...(engine ? { cause: 'engine' as const } : {}),
      ...(kind === AWAITING_IMPORT ? { cause: 'awaiting_import' as const } : {}),
    },
  )
  return {
    ...endTurn(state, items),
    readOnly: (state.readOnly && misread.length === 0) || isReadOnlyKind(kind),
    restartInterruptedTurn: restarting && answerUnderway(state),
  }
}

const restartedItems = (items: readonly TranscriptItem[]): TranscriptItem[] =>
  items.filter(
    (it) => !(it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID && !it.notice.action),
  )

const backFromRestart = (state: TranscriptState): TranscriptState => {
  const settled =
    state.heldRestartNotice || state.restartInterruptedTurn
      ? { ...state, heldRestartNotice: undefined, restartInterruptedTurn: false }
      : state
  return settled.items.some((it) => it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID)
    ? { ...settled, items: restartedItems(settled.items) }
    : settled
}

const showHeldRestart = (state: TranscriptState): TranscriptState =>
  state.heldRestartNotice
    ? {
        ...state,
        heldRestartNotice: undefined,
        items: [
          ...state.items,
          noticeItem({
            id: RESTARTING_NOTICE_ID,
            tone: 'info',
            text: state.heldRestartNotice,
            retry: false,
          }),
        ],
      }
    : state

const ENDS_COMPUTER_START: ReadonlySet<ServerFrame['type']> = new Set([
  'runner_ready',
  'token',
  'activity',
  'tool_call',
  'assistant_message',
  'done',
  'cancelled',
  'error',
])

const withComputerStart = (state: TranscriptState, frame: ServerFrame): TranscriptState => {
  const starting =
    frame.type === 'ready'
      ? frame.computer_starting === true && typeof frame.steering_supported !== 'boolean'
      : state.computerStarting === true && !ENDS_COMPUTER_START.has(frame.type)
  return starting === (state.computerStarting === true)
    ? state
    : { ...state, computerStarting: starting }
}

const onFrame = (
  state: TranscriptState,
  frame: ServerFrame,
  now: number,
  brand: string,
): TranscriptState => {
  switch (frame.type) {
    case 'admission_ready':
      return frame.protocol === 1 ? { ...state, queuedTurnIds: state.queuedTurnIds ?? [] } : state
    case 'runner_ready':
      return backFromRestart(state)
    case 'ready': {
      const current = backFromRestart(state)
      if (frame.turn_in_flight === true) return { ...current, turnInFlight: true }
      if (frame.turn_in_flight === false && !hasSending(current))
        return endTurn(current, [...current.items])
      return current
    }
    case 'token':
      return {
        ...state,
        turnInFlight: true,
        activeTurnId: frame.turn_id ?? state.activeTurnId,
        activity: null,
        items: withOpenAssistant(state, seedFor(state, frame, now), (m) => ({
          ...m,
          parts: appendText(m.parts, frame.text),
        })),
      }
    case 'activity':
      if (frame.kind === 'reaction' && !frame.emoji)
        return state.activity?.kind === 'reaction'
          ? {
              ...state,
              activity: null,
              turnInFlight:
                state.activeTurnId !== undefined ||
                (state.queuedTurnIds?.length ?? 0) > 0 ||
                hasSending(state),
            }
          : state
      return {
        ...state,
        turnInFlight: true,
        activity:
          state.activity?.kind === 'reaction' &&
          (frame.kind === 'thinking' || frame.kind === 'starting')
            ? state.activity
            : { kind: frame.kind, tool: frame.tool ?? null, emoji: frame.emoji ?? null },
      }
    case 'tool_call':
      return {
        ...state,
        turnInFlight: true,
        activeTurnId: frame.turn_id ?? state.activeTurnId,
        activity: null,
        items: onToolCall(state, frame, now),
      }
    case 'tool_result':
      return { ...state, items: onToolResult(state, frame, now) }
    case 'assistant_message':
      if (openAssistantIndex(state.items) === -1 && answeredTurn(state.items, frame.turn_id))
        return state
      if (silentAnswer(state.items, frame))
        return {
          ...state,
          activity: null,
          items: dropOpenAssistant(state.items),
          artifacts: Array.isArray(frame.artifacts) ? frame.artifacts : state.artifacts,
        }
      return {
        ...state,
        activity: null,
        items: onAssistantMessage(state, frame, now),
        activeTurnId: state.turnInFlight
          ? (frame.turn_id ?? state.activeTurnId)
          : state.activeTurnId,
        artifacts: Array.isArray(frame.artifacts) ? frame.artifacts : state.artifacts,
      }
    case 'attachment_progress':
      return {
        ...state,
        items: [
          ...state.items,
          noticeItem({
            id: `progress-${frame.id ?? frame.seq ?? now}`,
            tone: 'warn',
            text: frame.message,
          }),
        ],
      }
    case 'done': {
      const settled =
        frame.turn_id && state.queuedTurnIds
          ? { ...state, queuedTurnIds: state.queuedTurnIds.filter((id) => id !== frame.turn_id) }
          : state
      const advanced =
        frame.turn_id && state.queuedTurnIds !== undefined
          ? {
              ...settled,
              resolvedAdmissionTurnIds: [
                ...new Set([...(state.resolvedAdmissionTurnIds ?? []), frame.turn_id]),
              ],
            }
          : settled
      const closed = cancelOpenDecisions(advanced)
      const items = frame.turn_id
        ? takeWaiting(closed.items, new Set([frame.turn_id]))
        : closed.items
      return endTurn(closed, closeOpenAssistant(items))
    }
    case 'approval_request':
      return addDecision(state, approvalCard(frame), frame, now)
    case 'approval_resolved': {
      const decision = asApproval(frame.decision) ?? 'cancelled'
      const settled = settleDecision(state, frame.request_id, (card) =>
        card.kind === 'approval' ? { ...card, decision, sending: false } : card,
      )
      const card = settled.decisions[frame.request_id]
      const toolUseId =
        frame.tool_use_id ?? (card?.kind === 'approval' ? card.toolUseId : undefined)
      return { ...settled, items: withToolApproval(settled.items, toolUseId, decision) }
    }
    case 'admin_change_request':
      return addAdminChangeCard(state, adminChangeCard(frame), frame, now)
    case 'admin_change_resolved':
      return settleAdminChange(state, frame)
    case 'admin_change_done':
      return addAdminDone(state, frame)
    case 'outside_content':
      return onOutsideContent(state, frame)
    case 'question_request': {
      const questions = questionSpecs(frame)
      if (questions.length === 0) return state
      return addDecision(
        state,
        {
          kind: 'question',
          requestId: frame.request_id,
          questions,
          decision: null,
          answers: {},
          sending: false,
        },
        frame,
        now,
      )
    }
    case 'question_resolved':
      return settleDecision(state, frame.request_id, (card) =>
        card.kind === 'question'
          ? {
              ...card,
              decision: frame.decision,
              answers: frame.decision === 'answered' ? (frame.answers ?? {}) : {},
              sending: false,
            }
          : card,
      )
    case 'standing_instruction':
      return {
        ...state,
        liveStanding: [
          ...state.liveStanding,
          ...frame.changes.flatMap((c) => {
            const action = standingAction(c.action)
            return c.status === 'applied' &&
              action &&
              c.instruction_id &&
              c.revision_id &&
              c.message_id
              ? [
                  {
                    instructionId: c.instruction_id,
                    revisionId: c.revision_id,
                    messageId: c.message_id,
                    action,
                    text: c.text ?? '',
                    undone: false,
                    undoable: true,
                  },
                ]
              : []
          }),
        ],
      }
    case 'approval_decision_refused':
      return settleDecision(state, frame.request_id, (card) => ({ ...card, sending: false }))
    case 'question_answer_refused': {
      const reopened = settleDecision(state, frame.request_id, (card) => ({
        ...card,
        sending: false,
      }))
      return {
        ...reopened,
        items: [
          ...reopened.items,
          noticeItem({
            id: `refused-${frame.request_id}-${now}`,
            tone: chatErrorTone('', frame.reason),
            text: chatErrorCopy(brand, '', frame.reason),
          }),
        ],
      }
    }
    case 'turn_merged':
      return { ...state, activity: null, items: dropOpenAssistant(state.items) }
    case 'follow_up_taken':
      return onFollowUpTaken(state, frame.turn_ids)
    case 'cancelled':
      return endTurn(
        cancelOpenDecisions(state),
        notice(cancelOpenDecisions(state), {
          id: `notice-${frame.id ?? frame.seq ?? now}`,
          tone: 'info',
          text: 'This answer was stopped.',
        }),
      )
    case 'confirmation_required':
      return endTurn(
        state,
        notice(state, {
          id: `notice-${frame.id ?? frame.seq ?? now}`,
          tone: 'warn',
          text: `Stopped early: this turn hit its tool-call budget (${frame.budget}). Send a message to continue where it left off.`,
        }),
      )
    case 'error':
      return onError(state, frame, now, brand)
    case 'context_cleared':
      return onContextCleared(state, frame)
    case 'steer_result': {
      const clientMsgId = `steer:${frame.client_msg_id}`
      const items = setDelivery(state.items, clientMsgId, undefined, frame.message_id)
      return {
        ...state,
        items: mapMessages(
          items,
          (m) => m.clientMsgId === clientMsgId,
          (m) => {
            if (frame.status === 'rejected' && !m.persistedId) return null
            return {
              ...m,
              steering: mergeSteering(m.steering, {
                turn_id: frame.turn_id ?? m.turnId ?? '',
                client_msg_id: frame.client_msg_id,
                status: frame.status,
                reason: frame.reason,
              }),
            }
          },
        ),
      }
    }
    case 'turn_state': {
      if (frame.exec_state === 'pending' && !frame.outcome) {
        if (state.resolvedAdmissionTurnIds?.includes(frame.turn_id)) return state
        return {
          ...state,
          queuedTurnIds: [...new Set([...(state.queuedTurnIds ?? []), frame.turn_id])],
          turnInFlight: true,
        }
      }
      const advanced =
        frame.stop === 'confirmed' ||
        !!frame.outcome ||
        (!!frame.exec_state && frame.exec_state !== 'pending')
      const next = {
        ...state,
        ...(state.queuedTurnIds
          ? {
              queuedTurnIds: state.queuedTurnIds.filter((id) => id !== frame.turn_id),
            }
          : {}),
        ...(advanced
          ? {
              resolvedAdmissionTurnIds: [
                ...new Set([...(state.resolvedAdmissionTurnIds ?? []), frame.turn_id]),
              ],
            }
          : {}),
        ...(frame.outcome || frame.stop === 'confirmed'
          ? {
              terminalAdmissionTurnIds: [
                ...new Set([...(state.terminalAdmissionTurnIds ?? []), frame.turn_id]),
              ],
            }
          : {}),
      }
      if (frame.outcome || frame.stop === 'confirmed') {
        const latestUser = [...state.items]
          .reverse()
          .find((item) => item.kind === 'message' && item.message.role === 'user')
        const currentAnswer = [...state.items]
          .reverse()
          .find(
            (item) =>
              item.kind === 'message' &&
              item.message.role === 'assistant' &&
              item.message.streaming,
          )
        const currentTurnId =
          state.activeTurnId ??
          (currentAnswer?.kind === 'message' ? currentAnswer.message.turnId : undefined) ??
          (latestUser?.kind === 'message' ? latestUser.message.turnId : undefined)
        const queueEnded =
          state.queuedTurnIds?.includes(frame.turn_id) &&
          next.queuedTurnIds?.length === 0 &&
          !state.activeTurnId &&
          !currentAnswer
        return currentTurnId === frame.turn_id || queueEnded
          ? endTurn(next, closeOpenAssistant(next.items))
          : next
      }
      if (frame.exec_state === 'reserved' || frame.exec_state === 'delivered')
        return { ...next, activeTurnId: state.activeTurnId ?? frame.turn_id, turnInFlight: true }
      return next
    }
    case 'user_message_ack': {
      const terminal =
        !!frame.turn_id &&
        (state.terminalAdmissionTurnIds?.includes(frame.turn_id) ||
          ['completed', 'stopped', 'failed', 'not_answered', 'interrupted'].includes(
            frame.state ?? '',
          ))
      const next = {
        ...state,
        ...(frame.state === 'queued' &&
        frame.turn_id &&
        !terminal &&
        !state.resolvedAdmissionTurnIds?.includes(frame.turn_id)
          ? {
              queuedTurnIds: [...new Set([...(state.queuedTurnIds ?? []), frame.turn_id])],
              turnInFlight: true,
            }
          : {}),
        ...(terminal && frame.turn_id
          ? {
              queuedTurnIds: (state.queuedTurnIds ?? []).filter((id) => id !== frame.turn_id),
              resolvedAdmissionTurnIds: [
                ...new Set([...(state.resolvedAdmissionTurnIds ?? []), frame.turn_id]),
              ],
              terminalAdmissionTurnIds: [
                ...new Set([...(state.terminalAdmissionTurnIds ?? []), frame.turn_id]),
              ],
            }
          : {}),
        items: setDelivery(
          state.items,
          frame.client_msg_id,
          undefined,
          frame.message_id,
          frame.turn_id,
        ),
      }
      const latestUser = [...state.items]
        .reverse()
        .find((item) => item.kind === 'message' && item.message.role === 'user')
      const savedOnly =
        frame.state === 'saved' && !state.activeTurnId && openAssistantIndex(next.items) === -1
      return (terminal || savedOnly) &&
        latestUser?.kind === 'message' &&
        latestUser.message.clientMsgId === frame.client_msg_id &&
        (!state.activeTurnId || state.activeTurnId === frame.turn_id)
        ? endTurn(next, next.items)
        : next
    }
    case 'user_message_nack': {
      if (frame.reason === 'context_clear_refused') return state
      const explained = SENDER_LIMIT_NACK.test(frame.reason)
      const nacked = explained
        ? mapMessages(
            state.items,
            (m) =>
              m.role === 'user' && !!frame.client_msg_id && m.clientMsgId === frame.client_msg_id,
            () => null,
          )
        : setDelivery(state.items, frame.client_msg_id, 'failed')
      const items =
        frame.reason === 'agent_access'
          ? notice(
              { ...state, items: nacked },
              { id: `nack-${frame.client_msg_id ?? now}`, tone: 'warn', text: AGENT_ACCESS_COPY },
            )
          : explained
            ? notice(
                { ...state, items: nacked },
                {
                  id: `nack-${frame.client_msg_id ?? now}`,
                  tone: 'warn',
                  text:
                    frame.reason === 'message_empty'
                      ? chatErrorCopy(brand, frame.message ?? '', frame.reason)
                      : `${chatErrorCopy(brand, frame.message ?? '', frame.reason)} Your message is back in the box.`,
                  retry: false,
                },
              )
            : nacked
      const answering = openAssistantIndex(items) !== -1
      return answering || hasSending({ ...state, items })
        ? { ...state, items }
        : endTurn(state, items)
    }
    case 'session_renamed':
      return { ...state, title: frame.title }
    case 'user_msg': {
      const known = state.items.some(
        (i) =>
          i.kind === 'message' &&
          i.message.role === 'user' &&
          ((frame.client_msg_id && i.message.clientMsgId === frame.client_msg_id) ||
            (frame.message_id && i.message.persistedId === frame.message_id)),
      )
      if (known || knownMessage(state.items, frame.message_id)) return state
      return {
        ...state,
        items: [
          ...state.items,
          messageItem({
            id: `echo-${state.items.length}`,
            persistedId: frame.message_id ?? undefined,
            clientMsgId: frame.client_msg_id ?? undefined,
            role: 'user',
            parts: [{ type: 'text', text: frame.content }],
            senderEmail: frame.sender_email ?? undefined,
            senderAgent: frame.sender_agent ?? undefined,
            turnId: frame.turn_id ?? undefined,
            createdAt: new Date(now).toISOString(),
          }),
        ],
      }
    }
    default:
      return state
  }
}

const hasSending = (state: TranscriptState) =>
  state.items.some((i) => i.kind === 'message' && i.message.status === 'sending')

export const askNotSentYet = (state: TranscriptState) =>
  state.items.some(
    (item) =>
      item.kind === 'message' &&
      item.message.role === 'user' &&
      item.message.status === 'sending' &&
      !item.message.steering &&
      !item.message.waiting,
  )

export const answerStarted = (state: TranscriptState) =>
  state.turnInFlight && state.computerStarting !== true && !hasSending(state)

const withoutRestartNotice = (items: readonly TranscriptItem[]) =>
  items.filter((it) => !(it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID))

const answerUnderway = (state: TranscriptState) =>
  state.turnInFlight || hasSending(state) || state.restartInterruptedTurn

const isIdleCrash = (state: TranscriptState, kind: ErrorFrame['kind']) =>
  kind === 'subprocess_crashed' && !answerUnderway(state)

const keepUnsent = (
  items: readonly TranscriptItem[],
  loaded: readonly ChatMessage[],
  cleared: readonly ContextCleared[],
) => {
  const known = new Set(
    [...loaded, ...cleared].flatMap((m) => (m.clientMsgId ? [m.clientMsgId] : [])),
  )
  const answered = new Set(
    loaded.flatMap((m) => (m.role === 'assistant' && m.turnId ? [m.turnId] : [])),
  )
  return items.filter(
    (i) =>
      i.kind === 'message' &&
      (i.message.status !== undefined ||
        (!i.message.persistedId && i.message.steering?.status === 'unconfirmed')) &&
      !(i.message.clientMsgId && known.has(i.message.clientMsgId)) &&
      !(i.message.role === 'assistant' && i.message.turnId && answered.has(i.message.turnId)),
  )
}

const keepLiveAnswer = (items: readonly TranscriptItem[], loaded: readonly ChatMessage[]) => {
  const item = items[openAssistantIndex(items)]
  if (item?.kind !== 'message') return []
  const turnId = item.message.turnId
  const persisted =
    turnId !== undefined && loaded.some((m) => m.turnId === turnId && m.role === 'assistant')
  return persisted ? [] : [item]
}

const keepOlder = (
  items: readonly TranscriptItem[],
  loaded: readonly ChatMessage[],
  cleared: readonly ContextCleared[],
) => {
  const ids = new Set(loaded.flatMap((m) => (m.persistedId ? [m.persistedId] : [])))
  const clearedIds = new Set(cleared.map((c) => c.id))
  const firstShared = items.findIndex(
    (i) => i.kind === 'message' && !!i.message.persistedId && ids.has(i.message.persistedId),
  )
  return firstShared <= 0
    ? []
    : items
        .slice(0, firstShared)
        .filter((i) =>
          i.kind === 'message'
            ? i.message.persistedId !== undefined
            : i.kind === 'cleared'
              ? !clearedIds.has(i.cleared.id)
              : i.kind === 'notice' &&
                (i.notice.id.startsWith('interrupted-') || i.notice.id.startsWith('stopped-')),
        )
}

const carryStoppedNotices = (
  previous: readonly TranscriptItem[],
  rows: readonly TranscriptItem[],
): TranscriptItem[] => {
  const regenerated = new Set(rows.flatMap((i) => (i.kind === 'notice' ? [i.notice.id] : [])))
  const carried = new Map<string, TranscriptItem[]>()
  previous.forEach((item, index) => {
    const before = previous[index - 1]
    if (
      item.kind === 'notice' &&
      item.notice.id.startsWith('stopped-') &&
      !regenerated.has(item.notice.id) &&
      before?.kind === 'message' &&
      before.message.persistedId !== undefined
    ) {
      const key = before.message.persistedId
      carried.set(key, [...(carried.get(key) ?? []), item])
    }
  })
  if (carried.size === 0) return [...rows]
  return rows.flatMap((item) => [
    item,
    ...(item.kind === 'message' && item.message.persistedId !== undefined
      ? (carried.get(item.message.persistedId) ?? [])
      : []),
  ])
}

const standingAction = (value: string): 'add' | 'update' | 'remove' | null =>
  value === 'add' || value === 'update' || value === 'remove' ? value : null

const decisionPartsOf = (items: readonly TranscriptItem[]) =>
  new Map(
    items.flatMap<[string, readonly MessagePart[]]>((i) =>
      i.kind === 'message' && i.message.parts.some((p) => p.type === 'decision')
        ? [[i.message.id, i.message.parts]]
        : [],
    ),
  )

const keepDecisionParts = (
  previous: readonly TranscriptItem[],
  rows: readonly TranscriptItem[],
): TranscriptItem[] => {
  const before = decisionPartsOf(previous)
  if (before.size === 0) return [...rows]
  return rows.map((item) => {
    if (item.kind !== 'message') return item
    const parts = before.get(item.message.id)
    return parts
      ? messageItem({ ...item.message, parts: keepDecisions(item.message.parts, parts) })
      : item
  })
}

const rehomeDecisions = (
  previous: readonly TranscriptItem[],
  items: TranscriptItem[],
): TranscriptItem[] => {
  const shown = new Set(
    items.flatMap((i) =>
      i.kind === 'message'
        ? i.message.parts.flatMap((p) => (p.type === 'decision' ? [p.requestId] : []))
        : [],
    ),
  )
  const missing = [...decisionPartsOf(previous).values()].flatMap((parts) =>
    parts.filter((p) => p.type === 'decision' && !shown.has(p.requestId)),
  )
  if (missing.length === 0) return items
  const last = lastAnswerIndex(items)
  const host = items[last]
  return host?.kind === 'message'
    ? items.map((item, i) =>
        i === last
          ? messageItem({ ...host.message, parts: [...host.message.parts, ...missing] })
          : item,
      )
    : items
}

const keepKeys = (
  previous: readonly TranscriptItem[],
  rows: readonly TranscriptItem[],
): TranscriptItem[] => {
  const keys = new Map<string, string>()
  for (const item of previous) {
    if (item.kind !== 'message') continue
    const { message } = item
    if (message.persistedId) keys.set(message.persistedId, message.id)
    if (message.clientMsgId) keys.set(`client:${message.clientMsgId}`, message.id)
    if (message.role === 'assistant' && message.turnId)
      keys.set(`turn:${message.turnId}`, message.id)
  }
  return rows.map((item) => {
    if (item.kind !== 'message') return item
    const { message } = item
    const key =
      keys.get(message.id) ??
      (message.clientMsgId ? keys.get(`client:${message.clientMsgId}`) : undefined) ??
      (message.role === 'assistant' && message.turnId
        ? keys.get(`turn:${message.turnId}`)
        : undefined)
    return key ? messageItem({ ...message, id: key }) : item
  })
}

const keepRestartNotice = (items: readonly TranscriptItem[]): TranscriptItem[] =>
  items.filter((it) => it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID)

const rememberStopProof = (
  state: TranscriptState,
  turnId: string,
  fields: {
    outcome?: string | null
    exec_state?: string | null
    evidence?: string | null
    stop?: string | null
  },
): TranscriptState => {
  const previous = state.stopProofs?.[turnId]
  return {
    ...state,
    stopProofs: {
      ...state.stopProofs,
      [turnId]: {
        stopped: previous?.stopped === true || fields.outcome === 'stopped',
        ended: previous?.ended === true || fields.exec_state === 'ended',
        verified: previous?.verified === true || fields.evidence === 'verified',
        confirmed: previous?.confirmed === true || fields.stop === 'confirmed',
      },
    },
  }
}

const projectConfirmedStops = (state: TranscriptState): TranscriptState => {
  const confirmed = new Set(
    Object.entries(state.stopProofs ?? {}).flatMap(([id, proof]) =>
      proof.stopped && proof.ended && proof.verified && proof.confirmed ? [id] : [],
    ),
  )
  if (confirmed.size === 0) return state
  const messages = state.items.flatMap((item) =>
    item.kind === 'message' &&
    item.message.role === 'assistant' &&
    item.message.stopRequested &&
    item.message.turnId &&
    confirmed.has(item.message.turnId) &&
    stoppedParts(item.message.parts)
      ? [item.message]
      : [],
  )
  const answered = new Set(
    state.items.flatMap((item) =>
      item.kind === 'message' && item.message.role === 'assistant' ? [item.message.turnId] : [],
    ),
  )
  const users = new Set(
    state.items.flatMap((item) =>
      item.kind === 'message' &&
      item.message.role === 'user' &&
      !item.message.steering &&
      item.message.turnId &&
      confirmed.has(item.message.turnId) &&
      !answered.has(item.message.turnId)
        ? [item.message.id]
        : [],
    ),
  )
  if (
    messages.length === 0 &&
    users.size === 0 &&
    !state.items.some((item) => item.kind === 'message' && item.message.stopConfirmed)
  )
    return state
  const ids = new Set(messages.map((message) => message.id))
  const notices = new Set(
    messages.flatMap((message) => [
      `interrupted-${message.id}`,
      `interrupted-${message.persistedId ?? message.id}`,
    ]),
  )
  return {
    ...state,
    items: state.items.flatMap((item): TranscriptItem[] => {
      if (item.kind === 'notice' && notices.has(item.notice.id)) return []
      if (item.kind === 'message' && item.message.role === 'user')
        return users.has(item.message.id)
          ? [messageItem({ ...item.message, stopConfirmed: true })]
          : item.message.stopConfirmed
            ? [messageItem({ ...item.message, stopConfirmed: false })]
            : [item]
      if (item.kind !== 'message' || !ids.has(item.message.id)) return [item]
      return [
        messageItem({
          ...item.message,
          parts: item.message.parts.map((part) =>
            part.type === 'tool' &&
            part.state === 'output-error' &&
            part.result === INTERRUPTED_TOOL_RESULT
              ? { ...part, stopped: true }
              : part,
          ),
        }),
        noticeItem({
          id: `interrupted-${item.message.persistedId ?? item.message.id}`,
          tone: 'info',
          text: 'This answer was stopped.',
        }),
      ]
    }),
  }
}

export const transcriptReducer = (
  state: TranscriptState,
  action: TranscriptAction,
): TranscriptState => {
  switch (action.type) {
    case 'reset':
      return emptyTranscript
    case 'turnStatus':
      return projectConfirmedStops(
        action.turns.reduce(
          (current, turn) =>
            rememberStopProof(current, turn.turn_id, {
              outcome: turn.state,
              exec_state: turn.exec_state,
              evidence: turn.evidence,
              stop: turn.stop,
            }),
          state,
        ),
      )
    case 'canonicalPosts': {
      const ids = new Set(
        state.items.flatMap((i) =>
          i.kind === 'message'
            ? [i.message.persistedId, i.message.clientMsgId, i.message.producerRunId]
            : [],
        ),
      )
      const added: TranscriptItem[] = []
      for (const row of action.messages) {
        if (!row.parts?.some((part) => part.type === 'text' && 'background_run_result' in part))
          continue
        const message = historyToMessage(row)
        if (
          !message?.producerRunId ||
          !message.persistedId ||
          ids.has(message.persistedId) ||
          (message.clientMsgId !== undefined && ids.has(message.clientMsgId)) ||
          ids.has(message.producerRunId)
        )
          continue
        added.push(messageItem(message))
        ids.add(message.persistedId)
        if (message.clientMsgId) ids.add(message.clientMsgId)
        ids.add(message.producerRunId)
      }
      const active = openAssistantIndex(state.items)
      const at = active === -1 ? state.items.length : active
      return added.length
        ? { ...state, items: [...state.items.slice(0, at), ...added, ...state.items.slice(at)] }
        : state
    }
    case 'history': {
      const rows = keepKeys(state.items, historyRowItems(action.messages, action.brand))
      const withDecisions = keepDecisionParts(state.items, rows)
      const loaded = withDecisions.flatMap((i) => (i.kind === 'message' ? [i.message] : []))
      const cleared = withDecisions.flatMap((i) => (i.kind === 'cleared' ? [i.cleared] : []))
      return projectConfirmedStops({
        ...state,
        artifacts: artifactsFromHistory(action.messages) ?? state.artifacts,
        items: keepAdminDone(
          state.items,
          rehomeDecisions(state.items, [
            ...keepOlder(state.items, loaded, cleared),
            ...carryStoppedNotices(state.items, withDecisions),
            ...keepUnsent(state.items, loaded, cleared),
            ...keepLiveAnswer(state.items, loaded),
            ...keepRestartNotice(state.items),
          ]),
        ),
      })
    }
    case 'steer': {
      const at = openAssistantIndex(state.items)
      const position = at === -1 ? state.items.length : at
      return {
        ...state,
        items: [
          ...state.items.slice(0, position),
          messageItem({
            id: `local-${action.clientMsgId}`,
            role: 'user',
            parts: [{ type: 'text', text: action.text }],
            clientMsgId: `steer:${action.clientMsgId}`,
            steering: {
              turn_id: action.turnId,
              client_msg_id: action.clientMsgId,
              status: 'requested',
            },
            turnId: action.turnId,
            createdAt: action.at,
            status: 'sending',
          }),
          ...state.items.slice(position),
        ],
      }
    }
    case 'send':
      if (action.reuse && hasMessage(state.items, action.clientMsgId))
        return showHeldRestart({
          ...state,
          turnInFlight: true,
          activeTurnId: state.turnInFlight ? state.activeTurnId : undefined,
          items: setDelivery(state.items, action.clientMsgId, 'sending'),
        })
      return showHeldRestart({
        ...state,
        turnInFlight: true,
        items: [
          ...(state.turnInFlight ? state.items : closeOpenAssistant(state.items)),
          messageItem({
            id: `local-${action.clientMsgId}`,
            role: 'user',
            parts: [{ type: 'text', text: action.text }],
            clientMsgId: action.clientMsgId,
            createdAt: action.at,
            status: 'sending',
            ...(state.turnInFlight && !hasOpenDecision(state) ? { waiting: true } : {}),
            ...(action.artifacts && action.artifacts.length > 0
              ? { attachedArtifacts: action.artifacts }
              : {}),
            ...(action.quote ? { quote: action.quote } : {}),
            ...(action.about ? { about: action.about } : {}),
          }),
        ],
        activeTurnId: state.turnInFlight ? state.activeTurnId : undefined,
      })
    case 'localExchange':
      return {
        ...state,
        items: [
          ...closeOpenAssistant(state.items),
          messageItem({
            id: `local-${action.clientMsgId}`,
            role: 'user',
            parts: [{ type: 'text', text: action.text }],
            clientMsgId: action.clientMsgId,
            createdAt: action.at,
          }),
          messageItem({
            id: `local-reply-${action.clientMsgId}`,
            role: 'assistant',
            parts: [{ type: 'text', text: action.reply }],
            createdAt: action.at,
          }),
        ],
      }
    case 'localReply':
      return {
        ...state,
        items: [
          ...state.items,
          messageItem({
            id: `local-reply-${action.id}`,
            role: 'assistant',
            parts: [{ type: 'text', text: action.text }],
            createdAt: action.at,
          }),
        ],
      }
    case 'serverBack':
      return state.heldRestartNotice ||
        state.items.some(
          (it) =>
            it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID && !it.notice.action,
        )
        ? { ...state, heldRestartNotice: undefined, items: restartedItems(state.items) }
        : state
    case 'resend':
      return showHeldRestart({
        ...state,
        turnInFlight: true,
        activeTurnId: undefined,
        items: setDelivery(state.items, action.clientMsgId, 'sending'),
      })
    case 'discard':
      return {
        ...state,
        items: mapMessages(
          state.items,
          (m) => m.clientMsgId === action.clientMsgId && m.status === 'failed',
          () => null,
        ),
      }
    case 'undelivered': {
      const ids = new Set(action.clientMsgIds)
      return endTurn(
        state,
        mapMessages(
          state.items,
          (m) => m.status === 'sending' && !!m.clientMsgId && ids.has(m.clientMsgId),
          (m) => ({ ...m, status: 'failed' }),
        ),
      )
    }
    case 'frame': {
      const next = withComputerStart(
        onFrame(state, action.frame, action.now, action.brand),
        action.frame,
      )
      if (action.frame.type === 'turn_state')
        return projectConfirmedStops(rememberStopProof(next, action.frame.turn_id, action.frame))
      return action.frame.type === 'assistant_message' ? projectConfirmedStops(next) : next
    }
    case 'notice':
      return { ...state, items: notice(state, action.notice) }
    case 'turn':
      return action.inFlight ? { ...state, turnInFlight: true } : endTurn(state, [...state.items])
    case 'connected':
      if (action.inFlight) return { ...state, turnInFlight: true }
      return hasSending(state) ? state : endTurn(state, [...state.items])
    case 'prepend': {
      const { items: rows, held } = splitHistoryRows(
        action.messages.filter((row) => !knownMessage(state.items, row.id)),
        action.brand,
        true,
      )
      return projectConfirmedStops({
        ...state,
        items: [...rows, ...placeHeldNotice(state.items, held)],
      })
    }
    case 'restoreUnsent': {
      const known = new Set(
        state.items.flatMap((i) =>
          i.kind === 'message' && i.message.clientMsgId ? [i.message.clientMsgId] : [],
        ),
      )
      const fresh = action.submits.filter((s) => !known.has(s.clientMsgId))
      return {
        ...state,
        items: [
          ...mapMessages(
            state.items,
            (m) => !!m.clientMsgId && action.submits.some((s) => s.clientMsgId === m.clientMsgId),
            (m) => ({ ...m, status: 'failed' }),
          ),
          ...fresh.map((s) =>
            messageItem({
              id: `local-${s.clientMsgId}`,
              role: 'user',
              parts: [{ type: 'text', text: s.text }],
              clientMsgId: s.clientMsgId,
              status: 'failed',
            }),
          ),
        ],
      }
    }
    case 'decisionSending':
      return settleDecision(state, action.requestId, (card) => ({
        ...card,
        sending: action.sending,
        ...(card.kind === 'approval' && action.submitted ? { submitted: action.submitted } : {}),
      }))
    case 'newVersion':
      return {
        ...state,
        items: state.items.map((it) =>
          it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID
            ? noticeItem({
                id: RESTARTING_NOTICE_ID,
                tone: 'info',
                text: updatedCopy(action.brand),
                retry: false,
                action: { label: 'Reload', run: action.reload },
              })
            : it,
        ),
      }
    case 'dropNotice':
      return {
        ...state,
        items: state.items.filter((i) => i.kind !== 'notice' || i.notice.id !== action.id),
        ...(action.id === RESTARTING_NOTICE_ID ? { heldRestartNotice: undefined } : {}),
      }
    case 'readOnly':
      if (state.readOnly) return endTurn(state, [...state.items])
      return endTurn(
        { ...state, readOnly: true },
        notice(state, {
          id: `read-only-${state.items.length}`,
          tone: 'warn',
          text: action.text,
        }),
      )
  }
}

export const lastUserText = (state: TranscriptState): string[] =>
  state.items.flatMap((i) =>
    i.kind === 'message' && i.message.role === 'user'
      ? i.message.parts.flatMap((p) => (p.type === 'text' && p.text.trim() ? [p.text] : []))
      : [],
  )
