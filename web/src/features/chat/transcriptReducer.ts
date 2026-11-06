import type {
  ApprovalRequestFrame,
  AssistantMessageFrame,
  ContextClearedFrame,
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
  chatErrorTone,
  isReadOnlyKind,
  RESTARTING_NOTICE_ID,
  restartedCopy,
} from './errorCopy'
import type {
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
} from './model'
import { artifactsFromHistory } from './artifactStrip'
import { emptyTranscript } from './model'
import { isFailedResult } from './toolText'

export type TranscriptAction =
  | { type: 'reset' }
  | { type: 'history'; messages: readonly HistoryMessage[]; brand: string }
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
  | { type: 'resend'; clientMsgId: string }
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
  | { type: 'decisionSending'; requestId: string; sending: boolean; submitted?: 'allow' | 'deny' }

type HistoryPart = NonNullable<HistoryMessage['parts']>[number]
type StoredPart = Exclude<HistoryPart, { type: 'context_cleared' }>
type FramePart = NonNullable<AssistantMessageFrame['parts']>[number]

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const toolState = (
  state: string,
  isError: boolean | null | undefined,
  result: JsonValue | undefined,
): ToolState =>
  state === 'output-error' || (result !== undefined && isFailedResult(isError, result))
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
      }

const fromStoredCall = (call: StoredToolCall, key: string): ToolPart => ({
  type: 'tool',
  tool: call.tool ?? 'tool',
  tool_use_id: key,
  state: call.interrupted ? 'output-error' : 'output-available',
  args: isRecord(call.args) ? call.args : {},
})

