import type { Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Selection, type Transaction } from '@tiptap/pm/state'
import { ApiError } from '../../../api/errors'
import { toast } from '../../../patterns/toast'
import {
  type AssistChatTurn,
  type AssistOutcome,
  type AssistTurn,
  type DiagramTurn,
  errorBody,
  errorCode,
  isNetworkError,
  type MessageTurn,
  type SummaryTurn,
  readableError,
} from '../api'
import { parseFigure } from '../diagramSvg'
import { serializeContent } from '../document'
import { withMode, type EditorMode } from '../frontMatter'
import type { EditorSlotContext } from '../slots'
import { summaryPosition } from '../transaction'
import { blockParser } from './applyEdit'
import { buildCandidate, type Candidate, type EditOperation, type EditRow } from './blockEdit'
import {
  anchorBlock,
  anchorTouched,
  type AnchorKind,
  blockEnd,
  DIAGRAM_LABEL,
  diagramAnchor,
  followAnchor,
  NEEDS_SUBJECT,
  nearbyText,
  placementLabel,
  TOO_LONG_INSTRUCTION,
  MAX_INSTRUCTION_CHARS,
} from './diagram'
import {
  acceptTarget,
  beginTarget,
  clearTarget,
  currentTarget,
  fillTarget,
  fitsTarget,
  targetFresh,
  type TargetKind,
} from './proposal'
import { clearEdit, showEdit } from './editPreview'
import { buildBlocks, type Outline } from './outline'
import { readRange, readSelection, type SelectionReading } from './selection'
import { buildOutline, clearSlideBreaks, showSlideBreaks, slideBreaksShown } from './slides'
import {
  clearSummary,
  documentSnapshot,
  documentText,
  type DocumentSnapshot,
  maxDocumentChars,
  showSummary,
  summaryShown,
} from './summary'
import { pluralize } from '../../../patterns/pluralize'
import { currentBrand } from '../../../brand'

export type QuickAction = 'rewrite' | 'shorten' | 'formal'

interface AskInput {
  action?: QuickAction
  message?: string
  comment?: CommentAsk
}

export const QUICK_ACTIONS: ReadonlyArray<{ value: QuickAction; label: string }> = [
  { value: 'rewrite', label: 'Rewrite' },
  { value: 'shorten', label: 'Shorten' },
  { value: 'formal', label: 'Make formal' },
]

export interface AssistantFailure {
  message: string
  tone: 'warn' | 'danger'
  resetsAt?: string
}

export interface CommentAsk {
  id: string
  range: { from: number; to: number } | null
}

export interface SentComment {
  body: string
  truncated: boolean
}

export type ChatOutcome = 'open' | 'accepted' | 'dismissed' | 'superseded'

export interface TranscriptEntry {
  instruction: string
  reply: string
  proposal: string | null
  failure: AssistantFailure | null
  comment: SentComment | null
  diagram?: DiagramProposal | null
  placement?: string | null
  summary?: boolean
  turnId?: string | null
  outcome?: ChatOutcome | null
  stored?: boolean
  kind?: AssistChatTurn['kind']
}

const OUTCOME_OF: Record<AssistOutcome, ChatOutcome> = {
  accepted: 'accepted',
  rejected: 'dismissed',
  superseded: 'superseded',
}

const droppedUnsaved = (brand: string) =>
  `The conversation was cleared, or the working copy was published, while ${brand} worked, so this answer was dropped. Ask again.`

export class ChatUnavailable extends Error {}

export type ChatStatus = 'idle' | 'loading' | 'ready' | 'failed'

export interface SlidesProposal {
  breaks: number
  slides: number
}

export interface EditProposal {
  rows: EditRow[]
}

export interface DiagramProposal {
  caption: string
  src: string
}

export interface HistoryTurn {
  instruction: string
  reply: string
  proposal_markdown: string
  turn_id?: string
}

export const MAX_HISTORY_TURNS = 6
export const MAX_HISTORY_CHARS = 60000

function turnSize(turn: HistoryTurn): number {
  return turn.instruction.length + turn.reply.length + turn.proposal_markdown.length
}

export function fitHistory(turns: HistoryTurn[]): HistoryTurn[] {
  let kept = turns.slice(-MAX_HISTORY_TURNS)
  let total = kept.reduce((sum, turn) => sum + turnSize(turn), 0)
  while (kept.length > 1 && total > MAX_HISTORY_CHARS) {
    total -= turnSize(kept[0] as HistoryTurn)
    kept = kept.slice(1)
  }
  return kept
}

function slidesSummary(slides: number, breaks: number): string {
  return `${slides} slides, ${pluralize(breaks, 'page break')}`
}

function selectionKey(editor: Editor, reading: SelectionReading): string | null {
  if (reading.ok) return `${reading.from}-${reading.to}`
  const { empty, from, to } = editor.state.selection
  return empty ? null : `${from}-${to}`
}

interface Thread {
  id: string
  kind: TargetKind
  markdown: string
  context: string
  generation: number
  commentId: string | null
  turns: HistoryTurn[]
  seen: string | null
}

export interface AssistantState {
  phase:
    | 'idle'
    | 'pending'
    | 'proposal'
    | 'slides'
    | 'summary'
    | 'diagram'
    | 'insert'
    | 'edit'
    | 'reply'
    | 'failed'
    | 'dropped'
    | 'applied'
  requestId: string | null
  targetId: string | null
  turnId: string | null
  asked: string
  reply: string
  answer: string | null
  startedAt: number | null
  followup: boolean
  inThread: boolean
  proposal: string | null
  canApply: boolean
  applyNote: string | null
  failure: AssistantFailure | null
  comment: SentComment | null
  viaComment: boolean
  commentId: string | null
  slides: SlidesProposal | null
  appliedSlides: boolean
  appliedSummary: boolean
  transcript: TranscriptEntry[]
  liveEntry: number | null
  activeProposalTurnId: string | null
  chatStatus: ChatStatus
  saveNotice: boolean
  diagram: DiagramProposal | null
  appliedDiagram: boolean
  insertion: { placement: string } | null
  appliedInsert: boolean
  edit: EditProposal | null
  appliedEdit: boolean
  canInsertBelow: boolean
}

const IDLE: AssistantState = {
  phase: 'idle',
  requestId: null,
  targetId: null,
  turnId: null,
  asked: '',
  reply: '',
  answer: null,
  startedAt: null,
  followup: false,
  inThread: false,
  proposal: null,
  canApply: false,
  applyNote: null,
  failure: null,
  comment: null,
  viaComment: false,
  commentId: null,
  slides: null,
  appliedSlides: false,
  appliedSummary: false,
  transcript: [],
  liveEntry: null,
  activeProposalTurnId: null,
  chatStatus: 'idle',
  saveNotice: false,
  diagram: null,
  appliedDiagram: false,
  insertion: null,
  appliedInsert: false,
  edit: null,
  appliedEdit: false,
  canInsertBelow: false,
}

export interface AssistantStore {
  get: () => AssistantState
  subscribe: (listener: () => void) => () => void
  send: (
    ctx: EditorSlotContext,
    input: { action?: QuickAction; message?: string; comment?: CommentAsk },
  ) => void
  followUp: (ctx: EditorSlotContext, input: { action?: QuickAction; message?: string }) => void
  canFollowUp: (ctx: EditorSlotContext) => boolean
  observeSelection: (editor: Editor, reading: SelectionReading) => void
  endThread: (editor: Editor) => void
  loadChat: (ctx: EditorSlotContext) => void
  afterPublish: (ctx: EditorSlotContext) => void
  newConversation: (ctx: EditorSlotContext) => Promise<boolean>
  askFromHistory: (index: number) => string | null
  rewriteStatus: (editor: Editor) => 'live' | 'edited' | 'deleted' | 'none'
  askRewriteAgain: (ctx: EditorSlotContext) => void
  insertInstead: (ctx: EditorSlotContext) => void
  docChanged: (editor: Editor) => void
  syncThread: (ctx: EditorSlotContext) => void
  sendSlides: (ctx: EditorSlotContext) => void
  sendSummary: (ctx: EditorSlotContext) => void
  followUpSummary: (ctx: EditorSlotContext, input: { message?: string }) => void
  sendDiagram: (ctx: EditorSlotContext, input: { message?: string }) => void
  askDiagramAgain: (ctx: EditorSlotContext) => void
  askAgain: (ctx: EditorSlotContext) => void
  canRetry: () => boolean
  sendRouted: (ctx: EditorSlotContext, input: { message: string; onRefused?: () => void }) => void
  insertBelow: (ctx: EditorSlotContext) => void
  transacted: (transaction: Transaction) => void
  diagramLive: (ctx: EditorSlotContext) => boolean
  cancel: (editor: Editor) => void
  accept: (ctx: EditorSlotContext) => void
  reject: (ctx: EditorSlotContext) => void
  drop: (editor: Editor, message: string) => void
  reset: (editor: Editor) => void
}

let counter = 0

const OUTCOME_RETRY_DELAYS_MS = [500, 1500]

function shouldRetryOutcome(error: unknown): boolean {
  return isNetworkError(error) || (error instanceof ApiError && error.status >= 500)
}

