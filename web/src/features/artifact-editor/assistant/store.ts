import type { Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Selection, type Transaction } from '@tiptap/pm/state'
import { ApiError } from '../../../api/errors'
import { toast } from '../../../patterns/toast'
import {
  type AssistOutcome,
  type AssistTurn,
  errorBody,
  errorCode,
  isNetworkError,
  type MessageTurn,
  type SummaryTurn,
  readableError,
} from '../api'
import { parseFigure } from '../diagramSvg'
import { withMode } from '../frontMatter'
import type { EditorSlotContext } from '../slots'
import { summaryPosition } from '../transaction'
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

export interface TranscriptEntry {
  instruction: string
  reply: string
  proposal: string | null
  failure: AssistantFailure | null
  comment: SentComment | null
  diagram?: DiagramProposal | null
  placement?: string | null
  summary?: boolean
}

export interface SlidesProposal {
  breaks: number
  slides: number
}

export interface DiagramProposal {
  caption: string
  src: string
}

export interface HistoryTurn {
  instruction: string
  reply: string
  proposal_markdown: string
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
  slides: SlidesProposal | null
  appliedSlides: boolean
  appliedSummary: boolean
  transcript: TranscriptEntry[]
  liveEntry: number | null
  diagram: DiagramProposal | null
  appliedDiagram: boolean
  insertion: { placement: string } | null
  appliedInsert: boolean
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
  slides: null,
  appliedSlides: false,
  appliedSummary: false,
  transcript: [],
  liveEntry: null,
  diagram: null,
  appliedDiagram: false,
  insertion: null,
  appliedInsert: false,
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

function reportOutcome(ctx: EditorSlotContext, turnId: string | null, outcome: AssistOutcome) {
  if (!turnId) return
  const attempt = async (retry: number): Promise<void> => {
    try {
      await ctx.api.assistOutcome(ctx.workingCopyId, turnId, outcome)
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
  if (isNetworkError(error)) {
    return {
      message:
        'Could not reach Agnes. Check your connection and try again. If the request was already sent it may still count against your daily limit.',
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
      message:
        'Agnes is still working on an earlier request for this document. Wait for it, then ask again.',
      tone: 'warn',
    }
  }
  if (code === 'stale_revision') {
    return {
      message: 'The document changed while Agnes worked. Ask again.',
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

  const record = (
    instruction: string,
    reply: string,
    proposal: string | null,
    comment: SentComment | null = null,
    diagram: DiagramProposal | null = null,
    placement: string | null = null,
    summary = false,
  ) => {
    log = [
      ...log,
      { instruction, reply, proposal, failure: null, comment, diagram, placement, summary },
    ]
    lastAsked = ''
  }

  const set = (next: AssistantState) => {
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
    const live =
      next.proposal !== null ? log.map((entry) => entry.proposal !== null).lastIndexOf(true) : -1
    state = {
      ...next,
      inThread: thread !== null,
      transcript: log,
      liveEntry: live >= 0 ? live : null,
    }
    for (const listener of Array.from(listeners)) listener()
  }

  const abort = () => {
    controller?.abort()
    controller = null
  }

  const fail = (failure: AssistantFailure) => set({ ...IDLE, phase: 'failed', failure })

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
  }

  interface Routed {
    snapshot: DocumentSnapshot
    kind: AnchorKind
    position: number
    nearby: string
    onRefused?: () => void
  }

  let pendingDiagram: PendingDiagram | null = null
  let lastDiagram: { instruction: string; selection: string } | null = null
  let lastRouted: string | null = null
  let restoreOnCancel: { id: string; restore: () => void } | null = null

  const clearAll = (editor: Editor) => {
    pendingSlides = null
    pendingSummary = null
    pendingDiagram = null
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
  ])

  const hasOpenProposal = () => OPEN_PHASES.has(state.phase) && state.turnId !== null

  const supersede = (ctx: EditorSlotContext) => {
    if (hasOpenProposal()) reportOutcome(ctx, state.turnId, 'rejected')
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
        'The document header is unusual, so Agnes could not switch the page to Slides. Nothing was changed.',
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
        'The document changed since Agnes looked at it. Nothing was changed. Ask again.',
      )
      return
    }
    if (!ctx.setFrontMatter(next)) {
      refuseSlides(ctx, 'Agnes could not switch the page to Slides. Nothing was changed.')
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
        'Agnes could not apply the page breaks safely. Nothing in the text was changed.',
      )
      return
    }
    pendingSlides = null
    clearSlideBreaks(editor)
    editor.view.focus()
    reportOutcome(ctx, state.turnId, 'accepted')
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
      refuseSummary(ctx, 'Agnes could not add the summary safely. Nothing was changed.')
      return
    }
    pendingSummary = null
    clearSummary(editor)
    editor.view.focus()
    reportOutcome(ctx, state.turnId, 'accepted')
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
      refuseDiagram('The document changed since Agnes drew this. Nothing was changed. Ask again.')
      return
    }
    if (ctx.insertDiagram(data.position, data.figure) !== 'applied') {
      refuseDiagram('Agnes could not add the drawing safely. Nothing was changed.')
      return
    }
    editor.view.focus()
    reportOutcome(ctx, state.turnId, 'accepted')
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
      record(asked, turn.reply, null)
      set({ ...IDLE, phase: 'reply', requestId: id, asked, reply: turn.reply })
      return
    }
    const shown = parseFigure(turn.figure_html)
    if (shown === null) {
      clearAll(ctx.editor)
      fail({
        message:
          'The editor could not check the drawing Agnes returned, so nothing was added. The request still counts against your daily limit.',
        tone: 'danger',
      })
      return
    }
    data.figure = turn.figure_html
    const proposal = { caption: shown.caption, src: shown.src }
    record(asked, turn.reply, shown.caption, null, proposal)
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
      record(asked, turn.reply, null)
      set({ ...IDLE, phase: 'reply', requestId: id, asked, reply: turn.reply })
      return
    }
    data.markdown = markdown
    const placement = placementLabel(ctx.editor.state.doc, data.position, data.kind)
    record(asked, turn.reply, markdown, null, null, placement)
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

  const presentRouted = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    id: string,
    asked: string,
    turn: MessageTurn,
  ) => {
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
        message: 'Agnes answered with a rewrite, but no text was selected. Nothing was changed.',
        tone: 'warn',
      })
      return
    }
    record(asked, turn.reply, null)
    set({ ...IDLE, phase: 'reply', requestId: id, asked, reply: turn.reply })
  }

  const acceptInsert = (ctx: EditorSlotContext) => {
    const data = pendingDiagram
    const editor = ctx.editor
    if (!data || state.phase !== 'insert' || !state.canApply) return
    pendingDiagram = null
    if (ctx.getReadiness() !== 'ready' || diagramStale(ctx, data)) {
      refuseDiagram('The paragraph changed since Agnes wrote this. Nothing was changed. Ask again.')
      return
    }
    if (ctx.insertMarkdown(data.position, data.markdown) !== 'applied') {
      refuseDiagram('Agnes could not add the text safely. Nothing was changed.')
      return
    }
    editor.view.focus()
    reportOutcome(ctx, state.turnId, 'accepted')
    set({ ...IDLE, phase: 'applied', appliedInsert: true })
    toast.success('Added. Undo removes it.')
  }

  const runDiagram = (
    ctx: EditorSlotContext,
    data: PendingDiagram,
    instruction: string,
    selection: string,
  ) => {
    const id = nextId()
    const asked = instruction ? `${DIAGRAM_LABEL}: ${instruction}` : DIAGRAM_LABEL
    lastAsked = asked
    pendingDiagram = data
    lastDiagram = { instruction, selection }
    abort()
    controller = new AbortController()
    const mine = controller
    set({ ...IDLE, phase: 'pending', requestId: id, asked, startedAt: Date.now() })
    void ctx.api
      .assistDiagram(
        ctx.workingCopyId,
        {
          instruction,
          context_markdown: nearbyText(data.doc, data.position),
          base_revision: data.revision,
          ...(selection ? { selection_markdown: selection } : {}),
        },
        mine.signal,
      )
      .then((turn) => {
        if (state.requestId !== id || mine.signal.aborted) return
        presentDiagram(ctx, data, id, asked, turn)
      })
      .catch((error: unknown) => {
        if (state.requestId !== id || mine.signal.aborted) return
        clearAll(ctx.editor)
        fail(describe(error))
      })
  }

  const anchoredData = (ctx: EditorSlotContext, position: number, kind: AnchorKind) => {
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
    }
    return data
  }

  const messageBody = (message: string, routed: Routed, revision: number) => ({
    message,
    document_snapshot: { markdown: routed.snapshot.text, excluded: routed.snapshot.excluded },
    anchor_kind: routed.kind,
    base_revision: revision,
    nearby_context: routed.nearby,
  })

  const runRouted = (ctx: EditorSlotContext, message: string, routed: Routed) => {
    const data = anchoredData(ctx, routed.position, routed.kind)
    if (!hasOpenProposal()) log = []
    supersede(ctx)
    lastAsked = message
    clearAll(ctx.editor)
    const id = nextId()
    pendingDiagram = data
    abort()
    controller = new AbortController()
    const mine = controller
    set({ ...IDLE, phase: 'pending', requestId: id, asked: message, startedAt: Date.now() })
    void ctx.api
      .assistMessage(ctx.workingCopyId, messageBody(message, routed, data.revision), mine.signal)
      .then((turn) => {
        if (state.requestId !== id || mine.signal.aborted) return
        presentRouted(ctx, data, id, message, turn)
      })
      .catch((error: unknown) => {
        if (state.requestId !== id || mine.signal.aborted) return
        routed.onRefused?.()
        clearAll(ctx.editor)
        fail(describe(error))
      })
  }

  const WAIT_SAVING = 'Wait until the document has finished saving, then ask again.'
  const ROUTED_TOO_LONG =
    'This document is too long for Agnes to read in one go. Select the part you want to change and ask again.'

  const dispatchRouted = (
    ctx: EditorSlotContext,
    input: { message: string; onRefused?: () => void },
  ) => {
    if (state.phase === 'pending') return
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
    let snapshot = documentSnapshot(editor)
    if (Array.from(snapshot.text).length > maxDocumentChars()) {
      if (reading || following) {
        snapshot = { text: '', excluded: ['rest_of_document'] }
      } else {
        lastAsked = message
        set({ ...state, failure: { message: ROUTED_TOO_LONG, tone: 'warn' } })
        return
      }
    }
    lastRouted = message
    lastDiagram = null
    const routed: Routed = {
      snapshot,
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
    if (!hasOpenProposal()) log = []
    supersede(ctx)
    clearAll(editor)
    runDiagram(ctx, data, instruction, selection)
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
    if (routed) pendingDiagram = anchoredData(ctx, routed.position, routed.kind)
    const call: Promise<SummaryTurn | MessageTurn> =
      routed && message !== null
        ? ctx.api.assistMessage(
            ctx.workingCopyId,
            { ...messageBody(message, routed, data.revision), summary_history: history },
            mine.signal,
          )
        : ctx.api.assistSummary(
            ctx.workingCopyId,
            {
              markdown: data.text,
              base_revision: data.revision,
              ...(message === null ? {} : { message, history }),
            },
            mine.signal,
          )
    void call
      .then((turn) => {
        if (state.requestId !== id || mine.signal.aborted) return
        if (ctx.editor.isDestroyed || data.generation !== ctx.getGeneration()) {
          held = null
          clearAll(ctx.editor)
          set({
            ...IDLE,
            phase: 'dropped',
            failure: {
              message:
                'The document was replaced while Agnes was working, so the summary was dropped. Ask again.',
              tone: 'warn',
            },
          })
          return
        }
        held = null
        if (
          routed &&
          pendingDiagram &&
          'kind' in turn &&
          (turn.kind === 'insert' || turn.kind === 'diagram' || turn.kind === 'rewrite')
        ) {
          const anchored = pendingDiagram
          if (previous) reportOutcome(ctx, previous.turnId, 'rejected')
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
            })
            pendingSummary = data
            record(asked, turn.reply, null)
            set({ ...previous, answer: turn.reply, failure: null })
            return
          }
          clearAll(ctx.editor)
          record(asked, turn.reply, null)
          set({ ...IDLE, phase: 'reply', requestId: id, asked, reply: turn.reply })
          return
        }
        data.turns.push({ instruction: asked, reply: turn.reply, proposal_markdown: summaryText })
        record(asked, turn.reply, summaryText, null, null, null, true)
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
          applyNote: fresh ? null : 'The document changed while Agnes worked — Ask again.',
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
      if (routed) pendingDiagram = anchoredData(ctx, routed.position, routed.kind)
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
      if (!hasOpenProposal()) log = []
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
      if (routed) pendingDiagram = anchoredData(ctx, routed.position, routed.kind)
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
    })
    const history = follow || seed ? fitHistory(t.turns) : []
    const request = comment
      ? { action: 'comment' as const, comment_id: comment.id }
      : {
          ...(input.action ? { action: input.action } : { message }),
          ...(t.commentId ? { comment_id: t.commentId } : {}),
        }
    const call: Promise<AssistTurn | MessageTurn> =
      routed && message
        ? ctx.api.assistMessage(
            ctx.workingCopyId,
            {
              ...messageBody(message, routed, revision),
              selection: { markdown: t.markdown, context: t.context },
              ...(history.length > 0 ? { history } : {}),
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
            },
            mine.signal,
          )
    void call
      .then((turn) => {
        if (state.requestId !== id || mine.signal.aborted) return
        if (
          routed &&
          pendingDiagram &&
          'kind' in turn &&
          turn.kind !== 'rewrite' &&
          turn.kind !== 'reply'
        ) {
          const data = pendingDiagram
          if (previous) reportOutcome(ctx, previous.turnId, 'rejected')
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
              message:
                'The document was replaced while Agnes was working, so the proposal was dropped. Ask again.',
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
            })
            record(asked, turn.reply, null, sentComment ?? null)
            set({ ...previous, answer: turn.reply, failure: null })
            return
          }
          clearAll(ctx.editor)
          record(asked, turn.reply, null, sentComment ?? null)
          set({
            ...IDLE,
            phase: 'reply',
            requestId: id,
            asked,
            reply: turn.reply,
            comment: sentComment ?? null,
            viaComment: Boolean(comment),
          })
          return
        }
        t.turns.push({ instruction: asked, reply: turn.reply, proposal_markdown: markdown })
        record(asked, turn.reply, markdown, sentComment ?? null)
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
      note('Agnes could not add this safely. Copy the proposal instead.')
      return
    }
    reportOutcome(ctx, state.turnId, 'accepted')
    thread = null
    clearTarget(editor)
    editor.view.focus()
    set({ ...IDLE, phase: 'applied', appliedInsert: true })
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

  return {
    get: () => state,
    subscribe: (listener) => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    send: (ctx, input) => ask(ctx, input, false),
    followUp: (ctx, input) => ask(ctx, input, true),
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
      if (
        state.phase === 'idle' ||
        state.phase === 'reply' ||
        state.phase === 'failed' ||
        state.phase === 'dropped' ||
        state.phase === 'applied'
      ) {
        log = []
        set({ ...state })
      }
    },
    endThread: () => endThread(),
    rewriteStatus,
    askRewriteAgain,
    insertInstead: (ctx) => insertProposal(ctx, 'instead'),
    syncThread: (ctx) => {
      if (thread && state.phase === 'proposal' && !canFollowUp(ctx)) endThread()
    },
    docChanged: (editor) => {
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
      if (!hasOpenProposal()) log = []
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
      void ctx.api
        .assistSlides(
          ctx.workingCopyId,
          { blocks: outline.blocks, base_revision: revision },
          mine.signal,
        )
        .then((turn) => {
          if (state.requestId !== id || mine.signal.aborted) return
          if (ctx.editor.isDestroyed || generation !== ctx.getGeneration()) {
            set({
              ...IDLE,
              phase: 'dropped',
              failure: {
                message:
                  'The document was replaced while Agnes was working, so the proposal was dropped. Ask again.',
                tone: 'warn',
              },
            })
            return
          }
          if (turn.breaks.length === 0) {
            record(state.asked, turn.reply, null)
            set({ ...IDLE, phase: 'reply', requestId: id, asked: state.asked, reply: turn.reply })
            return
          }
          const positions = turn.breaks.map((index) => outline.starts[index] ?? -1)
          record(state.asked, turn.reply, null)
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
              applyNote:
                'The document changed while Agnes worked, so these page breaks no longer fit.',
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
      if (!hasOpenProposal()) log = []
      supersede(ctx)
      clearAll(ctx.editor)
      runSummary(ctx, data, null, null)
    },
    followUpSummary: (ctx, input) => {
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
          'The document changed since Agnes looked at it. Nothing was changed. Ask again.',
        )
        return
      }
      data.revision = ctx.getRevision()
      runSummary(ctx, data, message, state)
    },
    sendDiagram: (ctx, input) => {
      if (state.phase === 'pending') return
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
      if (pendingDiagram === null || !transaction.docChanged) return
      const next = followAnchor(
        { from: pendingDiagram.from, to: pendingDiagram.position, invalid: pendingDiagram.invalid },
        transaction,
        pendingDiagram.kind === 'end',
      )
      pendingDiagram.from = next.from
      pendingDiagram.position = next.to
      pendingDiagram.invalid = next.invalid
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
        set(previous)
        return
      }
      clearAll(editor)
      set(IDLE)
    },
    accept: (ctx) => {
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
        reportOutcome(ctx, state.turnId, 'accepted')
        const viaComment = state.viaComment
        thread = null
        set({ ...IDLE, phase: 'applied', viaComment })
        toast.success('Applied. Undo brings the original text back.')
        return
      }
      set({
        ...state,
        canApply: false,
        applyNote:
          'Agnes could not apply this safely because the text or the document changed. Copy the proposal instead.',
      })
    },
    reject: (ctx) => {
      if (
        (state.phase === 'proposal' ||
          state.phase === 'slides' ||
          state.phase === 'summary' ||
          state.phase === 'diagram' ||
          state.phase === 'insert') &&
        state.canApply
      ) {
        reportOutcome(ctx, state.turnId, 'rejected')
      }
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
      log = []
      lastAsked = ''
      abort()
      clearAll(editor)
      set(IDLE)
    },
  }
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