export const historyToMessage = (row: HistoryMessage): ChatMessage | null => {
  if (row.role !== 'user' && row.role !== 'assistant') return null
  const stored =
    row.parts?.flatMap((part) => (part.type === 'context_cleared' ? [] : [fromStoredPart(part)])) ??
    []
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
    clientMsgId: row.client_msg_id ?? undefined,
    turnId: row.turn_id ?? undefined,
    agentQuestion: row.role === 'assistant' ? (row.agent_question ?? undefined) : undefined,
    agentHandoff: row.role === 'assistant' ? (row.agent_handoff ?? undefined) : undefined,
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
    return {
      id,
      tone: chatErrorTone(message, kind),
      text: chatErrorCopy(brand, message, kind),
      details: chatErrorDetail(message, kind) || undefined,
      retry: chatErrorRetryable(kind),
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
  return { id, tone: 'warn', text }
}

const noticeItem = (notice: ChatNotice): TranscriptItem => ({ kind: 'notice', notice })

const isClearedRow = (row: HistoryMessage) =>
  row.role === 'system' && (row.parts ?? []).some((part) => part.type === 'context_cleared')

const clearedItem = (cleared: ContextCleared): TranscriptItem => ({ kind: 'cleared', cleared })

const historyItems = (row: HistoryMessage, brand: string): TranscriptItem[] => {
  if (isClearedRow(row))
    return [
      clearedItem({
        id: row.id,
        createdAt: row.created_at ?? undefined,
        clientMsgId: row.client_msg_id ?? undefined,
      }),
    ]
  const message = historyToMessage(row)
  const note = row.role === 'assistant' ? interruptionNotice(row, brand) : null
  const contentIsFallback = (row.parts ?? []).length === 0
  const shown =
    message && note && contentIsFallback
      ? { ...message, parts: message.parts.filter((p) => p.type === 'tool') }
      : message
  return [
    ...(shown && shown.parts.length > 0 ? [messageItem(shown)] : []),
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
  frame: { id?: string | null; turn_id?: string | null },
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
    turnInFlight: true,
    activity: null,
    decisions: { ...state.decisions, [card.requestId]: card },
    items: card.kind === 'approval' ? withToolApproval(placed, toolUseId, 'waiting') : placed,
  }
}

export const approvalCard = (frame: ApprovalRequestFrame): ApprovalCard => ({
  kind: 'approval',
  requestId: frame.request_id,
  tool: frame.tool === 'tool' ? '' : frame.tool,
  command: frame.command,
  plan: frame.plan ?? '',
  preview: frame.preview ?? undefined,
  toolUseId: frame.tool_use_id ?? undefined,
  decision: null,
  sending: false,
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
  const open = Object.values(state.decisions).filter((c) => c.decision === null)
  if (open.length === 0) return state
  const decisions = { ...state.decisions }
  let items = state.items
  for (const card of open) {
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
    senderEmail: frame.sender_email ?? message.senderEmail,
    sources: frame.sources ?? message.sources,
  }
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
  items,
  turnInFlight: false,
  activity: null,
})

const setDelivery = (
  items: readonly TranscriptItem[],
  clientMsgId: string | null | undefined,
  status: ChatMessage['status'],
  messageId?: string | null,
) =>
  clientMsgId
    ? mapMessages(
        items,
        (m) => m.role === 'user' && m.clientMsgId === clientMsgId,
        (m) => ({ ...m, status, persistedId: messageId ?? m.persistedId }),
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
  if (knownMessage(state.items, id)) return state
  const items = frame.client_msg_id
    ? mapMessages(
        state.items,
        (m) => m.role === 'user' && m.clientMsgId === frame.client_msg_id,
        () => null,
      )
    : [...state.items]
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
  if (isIdleCrash(state, kind)) return { ...state, items: withoutRestartNotice(state.items) }
  const raw = frame.message ?? ''
  const resumable = canResumeError(kind, frame.resumable)
  const answersSubmit = kind === 'delivery_failed' || !!frame.client_msg_id
  const delivered =
    answersSubmit && frame.client_msg_id
      ? setDelivery(state.items, frame.client_msg_id, frame.persisted ? undefined : 'failed')
      : [...state.items]
  const text = chatErrorCopy(brand, raw, kind, {
    canResume: resumable,
    persisted: !!frame.persisted,
    retryAfterSeconds: frame.retry_after_seconds,
  })
  const restarting = kind === 'server_restarting'
  const base = withoutRestartNotice(delivered)
  const items = notice(
    { ...state, items: base },
    {
      id: restarting ? RESTARTING_NOTICE_ID : `notice-${frame.id ?? frame.seq ?? now}`,
      tone: chatErrorTone(raw, kind),
      text,
      details: chatErrorDetail(raw, kind) || undefined,
      resumable,
      retry: chatErrorRetryable(kind),
      resendId: frame.client_msg_id && !frame.persisted ? frame.client_msg_id : undefined,
    },
  )
  return {
    ...endTurn(state, items),
    readOnly: state.readOnly || isReadOnlyKind(kind),
    restartInterruptedTurn: restarting && answerUnderway(state),
  }
}

const restartedItems = (items: readonly TranscriptItem[], brand: string): TranscriptItem[] =>
  items.map((it) =>
    it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID
      ? noticeItem({
          id: RESTARTING_NOTICE_ID,
          tone: 'info',
          text: restartedCopy(brand),
          retry: false,
        })
      : it,
  )

const onFrame = (
  state: TranscriptState,
  frame: ServerFrame,
  now: number,
  brand: string,
): TranscriptState => {
  switch (frame.type) {
    case 'runner_ready':
      return state.items.some((it) => it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID)
        ? { ...state, items: restartedItems(state.items, brand), restartInterruptedTurn: false }
        : state
    case 'ready': {
      const current = state.items.some(
        (it) => it.kind === 'notice' && it.notice.id === RESTARTING_NOTICE_ID,
      )
        ? { ...state, items: restartedItems(state.items, brand), restartInterruptedTurn: false }
        : state
      if (frame.turn_in_flight === true) return { ...current, turnInFlight: true }
      if (frame.turn_in_flight === false && !hasSending(current))
        return endTurn(current, [...current.items])
      return current
    }
    case 'token':
      return {
        ...state,
        turnInFlight: true,
        activity: null,
        items: withOpenAssistant(state, seedFor(state, frame, now), (m) => ({
          ...m,
          parts: appendText(m.parts, frame.text),
        })),
      }
    case 'activity':
      return {
        ...state,
        turnInFlight: true,
        activity: { kind: frame.kind, tool: frame.tool ?? null },
      }
    case 'tool_call':
      return { ...state, turnInFlight: true, activity: null, items: onToolCall(state, frame, now) }
    case 'tool_result':
      return { ...state, items: onToolResult(state, frame, now) }
    case 'assistant_message':
      if (openAssistantIndex(state.items) === -1 && answeredTurn(state.items, frame.turn_id))
        return state
      return {
        ...state,
        activity: null,
        items: onAssistantMessage(state, frame, now),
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
      const closed = cancelOpenDecisions(state)
      return endTurn(closed, closeOpenAssistant(closed.items))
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
    case 'user_message_ack':
      return {
        ...state,
        items: setDelivery(state.items, frame.client_msg_id, undefined, frame.message_id),
      }
    case 'user_message_nack': {
      if (frame.reason === 'context_clear_refused') return state
      const nacked = setDelivery(state.items, frame.client_msg_id, 'failed')
      const items =
        frame.reason === 'agent_access'
          ? notice(
              { ...state, items: nacked },
              { id: `nack-${frame.client_msg_id ?? now}`, tone: 'warn', text: AGENT_ACCESS_COPY },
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
      if (known) return state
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
  return items.filter(
    (i) =>
      i.kind === 'message' &&
      i.message.status !== undefined &&
      !(i.message.clientMsgId && known.has(i.message.clientMsgId)),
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
              : i.notice.id.startsWith('interrupted-') || i.notice.id.startsWith('stopped-'),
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

export const transcriptReducer = (
  state: TranscriptState,
  action: TranscriptAction,
): TranscriptState => {
  switch (action.type) {
    case 'reset':
      return emptyTranscript
    case 'history': {
      const rows = keepKeys(state.items, historyRowItems(action.messages, action.brand))
      const withDecisions = keepDecisionParts(state.items, rows)
      const loaded = withDecisions.flatMap((i) => (i.kind === 'message' ? [i.message] : []))
      const cleared = withDecisions.flatMap((i) => (i.kind === 'cleared' ? [i.cleared] : []))
      return {
        ...state,
        artifacts: artifactsFromHistory(action.messages) ?? state.artifacts,
        items: rehomeDecisions(state.items, [
          ...keepOlder(state.items, loaded, cleared),
          ...carryStoppedNotices(state.items, withDecisions),
          ...keepUnsent(state.items, loaded, cleared),
          ...keepLiveAnswer(state.items, loaded),
          ...keepRestartNotice(state.items),
        ]),
      }
    }
    case 'send':
      if (action.reuse && hasMessage(state.items, action.clientMsgId))
        return {
          ...state,
          turnInFlight: true,
          items: setDelivery(state.items, action.clientMsgId, 'sending'),
        }
      return {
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
            ...(action.artifacts && action.artifacts.length > 0
              ? { attachedArtifacts: action.artifacts }
              : {}),
            ...(action.quote ? { quote: action.quote } : {}),
            ...(action.about ? { about: action.about } : {}),
          }),
        ],
      }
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
    case 'resend':
      return {
        ...state,
        turnInFlight: true,
        items: setDelivery(state.items, action.clientMsgId, 'sending'),
      }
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
    case 'frame':
      return onFrame(state, action.frame, action.now, action.brand)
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
      return { ...state, items: [...rows, ...placeHeldNotice(state.items, held)] }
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
      }))
    case 'dropNotice':
      return {
        ...state,
        items: state.items.filter((i) => i.kind !== 'notice' || i.notice.id !== action.id),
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