function reportOutcome(
  ctx: EditorSlotContext,
  turnId: string | null,
  outcome: AssistOutcome,
  generation: number | null,
) {
  if (!turnId) return
  const attempt = async (retry: number): Promise<void> => {
    try {
      await (generation === null
        ? ctx.api.assistOutcome(ctx.workingCopyId, turnId, outcome)
        : ctx.api.assistOutcome(ctx.workingCopyId, turnId, outcome, generation))
    } catch (error) {
      const delay = OUTCOME_RETRY_DELAYS_MS[retry]
      if (delay === undefined || !shouldRetryOutcome(error)) return
      await new Promise((resolve) => setTimeout(resolve, delay))
      await attempt(retry + 1)
    }
  }
  void attempt(0)
}

function nextId(): string {
  counter += 1
  return `req-${Date.now().toString(36)}-${counter}`
}

function describe(error: unknown): AssistantFailure {
  if (error instanceof ChatUnavailable) {
    return {
      message: 'Could not load the conversation, so nothing was sent. Try again.',
      tone: 'warn',
    }
  }
  if (isNetworkError(error)) {
    return {
      message: `Could not reach ${currentBrand().full}. Check your connection and try again. If the request was already sent it may still count against your daily limit.`,
      tone: 'danger',
    }
  }
  const code = errorCode(error)
  const body = errorBody(error) as Record<string, unknown>
  if (code === 'daily_limit') {
    const resets = typeof body.resets_at === 'string' ? body.resets_at : undefined
    return {
      message: readableError(error, 'The assistant has reached its daily limit.'),
      tone: 'warn',
      resetsAt: resets,
    }
  }
  if (code === 'assist_in_progress') {
    return {
      message: `${currentBrand().full} is still working on an earlier request for this document. Wait for it, then ask again.`,
      tone: 'warn',
    }
  }
  if (code === 'stale_revision') {
    return {
      message: `The document changed while ${currentBrand().full} worked. Ask again.`,
      tone: 'warn',
    }
  }
  if (code === 'llm_not_configured') {
    return {
      message:
        'No AI model is configured on this instance. Ask an admin to set one in the AI settings.',
      tone: 'warn',
    }
  }
  if (code === 'llm_failed') {
    return {
      message:
        'The model did not answer. Try again in a moment. The request may still count against your daily limit.',
      tone: 'danger',
    }
  }
  if (code === 'proposal_rejected') {
    return {
      message: `${readableError(error, 'The proposal was refused.')} The request still counts against your daily limit.`,
      tone: 'danger',
    }
  }
  if (code === 'not_found') {
    return {
      message:
        'That comment is no longer open, so the proposal was not used. The request may still count against your daily limit.',
      tone: 'warn',
    }
  }
  if (error instanceof ApiError && (error.status === 404 || error.status === 403)) {
    return {
      message:
        'The assistant is not available for this document. It may be turned off, or you no longer have access.',
      tone: 'danger',
    }
  }
  return { message: readableError(error, 'The assistant request failed.'), tone: 'danger' }
}

function create(): AssistantStore {
  let state: AssistantState = IDLE
  let controller: AbortController | null = null
  const listeners = new Set<() => void>()

  let thread: Thread | null = null
  let held: AssistantState | null = null
  let lastRewrite: {
    first: AskInput
    last: AskInput
    routedMessage: string | null
    turns: HistoryTurn[]
  } | null = null

  let log: TranscriptEntry[] = []
  let lastAsked = ''
  let loggedFailure: AssistantFailure | null = null
  let chatGen: number | null = null
  let chatStatus: ChatStatus = 'idle'
  let loadPromise: Promise<number> | null = null
  let epoch = 0
  const turnGen = new Map<string, number>()
  const reportedTurns = new Set<string>()
  let clearedBelow = 0
  let lastCtx: EditorSlotContext | null = null
  let pendingSent: { seq: number; sent: number } | null = null
  let requestSeq = 0
  let saveNotice = false
  let displaced: { turnId: string; ctx: EditorSlotContext } | null = null

  const record = (
    instruction: string,
    reply: string,
    proposal: string | null,
    turnId: string | null,
    extra: {
      comment?: SentComment | null
      diagram?: DiagramProposal | null
      placement?: string | null
      summary?: boolean
      kind?: AssistChatTurn['kind']
    } = {},
  ) => {
    log = [
      ...log,
      {
        instruction,
        reply,
        proposal,
        failure: null,
        comment: extra.comment ?? null,
        diagram: extra.diagram ?? null,
        placement: extra.placement ?? null,
        summary: extra.summary ?? false,
        turnId,
        outcome: proposal === null ? null : 'open',
        ...(extra.kind ? { kind: extra.kind } : {}),
      },
    ]
    lastAsked = ''
  }

  const staleGen = (turnId: string | null | undefined) => {
    const g = turnId ? turnGen.get(turnId) : undefined
    return g !== undefined && g < clearedBelow
  }

  const report = (ctx: EditorSlotContext, turnId: string | null, requested: AssistOutcome) => {
    if (!turnId || reportedTurns.has(turnId)) return
    const outcome: AssistOutcome = staleGen(turnId) ? 'rejected' : requested
    reportedTurns.add(turnId)
    log = log.map((entry) =>
      entry.turnId === turnId && entry.outcome === 'open'
        ? { ...entry, outcome: OUTCOME_OF[outcome] }
        : entry,
    )
    reportOutcome(ctx, turnId, outcome, turnGen.get(turnId) ?? chatGen)
  }

  const kept = (turn: { saved?: boolean; save_failed?: boolean }) => {
    saveNotice = turn.save_failed === true
    return turn.saved !== false || turn.save_failed === true
  }

  const carriesProposal = (turn: { turn_id: string }): boolean => {
    const fields = turn as unknown as Record<string, unknown>
    return Boolean(
      fields.operation ||
      fields.insertion ||
      fields.figure_html ||
      fields.summary ||
      fields.edit ||
      (Array.isArray(fields.breaks) && fields.breaks.length > 0),
    )
  }

  const settleLate = (ctx: EditorSlotContext, turn: { turn_id: string }) => {
    if (staleGen(turn.turn_id) && carriesProposal(turn)) report(ctx, turn.turn_id, 'rejected')
  }

  const usable = (
    ctx: EditorSlotContext,
    turn: { saved?: boolean; save_failed?: boolean; turn_id: string },
  ): boolean => {
    lastCtx = ctx
    if (!kept(turn)) {
      dropUnsaved(ctx)
      return false
    }
    if (staleGen(turn.turn_id)) {
      discardStale(ctx, carriesProposal(turn) ? turn.turn_id : null)
      set({
        ...IDLE,
        phase: 'dropped',
        failure: { message: droppedUnsaved(currentBrand().full), tone: 'warn' },
      })
      return false
    }
    return true
  }

  const settleDisplaced = (how: AssistOutcome) => {
    if (!displaced) return
    const { turnId, ctx } = displaced
    displaced = null
    report(ctx, turnId, how)
  }

  const discardStale = (ctx: EditorSlotContext, answered: string | null) => {
    const ids = [answered, held?.turnId, hasOpenProposal() ? state.turnId : null]
    for (const id of new Set(ids)) if (id && staleGen(id)) report(ctx, id, 'rejected')
    abort()
    clearAll(ctx.editor)
  }

  const set = (incoming: AssistantState) => {
    let next = incoming
    if (
      lastCtx &&
      next.turnId &&
      next.phase !== 'pending' &&
      OPEN_PHASES.has(next.phase) &&
      staleGen(next.turnId)
    ) {
      const gone = next.turnId
      discardStale(lastCtx, gone)
      log = log.filter((entry) => entry.turnId !== gone)
      next = {
        ...IDLE,
        phase: 'dropped',
        failure: { message: droppedUnsaved(currentBrand().full), tone: 'warn' },
      }
    }
    if (next.failure) {
      if (next.failure !== loggedFailure) {
        log = [
          ...log,
          {
            instruction: lastAsked,
            reply: '',
            proposal: null,
            failure: next.failure,
            comment: null,
          },
        ]
        lastAsked = ''
      }
      loggedFailure = next.failure
    }
    if (next.phase === 'pending') {
      saveNotice = false
    } else if (displaced && !held && displaced.turnId !== next.turnId) {
      settleDisplaced(OPEN_PHASES.has(next.phase) ? 'superseded' : 'rejected')
    }
    const active = next.proposal !== null || next.phase === 'slides' ? next.turnId : null
    const live =
      active === null
        ? -1
        : log.map((entry) => entry.stored !== true && entry.turnId === active).lastIndexOf(true)
    state = {
      ...next,
      inThread: thread !== null,
      transcript: log,
      liveEntry: live >= 0 ? live : null,
      activeProposalTurnId: live >= 0 ? active : null,
      chatStatus,
      saveNotice,
    }
    for (const listener of Array.from(listeners)) listener()
  }

  const abort = () => {
    controller?.abort()
    controller = null
  }

  const fail = (failure: AssistantFailure) =>
    set({
      ...IDLE,
      phase: 'failed',
      failure,
      commentId: state.phase === 'pending' ? state.commentId : null,
    })

  interface EditContext {
    outline: Outline
    frontMatter: string
    mode: EditorMode
  }

  interface PendingEdit extends EditContext {
    operations: EditOperation[]
    generation: number
  }

  let pendingEdit: PendingEdit | null = null

  let pendingSlides: {
    doc: PmNode
    positions: number[]
    generation: number
    frontMatter: string
  } | null = null

  interface PendingSummary {
    doc: PmNode
    text: string
    position: number
    generation: number
    revision: number
    turns: HistoryTurn[]
  }

  let pendingSummary: PendingSummary | null = null

  interface PendingDiagram {
    doc: PmNode
    position: number
    from: number
    invalid: boolean
    generation: number
    revision: number
    figure: string
    markdown: string
    kind: AnchorKind
    edit: EditContext | null
  }

  interface Routed {
    snapshot: DocumentSnapshot | null
    edit: EditContext | null
    kind: AnchorKind
    position: number
    nearby: string
    onRefused?: () => void
  }

  let pendingDiagram: PendingDiagram | null = null
  let lastDiagram: { instruction: string; selection: string } | null = null
  let lastRouted: string | null = null
  let retryKind: 'routed' | 'diagram' | null = null
  let restoreOnCancel: { id: string; restore: () => void } | null = null
  let heldDiagram: PendingDiagram | null = null
  let holdsDiagram = false

  const clearAll = (editor: Editor) => {
    pendingSlides = null
    pendingSummary = null
    pendingDiagram = null
    heldDiagram = null
    holdsDiagram = false
    pendingEdit = null
    clearEdit(editor)
    clearSummary(editor)
    thread = null
    held = null
    clearTarget(editor)
    clearSlideBreaks(editor)
  }

  const endThread = () => {
    if (!thread) return
    thread = null
    set({ ...state })
  }

  const OPEN_PHASES: ReadonlySet<AssistantState['phase']> = new Set([
    'proposal',
    'insert',
    'diagram',
    'summary',
    'slides',
    'edit',
  ])

  const hasOpenProposal = () => OPEN_PHASES.has(state.phase) && state.turnId !== null

  const supersede = (ctx: EditorSlotContext) => {
    if (hasOpenProposal() && state.turnId) displaced = { turnId: state.turnId, ctx }
  }

  const storedEntry = (turn: AssistChatTurn): TranscriptEntry => ({
    instruction: turn.asked,
    reply: turn.answered,
    proposal: turn.proposal === '' ? null : turn.proposal,
    failure: null,
    comment: null,
    summary: turn.kind === 'summary',
    turnId: turn.turn_id,
    outcome: turn.outcome,
    stored: true,
    kind: turn.kind,
  })

  const newest = (): Promise<number> =>
    chatGen !== null
      ? Promise.resolve(chatGen)
      : (loadPromise ?? Promise.reject(new ChatUnavailable()))

  const startLoad = (ctx: EditorSlotContext, force: boolean): Promise<number> => {
    if (!force && loadPromise) return loadPromise
    epoch += 1
    const token = epoch
    chatGen = null
    chatStatus = 'loading'
    set({ ...state })
    const promise: Promise<number> = Promise.resolve()
      .then(() => ctx.api.assistChat(ctx.workingCopyId))
      .then(
        (chat) => {
          if (token !== epoch) return newest()
          loadPromise = null
          chatGen = chat.generation
          chatStatus = 'ready'
          const localEntries = log.filter((entry) => entry.stored !== true)
          const byId = new Map(
            localEntries.flatMap((entry) => (entry.turnId ? [[entry.turnId, entry] as const] : [])),
          )
          for (const item of chat.turns) {
            if (!turnGen.has(item.turn_id)) turnGen.set(item.turn_id, chat.generation)
          }
          const merged = chat.turns.map((item) => byId.get(item.turn_id) ?? storedEntry(item))
          const seen = new Set(chat.turns.map((item) => item.turn_id))
          log = [
            ...merged,
            ...localEntries.filter((entry) => !entry.turnId || !seen.has(entry.turnId)),
          ]
          if (!ctx.editor.isDestroyed) set({ ...state })
          return chat.generation
        },
        () => {
          if (token !== epoch) return newest()
          loadPromise = null
          chatStatus = 'failed'
          if (!ctx.editor.isDestroyed) set({ ...state })
          throw new ChatUnavailable()
        },
      )
    loadPromise = promise
    return promise
  }

  const bumpEpoch = () => {
    epoch += 1
    loadPromise = null
  }

  const sendWith = <T extends { turn_id: string }>(
    ctx: EditorSlotContext,
    call: (chat: { conversation_generation: number }) => Promise<T>,
  ): Promise<T> => {
    const go = (sent: number) => {
      requestSeq += 1
      const mine = requestSeq
      pendingSent = { seq: mine, sent }
      return call({ conversation_generation: sent })
        .then((turn) => {
          turnGen.set(turn.turn_id, sent)
          return turn
        })
        .finally(() => {
          if (pendingSent?.seq === mine) pendingSent = null
        })
    }
    return chatGen !== null ? go(chatGen) : (loadPromise ?? startLoad(ctx, false)).then(go)
  }

  const dropUnsaved = (ctx: EditorSlotContext) => {
    abort()
    clearAll(ctx.editor)
    log = []
    set({
      ...IDLE,
      phase: 'dropped',
      failure: { message: droppedUnsaved(currentBrand().full), tone: 'warn' },
    })
    void startLoad(ctx, true).catch(() => undefined)
  }

  interface BuiltEdit {
    turnId: string
    candidate: Candidate | null
    usable: boolean
    fresh: boolean
    reason: string
    operations: EditOperation[]
  }

  let editBuilt: BuiltEdit | null = null

  const buildEdit = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    turn: MessageTurn,
  ): BuiltEdit => {
    if (editBuilt && editBuilt.turnId === turn.turn_id) return editBuilt
    const context = data.edit
    const operations: EditOperation[] = turn.edit?.operations ?? []
    const candidate = context
      ? buildCandidate(context.outline.doc, operations, {
          parse: blockParser(ctx.editor),
          markdown: (index) => context.outline.blocks[index]?.markdown ?? '',
          serialize: (nodes) =>
            serializeContent(ctx.editor, {
              type: 'doc',
              content: nodes.map((node) => node.toJSON()),
            }).replace(/\n+$/, ''),
        })
      : null
    let reason = ''
    if (!candidate) reason = 'The document was not sent.'
    else if (!candidate.ok) reason = candidate.reason
    else if (!ctx.editHolds(candidate.doc)) {
      reason =
        'The editor cannot keep these changes exactly as written, so none of them can be applied.'
    }
    const fresh =
      !!context &&
      data.generation === ctx.getGeneration() &&
      (ctx.getFrontMatter?.() ?? '') === context.frontMatter &&
      (ctx.getMode?.() ?? 'document') === context.mode &&
      ctx.editor.state.doc.eq(context.outline.doc)
    editBuilt = {
      turnId: turn.turn_id,
      candidate,
      usable: reason === '',
      fresh,
      reason,
      operations,
    }
    return editBuilt
  }

  const editBlocked = (built: BuiltEdit, hasPrevious: boolean) =>
    !built.usable || (hasPrevious && !built.fresh)

  const rejectEdit = (
    ctx: EditorSlotContext,
    built: BuiltEdit,
    asked: string,
    turn: MessageTurn,
  ): AssistantFailure => {
    const shown =
      built.candidate && built.candidate.ok
        ? built.candidate.rows.map((row) => row.title).join('\n')
        : `Changes ${currentBrand().full} could not apply.`
    record(asked, '', shown, turn.turn_id, { kind: 'edit' })
    report(ctx, turn.turn_id, 'rejected')
    const why = built.usable
      ? `The document changed while ${currentBrand().full} worked. Ask again.`
      : built.reason
    return {
      message: `${why} Nothing was changed. The request still counts against your daily limit.`,
      tone: 'danger',
    }
  }

  const holdPrevious = (keep: AssistantState | null) => {
    held = keep
    heldDiagram = keep ? pendingDiagram : null
    holdsDiagram = keep !== null
  }

  const isReplacement = (turn: DiagramTurn | MessageTurn): boolean => {
    if (!('kind' in turn)) return Boolean(turn.figure_html)
    if (turn.kind === 'diagram') return Boolean(turn.figure_html)
    if (turn.kind === 'insert') return Boolean(turn.insertion?.markdown?.trim())
    return false
  }

  const keepOrRelease = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    asked: string,
    turn: DiagramTurn | MessageTurn,
  ): boolean => {
    if (!held) return false
    const built = 'kind' in turn && turn.kind === 'edit' ? buildEdit(ctx, data, turn) : null
    if (built ? !editBlocked(built, true) : isReplacement(turn)) {
      clearAll(ctx.editor)
      pendingDiagram = data
      return false
    }
    const previous = held
    held = null
    if (holdsDiagram) pendingDiagram = heldDiagram
    heldDiagram = null
    holdsDiagram = false
    displaced = null
    if (built && 'kind' in turn && turn.kind === 'edit') {
      set({ ...previous, answer: null, failure: rejectEdit(ctx, built, asked, turn) })
      return true
    }
    record(asked, turn.reply, null, turn.turn_id)
    set({ ...previous, answer: turn.reply, failure: null })
    return true
  }

  const restorePrevious = (error: unknown): boolean => {
    if (!held) return false
    const previous = held
    held = null
    if (holdsDiagram) pendingDiagram = heldDiagram
    heldDiagram = null
    holdsDiagram = false
    displaced = null
    set({ ...previous, failure: describe(error), answer: null })
    return true
  }

  const refuseSlides = (ctx: EditorSlotContext, note: string) => {
    pendingSlides = null
    clearSlideBreaks(ctx.editor)
    set({ ...state, canApply: false, applyNote: note })
  }

  const acceptSlides = (ctx: EditorSlotContext) => {
    const data = pendingSlides
    const editor = ctx.editor
    if (!data || state.phase !== 'slides' || editor.isDestroyed) return
    const previous = ctx.getFrontMatter()
    const next = withMode(previous, 'slides')
    if (next === null) {
      refuseSlides(
        ctx,
        `The document header is unusual, so ${currentBrand().full} could not switch the page to Slides. Nothing was changed.`,
      )
      return
    }
    if (
      data.generation !== ctx.getGeneration() ||
      ctx.getReadiness() !== 'ready' ||
      !editor.state.doc.eq(data.doc) ||
      previous !== data.frontMatter
    ) {
      refuseSlides(
        ctx,
        `The document changed since ${currentBrand().full} looked at it. Nothing was changed. Ask again.`,
      )
      return
    }
    if (!ctx.setFrontMatter(next)) {
      refuseSlides(
        ctx,
        `${currentBrand().full} could not switch the page to Slides. Nothing was changed.`,
      )
      return
    }
    if (ctx.insertSlideBreaks(data.positions) !== 'applied') {
      if (!ctx.setFrontMatter(previous)) {
        toast.error(
          'The page is now in Slides mode. Use the Document / Slides toggle to switch it back.',
        )
      }
      refuseSlides(
        ctx,
        `${currentBrand().full} could not apply the page breaks safely. Nothing in the text was changed.`,
      )
      return
    }
    pendingSlides = null
    clearSlideBreaks(editor)
    editor.view.focus()
    report(ctx, state.turnId, 'accepted')
    set({ ...IDLE, phase: 'applied', appliedSlides: true })
    toast.success('Split into slides. Undo removes the page breaks; the page stays in Slides mode.')
  }

  const refuseSummary = (ctx: EditorSlotContext, note: string) => {
    pendingSummary = null
    clearSummary(ctx.editor)
    set({ ...state, canApply: false, applyNote: note })
  }

  const summaryStale = (ctx: EditorSlotContext, data: PendingSummary) =>
    ctx.editor.isDestroyed ||
    data.generation !== ctx.getGeneration() ||
    !ctx.editor.state.doc.eq(data.doc)

  const acceptSummary = (ctx: EditorSlotContext) => {
    const data = pendingSummary
    const editor = ctx.editor
    if (!data || state.phase !== 'summary' || !state.canApply || state.proposal === null) return
    if (ctx.getReadiness() !== 'ready' || summaryStale(ctx, data)) {
      refuseSummary(ctx, 'The document changed — Ask again. Nothing was changed.')
      return
    }
    pendingSummary = null
    if (ctx.insertSummary(data.position, state.proposal) !== 'applied') {
      refuseSummary(
        ctx,
        `${currentBrand().full} could not add the summary safely. Nothing was changed.`,
      )
      return
    }
    pendingSummary = null
    clearSummary(editor)
    editor.view.focus()
    report(ctx, state.turnId, 'accepted')
    set({ ...IDLE, phase: 'applied', appliedSummary: true })
    toast.success('Summary added. Undo removes it.')
  }

  const diagramStale = (ctx: EditorSlotContext, data: PendingDiagram) =>
    ctx.editor.isDestroyed || data.generation !== ctx.getGeneration() || data.invalid

  const refuseDiagram = (note: string) => {
    pendingDiagram = null
    set({ ...state, canApply: false, applyNote: note })
  }

  const acceptDiagram = (ctx: EditorSlotContext) => {
    const data = pendingDiagram
    const editor = ctx.editor
    if (!data || state.phase !== 'diagram' || !state.canApply) return
    pendingDiagram = null
    if (ctx.getReadiness() !== 'ready' || diagramStale(ctx, data)) {
      refuseDiagram(
        `The document changed since ${currentBrand().full} drew this. Nothing was changed. Ask again.`,
      )
      return
    }
    if (ctx.insertDiagram(data.position, data.figure) !== 'applied') {
      refuseDiagram(`${currentBrand().full} could not add the drawing safely. Nothing was changed.`)
      return
    }
    editor.view.focus()
    report(ctx, state.turnId, 'accepted')
    set({ ...IDLE, phase: 'applied', appliedDiagram: true })
    toast.success('Diagram added. Undo removes it.')
  }

  const presentDiagram = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    id: string,
    asked: string,
    turn: { reply: string; turn_id: string; figure_html?: string | null },
  ) => {
    if (!turn.figure_html) {
      clearAll(ctx.editor)
      record(asked, turn.reply, null, turn.turn_id)
      set({ ...IDLE, phase: 'reply', requestId: id, asked, reply: turn.reply })
      return
    }
    const shown = parseFigure(turn.figure_html)
    if (shown === null) {
      clearAll(ctx.editor)
      fail({
        message: `The editor could not check the drawing ${currentBrand().full} returned, so nothing was added. The request still counts against your daily limit.`,
        tone: 'danger',
      })
      return
    }
    data.figure = turn.figure_html
    const proposal = { caption: shown.caption, src: shown.src }
    record(asked, turn.reply, shown.caption, turn.turn_id, { diagram: proposal })
    set({
      ...IDLE,
      phase: 'diagram',
      requestId: id,
      turnId: turn.turn_id,
      asked,
      reply: turn.reply,
      proposal: shown.caption,
      canApply: true,
      diagram: proposal,
    })
  }

  const presentInsert = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    id: string,
    asked: string,
    turn: { reply: string; turn_id: string; insertion?: { markdown: string } | null },
  ) => {
    const markdown = turn.insertion?.markdown ?? ''
    if (!markdown.trim()) {
      clearAll(ctx.editor)
      record(asked, turn.reply, null, turn.turn_id)
      set({ ...IDLE, phase: 'reply', requestId: id, asked, reply: turn.reply })
      return
    }
    data.markdown = markdown
    const placement = placementLabel(ctx.editor.state.doc, data.position, data.kind)
    record(asked, turn.reply, markdown, turn.turn_id, { placement })
    set({
      ...IDLE,
      phase: 'insert',
      requestId: id,
      turnId: turn.turn_id,
      asked,
      reply: turn.reply,
      proposal: markdown,
      canApply: true,
      insertion: { placement },
    })
  }

  const presentEdit = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    id: string,
    asked: string,
    turn: MessageTurn,
  ) => {
    const built = buildEdit(ctx, data, turn)
    const context = data.edit
    clearAll(ctx.editor)
    const candidate = built.candidate
    if (!built.usable || !context || !candidate || !candidate.ok) {
      fail(rejectEdit(ctx, built, asked, turn))
      return
    }
    const titles = candidate.rows.map((row) => row.title).join('\n')
    const fresh = built.fresh
    record(asked, turn.reply, titles, turn.turn_id, { kind: 'edit' })
    if (fresh) {
      showEdit(ctx.editor, candidate.marks, candidate.places)
      pendingEdit = { ...context, operations: built.operations, generation: data.generation }
    }
    set({
      ...IDLE,
      phase: 'edit',
      requestId: id,
      turnId: turn.turn_id,
      asked,
      reply: turn.reply,
      proposal: titles,
      canApply: fresh,
      applyNote: fresh
        ? null
        : `The document changed while ${currentBrand().full} worked. Ask again.`,
      edit: { rows: candidate.rows },
    })
  }

  const presentRouted = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    id: string,
    asked: string,
    turn: MessageTurn,
  ) => {
    if (turn.kind === 'edit') {
      presentEdit(ctx, data, id, asked, turn)
      return
    }
    if (turn.kind === 'diagram') {
      presentDiagram(ctx, data, id, asked, turn)
      return
    }
    if (turn.kind === 'insert') {
      presentInsert(ctx, data, id, asked, turn)
      return
    }
    clearAll(ctx.editor)
    if (turn.kind === 'rewrite') {
      fail({
        message: `${currentBrand().full} answered with a rewrite, but no text was selected. Nothing was changed.`,
        tone: 'warn',
      })
      return
    }
    record(asked, turn.reply, null, turn.turn_id)
    set({ ...IDLE, phase: 'reply', requestId: id, asked, reply: turn.reply })
  }

  const refuseEdit = (ctx: EditorSlotContext, note: string) => {
    pendingEdit = null
    clearEdit(ctx.editor)
    set({ ...state, canApply: false, applyNote: note })
  }

  const editStale = (ctx: EditorSlotContext, data: PendingEdit) =>
    ctx.editor.isDestroyed ||
    ctx.getReadiness() !== 'ready' ||
    data.generation !== ctx.getGeneration() ||
    (ctx.getFrontMatter?.() ?? '') !== data.frontMatter ||
    (ctx.getMode?.() ?? 'document') !== data.mode ||
    !ctx.editor.state.doc.eq(data.outline.doc)

  const acceptEdit = (ctx: EditorSlotContext) => {
    const data = pendingEdit
    const editor = ctx.editor
    if (!data || state.phase !== 'edit' || !state.canApply) return
    if (editStale(ctx, data)) {
      refuseEdit(
        ctx,
        `The document changed since ${currentBrand().full} looked at it. Nothing was changed. Ask again.`,
      )
      return
    }
    pendingEdit = null
    if (ctx.applyEdit(data.operations, data.outline.doc) !== 'applied') {
      refuseEdit(
        ctx,
        `${currentBrand().full} could not apply these changes safely. Nothing was changed.`,
      )
      return
    }
    clearEdit(editor)
    editor.view.focus()
    report(ctx, state.turnId, 'accepted')
    set({ ...IDLE, phase: 'applied', appliedEdit: true, commentId: state.commentId })
    toast.success('Changes applied. Undo reverts all of them at once.')
  }

  const acceptInsert = (ctx: EditorSlotContext) => {
    const data = pendingDiagram
    const editor = ctx.editor
    if (!data || state.phase !== 'insert' || !state.canApply) return
    pendingDiagram = null
    if (ctx.getReadiness() !== 'ready' || diagramStale(ctx, data)) {
      refuseDiagram(
        `The paragraph changed since ${currentBrand().full} wrote this. Nothing was changed. Ask again.`,
      )
      return
    }
    if (ctx.insertMarkdown(data.position, data.markdown) !== 'applied') {
      refuseDiagram(`${currentBrand().full} could not add the text safely. Nothing was changed.`)
      return
    }
    editor.view.focus()
    report(ctx, state.turnId, 'accepted')
    set({ ...IDLE, phase: 'applied', appliedInsert: true, commentId: state.commentId })
    toast.success('Added. Undo removes it.')
  }

  const runDiagram = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    instruction: string,
    selection: string,
    keep: AssistantState | null = null,
  ) => {
    const id = nextId()
    const asked = instruction ? `${DIAGRAM_LABEL}: ${instruction}` : DIAGRAM_LABEL
    lastAsked = asked
    holdPrevious(keep)
    pendingDiagram = data
    lastDiagram = { instruction, selection }
    retryKind = 'diagram'
    abort()
    controller = new AbortController()
    const mine = controller
    set({ ...IDLE, phase: 'pending', requestId: id, asked, startedAt: Date.now() })
    void sendWith(ctx, (chat) =>
      ctx.api.assistDiagram(
        ctx.workingCopyId,
        {
          instruction,
          context_markdown: nearbyText(data.doc, data.position),
          base_revision: data.revision,
          ...(selection ? { selection_markdown: selection } : {}),
          ...chat,
        },
        mine.signal,
      ),
    )
      .then((turn) => {
        if (state.requestId !== id || mine.signal.aborted) {
          settleLate(ctx, turn)
          return
        }
        if (!usable(ctx, turn)) return
        if (keepOrRelease(ctx, data, asked, turn)) return
        presentDiagram(ctx, data, id, asked, turn)
      })
      .catch((error: unknown) => {
        if (state.requestId !== id || mine.signal.aborted) return
        if (restorePrevious(error)) return
        clearAll(ctx.editor)
        fail(describe(error))
      })
  }

  const anchoredData = (
    ctx: EditorSlotContext,
    position: number,
    kind: AnchorKind,
    edit: EditContext | null = null,
  ) => {
    const editor = ctx.editor
    const block = anchorBlock(editor.state.doc, position)
    const data: PendingDiagram = {
      doc: editor.state.doc,
      position,
      from: block.from,
      invalid: false,
      generation: ctx.getGeneration(),
      revision: ctx.getRevision(),
      figure: '',
      markdown: '',
      kind,
      edit,
    }
    return data
  }

  const messageBody = (message: string, routed: Routed, revision: number) => ({
    message,
    ...(routed.edit
      ? { blocks: routed.edit.outline.blocks }
      : {
          document_snapshot: {
            markdown: routed.snapshot?.text ?? '',
            excluded: routed.snapshot?.excluded ?? [],
          },
        }),
    anchor_kind: routed.kind,
    base_revision: revision,
    nearby_context: routed.nearby,
  })

  const runRouted = (ctx: EditorSlotContext, message: string, routed: Routed) => {
    const data = anchoredData(ctx, routed.position, routed.kind, routed.edit)
    const keep = hasOpenProposal() ? state : null
    supersede(ctx)
    lastAsked = message
    if (!keep) clearAll(ctx.editor)
    const id = nextId()
    holdPrevious(keep)
    pendingDiagram = data
    abort()
    controller = new AbortController()
    const mine = controller
    set({ ...IDLE, phase: 'pending', requestId: id, asked: message, startedAt: Date.now() })
    void sendWith(ctx, (chat) =>
      ctx.api.assistMessage(
        ctx.workingCopyId,
        { ...messageBody(message, routed, data.revision), ...chat },
        mine.signal,
      ),
    )
      .then((turn) => {
        if (state.requestId !== id || mine.signal.aborted) {
          settleLate(ctx, turn)
          return
        }
        if (!usable(ctx, turn)) return
        if (keepOrRelease(ctx, data, message, turn)) return
        presentRouted(ctx, data, id, message, turn)
      })
      .catch((error: unknown) => {
        if (state.requestId !== id || mine.signal.aborted) return
        routed.onRefused?.()
        if (restorePrevious(error)) return
        clearAll(ctx.editor)
        fail(describe(error))
      })
  }

  const WAIT_SAVING = 'Wait until the document has finished saving, then ask again.'
  const routedTooLong = (brand: string) =>
    `This document is too long for ${brand} to read in one go. Select the part you want to change and ask again.`

  const dispatchRouted = (
    ctx: EditorSlotContext,
    input: { message: string; onRefused?: () => void },
  ) => {
    if (state.phase === 'pending') return
    retryKind = null
    const message = input.message.trim()
    if (!message) return
    if (Array.from(message).length > MAX_INSTRUCTION_CHARS) {
      fail({ message: TOO_LONG_INSTRUCTION, tone: 'warn' })
      return
    }
    if (ctx.getReadiness() !== 'ready') {
      fail({ message: WAIT_SAVING, tone: 'warn' })
      return
    }
    const editor = ctx.editor
    const marked = !editor.state.selection.empty
    const attempted = marked ? readSelection(editor) : null
    const reading = attempted && attempted.ok ? attempted : null
    const following = canFollowUp(ctx)
    const summaryData = state.phase === 'summary' && state.canApply ? pendingSummary : null
    if (summaryData && summaryStale(ctx, summaryData)) {
      refuseSummary(ctx, 'The document changed — Ask again. Nothing was changed.')
      return
    }
    const outline = buildBlocks(editor)
    let snapshot: DocumentSnapshot | null = null
    if (outline === null) {
      if (!reading && !following) {
        lastAsked = message
        set({ ...state, failure: { message: routedTooLong(currentBrand().full), tone: 'warn' } })
        return
      }
      snapshot = documentSnapshot(editor)
      if (Array.from(snapshot.text).length > maxDocumentChars()) {
        snapshot = { text: '', excluded: ['rest_of_document'] }
      }
    }
    lastRouted = message
    lastDiagram = null
    retryKind = 'routed'
    const routed: Routed = {
      snapshot,
      edit: outline
        ? {
            outline,
            frontMatter: ctx.getFrontMatter?.() ?? '',
            mode: ctx.getMode?.() ?? 'document',
          }
        : null,
      kind:
        marked || following ? 'after_selection' : anchorTouched(editor) ? 'after_cursor' : 'end',
      position: diagramAnchor(editor),
      nearby: nearbyText(editor.state.doc, diagramAnchor(editor)),
      onRefused: input.onRefused,
    }
    if (following) {
      ask(ctx, { message }, true, routed)
      return
    }
    if (summaryData) {
      lastAsked = message
      summaryData.revision = ctx.getRevision()
      runSummary(ctx, summaryData, message, state, routed)
      return
    }
    if (reading) {
      ask(ctx, { message }, false, routed)
      return
    }
    runRouted(ctx, message, routed)
  }

  const sendRouted = (
    ctx: EditorSlotContext,
    input: { message: string; onRefused?: () => void },
  ) => {
    const before = state.phase
    dispatchRouted(ctx, input)
    if (before !== 'pending' && state.phase !== 'pending') input.onRefused?.()
    else if (before !== 'pending' && input.onRefused && state.requestId !== null) {
      restoreOnCancel = { id: state.requestId, restore: input.onRefused }
    }
  }

  const beginDiagram = (ctx: EditorSlotContext, instruction: string, selection: string) => {
    const editor = ctx.editor
    const data = anchoredData(ctx, diagramAnchor(editor), 'after_cursor')
    const keep = hasOpenProposal() ? state : null
    supersede(ctx)
    if (!keep) clearAll(editor)
    runDiagram(ctx, data, instruction, selection, keep)
  }

  const SUMMARY_LABEL = 'Add a summary at the top'

  const runSummary = (
    ctx: EditorSlotContext,
    data: PendingSummary,
    message: string | null,
    previous: AssistantState | null,
    routed?: Routed,
  ) => {
    const id = nextId()
    const asked = message ?? SUMMARY_LABEL
    lastAsked = asked
    abort()
    controller = new AbortController()
    const mine = controller
    held = previous
    set({ ...IDLE, phase: 'pending', requestId: id, asked, startedAt: Date.now() })
    const history = message === null ? [] : fitHistory(data.turns)
    if (routed) pendingDiagram = anchoredData(ctx, routed.position, routed.kind, routed.edit)
    const call = sendWith<SummaryTurn | MessageTurn>(ctx, (chat) =>
      routed && message !== null
        ? ctx.api.assistMessage(
            ctx.workingCopyId,
            { ...messageBody(message, routed, data.revision), summary_history: history, ...chat },
            mine.signal,
          )
        : ctx.api.assistSummary(
            ctx.workingCopyId,
            {
              markdown: data.text,
              base_revision: data.revision,
              ...(message === null ? {} : { message, history }),
              ...chat,
            },
            mine.signal,
          ),
    )
    void call
      .then((turn) => {
        if (state.requestId !== id || mine.signal.aborted) {
          settleLate(ctx, turn)
          return
        }
        if (!usable(ctx, turn)) return
        if (ctx.editor.isDestroyed || data.generation !== ctx.getGeneration()) {
          held = null
          clearAll(ctx.editor)
          set({
            ...IDLE,
            phase: 'dropped',
            failure: {
              message: `The document was replaced while ${currentBrand().full} was working, so the summary was dropped. Ask again.`,
              tone: 'warn',
            },
          })
          return
        }
        held = null
        if (routed && pendingDiagram && 'kind' in turn && turn.kind === 'edit') {
          const built = buildEdit(ctx, pendingDiagram, turn)
          if (editBlocked(built, previous !== null)) {
            const failure = rejectEdit(ctx, built, asked, turn)
            pendingDiagram = null
            if (previous) {
              set({ ...previous, answer: null, failure })
              return
            }
            clearAll(ctx.editor)
            fail(failure)
            return
          }
        }
        if (
          routed &&
          pendingDiagram &&
          'kind' in turn &&
          (turn.kind === 'insert' ||
            turn.kind === 'diagram' ||
            turn.kind === 'rewrite' ||
            turn.kind === 'edit')
        ) {
          const anchored = pendingDiagram
          if (previous) report(ctx, previous.turnId, 'superseded')
          pendingSummary = null
          clearSummary(ctx.editor)
          presentRouted(ctx, anchored, id, asked, turn)
          return
        }
        pendingDiagram = null
        const summaryText =
          'kind' in turn ? (turn.kind === 'summary' ? (turn.summary ?? '') : '') : turn.summary
        const fresh = ctx.editor.state.doc.eq(data.doc)
        if (!summaryText) {
          if (previous) {
            data.turns.push({
              instruction: asked,
              reply: turn.reply,
              proposal_markdown: previous.proposal ?? '',
              turn_id: turn.turn_id,
            })
            pendingSummary = data
            record(asked, turn.reply, null, turn.turn_id)
            set({ ...previous, answer: turn.reply, failure: null })
            return
          }
          clearAll(ctx.editor)
          record(asked, turn.reply, null, turn.turn_id)
          set({ ...IDLE, phase: 'reply', requestId: id, asked, reply: turn.reply })
          return
        }
        data.turns.push({
          instruction: asked,
          reply: turn.reply,
          proposal_markdown: summaryText,
          turn_id: turn.turn_id,
        })
        if (previous) report(ctx, previous.turnId, 'superseded')
        record(asked, turn.reply, summaryText, turn.turn_id, { summary: true })
        pendingSummary = data
        if (fresh) showSummary(ctx.editor, data.position, summaryText)
        set({
          ...IDLE,
          phase: 'summary',
          requestId: id,
          turnId: turn.turn_id,
          asked,
          reply: turn.reply,
          proposal: summaryText,
          canApply: fresh,
          applyNote: fresh
            ? null
            : `The document changed while ${currentBrand().full} worked — Ask again.`,
        })
      })
      .catch((error: unknown) => {
        if (state.requestId !== id || mine.signal.aborted) return
        routed?.onRefused?.()
        held = null
        if (previous) {
          set({ ...previous, failure: describe(error), answer: null })
          return
        }
        clearAll(ctx.editor)
        fail(describe(error))
      })
  }

  const askLabel = (input: { action?: QuickAction; message?: string }, comment: boolean) =>
    comment
      ? 'Fix this comment'
      : input.action
        ? (QUICK_ACTIONS.find((item) => item.value === input.action)?.label ?? '')
        : (input.message ?? '')

  const threadLive = (ctx: EditorSlotContext, t: Thread) =>
    thread === t && !ctx.editor.isDestroyed && t.generation === ctx.getGeneration()

  const canFollowUp = (ctx: EditorSlotContext) => {
    if (!thread || state.phase !== 'proposal' || !threadLive(ctx, thread)) return false
    const target = currentTarget(ctx.editor)
    return Boolean(target && target.id === thread.id && targetFresh(ctx.editor, target))
  }

  const ask = (
    ctx: EditorSlotContext,
    input: AskInput,
    follow: boolean,
    routed?: Routed,
    seed?: HistoryTurn[],
  ) => {
    if (state.phase === 'pending') return
    const message = input.message?.trim()
    const comment = input.comment
    if (!input.action && !message && !comment) return
    lastAsked = askLabel(input, Boolean(comment))
    let t: Thread
    let previous: AssistantState | null = null
    if (follow) {
      if (!thread || !canFollowUp(ctx)) return
      if (ctx.getReadiness() !== 'ready') {
        set({
          ...state,
          failure: {
            message: 'Wait until the document has finished saving, then ask again.',
            tone: 'warn',
          },
        })
        return
      }
      t = thread
      previous = state
      if (routed) pendingDiagram = anchoredData(ctx, routed.position, routed.kind, routed.edit)
    } else {
      const reading = comment?.range
        ? readRange(ctx.editor, comment.range.from, comment.range.to)
        : readSelection(ctx.editor)
      if (!reading.ok) {
        fail({ message: reading.reason, tone: 'warn' })
        return
      }
      if (ctx.getReadiness() !== 'ready') {
        fail({
          message: 'Wait until the document has finished saving, then ask again.',
          tone: 'warn',
        })
        return
      }
      const started = readSelection(ctx.editor)
      supersede(ctx)
      clearAll(ctx.editor)
      t = {
        id: nextId(),
        kind: reading.kind,
        markdown: reading.markdown,
        context: reading.context,
        generation: ctx.getGeneration(),
        commentId: comment?.id ?? null,
        turns: seed ? [...seed] : [],
        seen: selectionKey(ctx.editor, started),
      }
      beginTarget(ctx, { id: t.id, kind: reading.kind, from: reading.from, to: reading.to })
      thread = t
      if (routed) pendingDiagram = anchoredData(ctx, routed.position, routed.kind, routed.edit)
    }
    const id = nextId()
    const asked = askLabel(input, Boolean(comment))
    const revision = ctx.getRevision()
    if (follow && lastRewrite) {
      lastRewrite = { ...lastRewrite, last: input, turns: t.turns }
    } else {
      const seeded = seed ? lastRewrite : null
      lastRewrite = {
        first: seeded ? seeded.first : input,
        last: input,
        routedMessage: seeded ? seeded.routedMessage : routed && message ? message : null,
        turns: t.turns,
      }
    }
    abort()
    controller = new AbortController()
    const mine = controller
    held = previous
    set({
      ...(previous ?? IDLE),
      phase: 'pending',
      requestId: id,
      targetId: t.id,
      asked,
      startedAt: Date.now(),
      followup: follow,
      failure: null,
      answer: null,
      viaComment: t.commentId !== null,
      commentId: t.commentId,
    })
    const history = follow || seed ? fitHistory(t.turns) : []
    const request = comment
      ? { action: 'comment' as const, comment_id: comment.id }
      : {
          ...(input.action ? { action: input.action } : { message }),
          ...(t.commentId ? { comment_id: t.commentId } : {}),
        }
    const call = sendWith<AssistTurn | MessageTurn>(ctx, (chat) =>
      routed && message
        ? ctx.api.assistMessage(
            ctx.workingCopyId,
            {
              ...messageBody(message, routed, revision),
              selection: { markdown: t.markdown, context: t.context },
              ...(history.length > 0 ? { history } : {}),
              ...chat,
            },
            mine.signal,
          )
        : ctx.api.assist(
            ctx.workingCopyId,
            {
              ...request,
              ...(history.length > 0 ? { history } : {}),
              selection: { markdown: t.markdown, context: t.context },
              base_revision: revision,
              ...chat,
            },
            mine.signal,
          ),
    )
    void call
      .then((turn) => {
        if (state.requestId !== id || mine.signal.aborted) {
          settleLate(ctx, turn)
          return
        }
        if (!usable(ctx, turn)) return
        if (routed && pendingDiagram && 'kind' in turn && turn.kind === 'edit') {
          const built = buildEdit(ctx, pendingDiagram, turn)
          if (editBlocked(built, previous !== null)) {
            const failure = rejectEdit(ctx, built, asked, turn)
            pendingDiagram = null
            held = null
            if (previous) {
              set({ ...previous, answer: null, failure })
              return
            }
            thread = null
            clearAll(ctx.editor)
            fail(failure)
            return
          }
        }
        if (
          routed &&
          pendingDiagram &&
          'kind' in turn &&
          turn.kind !== 'rewrite' &&
          turn.kind !== 'reply'
        ) {
          const data = pendingDiagram
          if (previous) report(ctx, previous.turnId, 'superseded')
          thread = null
          held = null
          clearTarget(ctx.editor)
          presentRouted(ctx, data, id, asked, turn)
          return
        }
        const target = currentTarget(ctx.editor)
        if (!target || target.id !== t.id || target.generation !== ctx.getGeneration()) {
          clearAll(ctx.editor)
          set({
            ...IDLE,
            phase: 'dropped',
            failure: {
              message: `The document was replaced while ${currentBrand().full} was working, so the proposal was dropped. Ask again.`,
              tone: 'warn',
            },
          })
          return
        }
        held = null
        pendingDiagram = null
        const sentComment = 'comment' in turn ? turn.comment : null
        const markdown = turn.operation?.markdown ?? null
        if (markdown === null) {
          if (previous) {
            t.turns.push({
              instruction: asked,
              reply: turn.reply,
              proposal_markdown: previous.proposal ?? '',
              turn_id: turn.turn_id,
            })
            record(asked, turn.reply, null, turn.turn_id, { comment: sentComment ?? null })
            set({ ...previous, answer: turn.reply, failure: null })
            return
          }
          clearAll(ctx.editor)
          record(asked, turn.reply, null, turn.turn_id, { comment: sentComment ?? null })
          set({
            ...IDLE,
            phase: 'reply',
            requestId: id,
            asked,
            reply: turn.reply,
            comment: sentComment ?? null,
            viaComment: Boolean(comment),
            commentId: t.commentId,
          })
          return
        }
        t.turns.push({
          instruction: asked,
          reply: turn.reply,
          proposal_markdown: markdown,
          turn_id: turn.turn_id,
        })
        if (previous) report(ctx, previous.turnId, 'superseded')
        record(asked, turn.reply, markdown, turn.turn_id, { comment: sentComment ?? null })
        fillTarget(ctx.editor, t.id, markdown)
        const fits = fitsTarget(ctx.editor, t.kind, markdown)
        set({
          ...IDLE,
          phase: 'proposal',
          requestId: id,
          targetId: t.id,
          turnId: turn.turn_id,
          asked,
          reply: turn.reply,
          comment: sentComment ?? null,
          viaComment: t.commentId !== null,
          commentId: t.commentId,
          proposal: markdown,
          canApply: fits,
          canInsertBelow: !fits,
          applyNote: fits
            ? null
            : 'This proposal changes the structure of the text, so it cannot replace the selection in place. You can add it below the selection instead.',
        })
      })
      .catch((error: unknown) => {
        if (state.requestId !== id || mine.signal.aborted) return
        routed?.onRefused?.()
        held = null
        if (previous) {
          set({ ...previous, failure: describe(error), answer: null })
          return
        }
        clearAll(ctx.editor)
        fail(describe(error))
      })
  }

  const askAgain = (ctx: EditorSlotContext) => {
    if (state.phase === 'pending') return
    if (lastRouted !== null) {
      sendRouted(ctx, { message: lastRouted })
      return
    }
    if (lastDiagram === null) return
    if (ctx.getReadiness() !== 'ready') {
      fail({ message: WAIT_SAVING, tone: 'warn' })
      return
    }
    beginDiagram(ctx, lastDiagram.instruction, lastDiagram.selection)
  }

  const rewriteStatus = (editor: Editor): 'live' | 'edited' | 'deleted' | 'none' => {
    if (state.phase !== 'proposal') return 'none'
    const target = currentTarget(editor)
    if (!target || target.id !== state.targetId) return 'none'
    if (target.gone) return 'deleted'
    return targetFresh(editor, target) ? 'live' : 'edited'
  }

  const insertProposal = (ctx: EditorSlotContext, mode: 'below' | 'instead') => {
    const editor = ctx.editor
    if (state.phase !== 'proposal' || state.proposal === null) return
    const status = rewriteStatus(editor)
    const target = currentTarget(editor)
    if (!target) return
    if (mode === 'below' ? !state.canInsertBelow || status !== 'live' : status !== 'deleted') return
    const note = (applyNote: string) => set({ ...state, canInsertBelow: false, applyNote })
    if (ctx.getReadiness() !== 'ready') {
      set({ ...state, failure: { message: WAIT_SAVING, tone: 'warn' } })
      return
    }
    const doc = editor.state.doc
    const position = blockEnd(
      doc,
      Math.min(mode === 'below' ? target.to : target.from, doc.content.size),
    )
    if (ctx.insertMarkdown(position, state.proposal) !== 'applied') {
      note(`${currentBrand().full} could not add this safely. Copy the proposal instead.`)
      return
    }
    report(ctx, state.turnId, 'accepted')
    thread = null
    clearTarget(editor)
    editor.view.focus()
    set({ ...IDLE, phase: 'applied', appliedInsert: true, commentId: state.commentId })
    toast.success(
      mode === 'below'
        ? 'Added below the selection. Undo removes it.'
        : 'Added where the text was. Undo removes it.',
    )
  }

  const askRewriteAgain = (ctx: EditorSlotContext) => {
    const editor = ctx.editor
    const target = currentTarget(editor)
    const previous = lastRewrite
    if (state.phase === 'pending' || !previous || !target || rewriteStatus(editor) !== 'edited')
      return
    retryKind = null
    if (ctx.getReadiness() !== 'ready') {
      set({ ...state, failure: { message: WAIT_SAVING, tone: 'warn' } })
      return
    }
    const reading = readRange(editor, target.from, target.to)
    if (!reading.ok) {
      set({ ...state, failure: { message: reading.reason, tone: 'warn' } })
      return
    }
    editor.commands.setTextSelection({ from: target.from, to: target.to })
    const single = previous.turns.length <= 1
    const base = single ? previous.first : previous.last
    const input: AskInput = base.comment
      ? { ...base, comment: { id: base.comment.id, range: null } }
      : base
    if (single && previous.routedMessage !== null) {
      sendRouted(ctx, { message: previous.routedMessage })
      return
    }
    ask(ctx, input, false, undefined, single ? undefined : previous.turns.slice(0, -1))
  }

  const self: AssistantStore = {
    get: () => state,
    subscribe: (listener) => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    send: (ctx, input) => {
      if (state.phase === 'pending') return
      retryKind = null
      ask(ctx, input, false)
    },
    followUp: (ctx, input) => {
      if (state.phase === 'pending') return
      retryKind = null
      ask(ctx, input, true)
    },
    canRetry: () => state.phase === 'failed' && retryKind !== null,
    canFollowUp,
    observeSelection: (editor, reading) => {
      if (!thread) return
      const key = selectionKey(editor, reading)
      if (key === null || key === thread.seen) return
      const target = currentTarget(editor)
      if (reading.ok && target && target.from === reading.from && target.to === reading.to) {
        thread.seen = key
        return
      }
      endThread()
    },
    endThread: () => endThread(),
    loadChat: (ctx) => {
      if (chatGen === null) void startLoad(ctx, false).catch(() => undefined)
    },
    afterPublish: (ctx) => {
      abort()
      retryKind = null
      restoreOnCancel = null
      clearAll(ctx.editor)
      log = []
      lastAsked = ''
      loggedFailure = null
      chatGen = null
      bumpEpoch()
      set(IDLE)
      void startLoad(ctx, true).catch(() => undefined)
    },
    newConversation: async (ctx) => {
      retryKind = null
      let cleared: number
      try {
        cleared = (await ctx.api.clearAssistChat(ctx.workingCopyId)).generation
      } catch {
        toast.error('Could not start a new conversation. Try again.')
        return false
      }
      clearedBelow = Math.max(clearedBelow, cleared)
      lastCtx = ctx
      const stale = (turnId: string | null | undefined) =>
        !turnId || (turnGen.get(turnId) ?? -1) < cleared
      if (state.phase === 'pending' && pendingSent && pendingSent.sent < cleared) {
        discardStale(ctx, null)
        restoreOnCancel = null
        set(IDLE)
      } else if (hasOpenProposal() && stale(state.turnId)) {
        discardStale(ctx, null)
        restoreOnCancel = null
        set(IDLE)
      }
      log = log.filter((entry) => entry.stored !== true && !stale(entry.turnId))
      set({ ...state })
      void startLoad(ctx, true).catch(() => undefined)
      return true
    },
    askFromHistory: (index) => {
      const entry = log[index]
      if (!entry || entry.stored !== true) return null
      if (entry.kind === 'slides' || entry.kind === 'summary') return null
      return (
        QUICK_ACTIONS.find((item) => item.value === entry.instruction)?.label ?? entry.instruction
      )
    },
    rewriteStatus,
    askRewriteAgain,
    insertInstead: (ctx) => insertProposal(ctx, 'instead'),
    syncThread: (ctx) => {
      if (thread && state.phase === 'proposal' && !canFollowUp(ctx)) endThread()
    },
    docChanged: (editor) => {
      if (pendingEdit && state.phase === 'edit' && !editor.state.doc.eq(pendingEdit.outline.doc)) {
        pendingEdit = null
        set({ ...state, canApply: false, applyNote: 'The document changed. Ask again.' })
      }
      if (pendingSummary && state.phase === 'summary' && !editor.state.doc.eq(pendingSummary.doc)) {
        clearSummary(editor)
        set({ ...state, canApply: false, applyNote: 'The document changed — Ask again.' })
      }
      if (!thread || state.phase === 'pending') return
      thread = null
      set({ ...state })
    },
    sendSlides: (ctx) => {
      if (state.phase === 'pending') return
      retryKind = null
      lastAsked = 'Split into slides'
      if (ctx.getReadiness() !== 'ready') {
        fail({
          message: 'Wait until the document has finished saving, then ask again.',
          tone: 'warn',
        })
        return
      }
      const doc = ctx.editor.state.doc
      const outline = buildOutline(doc)
      if (!outline.ok) {
        fail({ message: outline.reason, tone: 'warn' })
        return
      }
      const id = nextId()
      const revision = ctx.getRevision()
      const generation = ctx.getGeneration()
      const frontMatter = ctx.getFrontMatter()
      supersede(ctx)
      clearAll(ctx.editor)
      abort()
      controller = new AbortController()
      const mine = controller
      set({
        ...IDLE,
        phase: 'pending',
        requestId: id,
        asked: 'Split into slides',
        startedAt: Date.now(),
      })
      void sendWith(ctx, (chat) =>
        ctx.api.assistSlides(
          ctx.workingCopyId,
          { blocks: outline.blocks, base_revision: revision, ...chat },
          mine.signal,
        ),
      )
        .then((turn) => {
          if (state.requestId !== id || mine.signal.aborted) {
            settleLate(ctx, turn)
            return
          }
          if (!usable(ctx, turn)) return
          if (ctx.editor.isDestroyed || generation !== ctx.getGeneration()) {
            set({
              ...IDLE,
              phase: 'dropped',
              failure: {
                message: `The document was replaced while ${currentBrand().full} was working, so the proposal was dropped. Ask again.`,
                tone: 'warn',
              },
            })
            return
          }
          if (turn.breaks.length === 0) {
            record(state.asked, turn.reply, null, turn.turn_id)
            set({ ...IDLE, phase: 'reply', requestId: id, asked: state.asked, reply: turn.reply })
            return
          }
          const positions = turn.breaks.map((index) => outline.starts[index] ?? -1)
          record(
            state.asked,
            turn.reply,
            slidesSummary(turn.slides, turn.breaks.length),
            turn.turn_id,
          )
          if (!ctx.editor.state.doc.eq(doc)) {
            set({
              ...IDLE,
              phase: 'slides',
              requestId: id,
              turnId: turn.turn_id,
              asked: state.asked,
              reply: turn.reply,
              canApply: false,
              slides: { breaks: turn.breaks.length, slides: turn.slides },
              applyNote: `The document changed while ${currentBrand().full} worked, so these page breaks no longer fit.`,
            })
            return
          }
          pendingSlides = { doc, positions, generation, frontMatter }
          showSlideBreaks(ctx.editor, positions)
          set({
            ...IDLE,
            phase: 'slides',
            requestId: id,
            turnId: turn.turn_id,
            asked: state.asked,
            reply: turn.reply,
            canApply: true,
            slides: { breaks: turn.breaks.length, slides: turn.slides },
          })
        })
        .catch((error: unknown) => {
          if (state.requestId !== id || mine.signal.aborted) return
          fail(describe(error))
        })
    },
    sendSummary: (ctx) => {
      if (state.phase === 'pending') return
      retryKind = null
      lastAsked = SUMMARY_LABEL
      if (ctx.getReadiness() !== 'ready') {
        fail({
          message: 'Wait until the document has finished saving, then ask again.',
          tone: 'warn',
        })
        return
      }
      const body = documentText(ctx.editor)
      if (!body.ok) {
        fail({ message: body.reason, tone: 'warn' })
        return
      }
      const data: PendingSummary = {
        doc: ctx.editor.state.doc,
        text: body.text,
        position: summaryPosition(ctx.editor.state.doc, ctx.getMode?.() ?? 'document'),
        generation: ctx.getGeneration(),
        revision: ctx.getRevision(),
        turns: [],
      }
      supersede(ctx)
      clearAll(ctx.editor)
      runSummary(ctx, data, null, null)
    },
    followUpSummary: (ctx, input) => {
      if (state.phase === 'pending') return
      retryKind = null
      const message = input.message?.trim()
      const data = pendingSummary
      if (!message || !data || state.phase !== 'summary' || !state.canApply) return
      lastAsked = message
      if (ctx.getReadiness() !== 'ready') {
        set({
          ...state,
          failure: {
            message: 'Wait until the document has finished saving, then ask again.',
            tone: 'warn',
          },
        })
        return
      }
      if (summaryStale(ctx, data)) {
        refuseSummary(
          ctx,
          `The document changed since ${currentBrand().full} looked at it. Nothing was changed. Ask again.`,
        )
        return
      }
      data.revision = ctx.getRevision()
      runSummary(ctx, data, message, state)
    },
    sendDiagram: (ctx, input) => {
      if (state.phase === 'pending') return
      retryKind = null
      if (ctx.getReadiness() !== 'ready') {
        fail({
          message: 'Wait until the document has finished saving, then ask again.',
          tone: 'warn',
        })
        return
      }
      const editor = ctx.editor
      const instruction = (input.message ?? '').trim()
      let selection = ''
      if (!editor.state.selection.empty) {
        const reading = readSelection(editor)
        if (!reading.ok) {
          fail({ message: reading.reason, tone: 'warn' })
          return
        }
        selection = reading.markdown
      }
      if (Array.from(instruction).length > MAX_INSTRUCTION_CHARS) {
        fail({ message: TOO_LONG_INSTRUCTION, tone: 'warn' })
        return
      }
      if (!instruction && !selection) {
        fail({ message: NEEDS_SUBJECT, tone: 'warn' })
        return
      }
      lastRouted = null
      beginDiagram(ctx, instruction, selection)
    },
    askDiagramAgain: (ctx) => askAgain(ctx),
    askAgain: (ctx) => askAgain(ctx),
    sendRouted,
    insertBelow: (ctx) => insertProposal(ctx, 'below'),
    transacted: (transaction) => {
      if (!transaction.docChanged) return
      for (const tracked of [pendingDiagram, heldDiagram]) {
        if (tracked === null) continue
        const next = followAnchor(
          { from: tracked.from, to: tracked.position, invalid: tracked.invalid },
          transaction,
          tracked.kind === 'end',
        )
        tracked.from = next.from
        tracked.position = next.to
        tracked.invalid = next.invalid
      }
    },
    diagramLive: (ctx) => pendingDiagram !== null && !diagramStale(ctx, pendingDiagram),
    cancel: (editor) => {
      lastAsked = ''
      if (restoreOnCancel && state.phase === 'pending' && state.requestId === restoreOnCancel.id) {
        restoreOnCancel.restore()
      }
      restoreOnCancel = null
      abort()
      const previous = held
      held = null
      if (previous && state.phase === 'pending') {
        if (holdsDiagram) pendingDiagram = heldDiagram
        heldDiagram = null
        holdsDiagram = false
        displaced = null
        set(previous)
        return
      }
      clearAll(editor)
      set(IDLE)
    },
    accept: (ctx) => {
      lastCtx = ctx
      if (hasOpenProposal() && staleGen(state.turnId)) {
        set({ ...state })
        return
      }
      if (state.phase === 'slides') {
        acceptSlides(ctx)
        return
      }
      if (state.phase === 'summary') {
        acceptSummary(ctx)
        return
      }
      if (state.phase === 'diagram') {
        acceptDiagram(ctx)
        return
      }
      if (state.phase === 'insert') {
        acceptInsert(ctx)
        return
      }
      if (state.phase === 'edit') {
        acceptEdit(ctx)
        return
      }
      if (state.phase !== 'proposal' || !state.targetId || !state.canApply) return
      const target = currentTarget(ctx.editor)
      const sizeBefore = ctx.editor.state.doc.content.size
      const result = acceptTarget(ctx, state.targetId)
      if (result === 'applied') {
        if (target && !ctx.editor.isDestroyed) {
          const { doc, tr } = ctx.editor.state
          const end = Math.max(
            0,
            Math.min(doc.content.size, target.to + doc.content.size - sizeBefore),
          )
          ctx.editor.view.dispatch(
            tr.setSelection(Selection.near(doc.resolve(end), -1)).setMeta('addToHistory', false),
          )
          ctx.editor.view.focus()
        }
        report(ctx, state.turnId, 'accepted')
        const viaComment = state.viaComment
        const commentId = state.commentId
        thread = null
        set({ ...IDLE, phase: 'applied', viaComment, commentId })
        toast.success('Applied. Undo brings the original text back.')
        return
      }
      set({
        ...state,
        canApply: false,
        applyNote: `${currentBrand().full} could not apply this safely because the text or the document changed. Copy the proposal instead.`,
      })
    },
    reject: (ctx) => {
      if (hasOpenProposal()) report(ctx, state.turnId, 'rejected')
      clearAll(ctx.editor)
      set(IDLE)
    },
    drop: (editor, message) => {
      if (
        state.phase === 'idle' &&
        !currentTarget(editor) &&
        !slideBreaksShown(editor) &&
        !summaryShown(editor)
      )
        return
      abort()
      lastAsked = ''
      clearAll(editor)
      set({ ...IDLE, phase: 'dropped', failure: { message, tone: 'warn' } })
    },
    reset: (editor) => {
      retryKind = null
      log = []
      chatGen = null
      bumpEpoch()
      displaced = null
      lastAsked = ''
      abort()
      clearAll(editor)
      set(IDLE)
    },
  }
  return self
}

const stores = new WeakMap<Editor, AssistantStore>()

export function storeFor(editor: Editor): AssistantStore {
  let store = stores.get(editor)
  if (!store) {
    const created = create()
    store = created
    stores.set(editor, created)
    editor.on('update', () => created.docChanged(editor))
    editor.on('transaction', ({ transaction }) => created.transacted(transaction))
    editor.on('destroy', () => created.reset(editor))
  }
  return store
}
