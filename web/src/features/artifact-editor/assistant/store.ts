import type { Editor } from '@tiptap/core'
import { Selection } from '@tiptap/pm/state'
import { ApiError } from '../../../api/errors'
import { toast } from '../../../patterns/toast'
import { errorBody, errorCode, isNetworkError, readableError } from '../api'
import type { EditorSlotContext } from '../slots'
import {
  acceptTarget,
  beginTarget,
  clearTarget,
  currentTarget,
  fillTarget,
  fitsTarget,
} from './proposal'
import { readRange, readSelection } from './selection'

export type QuickAction = 'rewrite' | 'shorten' | 'formal'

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

export interface AssistantState {
  phase: 'idle' | 'pending' | 'proposal' | 'reply' | 'failed' | 'dropped' | 'applied'
  requestId: string | null
  asked: string
  reply: string
  proposal: string | null
  canApply: boolean
  applyNote: string | null
  failure: AssistantFailure | null
  comment: SentComment | null
  viaComment: boolean
}

const IDLE: AssistantState = {
  phase: 'idle',
  requestId: null,
  asked: '',
  reply: '',
  proposal: null,
  canApply: false,
  applyNote: null,
  failure: null,
  comment: null,
  viaComment: false,
}

export interface AssistantStore {
  get: () => AssistantState
  subscribe: (listener: () => void) => () => void
  send: (
    ctx: EditorSlotContext,
    input: { action?: QuickAction; message?: string; comment?: CommentAsk },
  ) => void
  cancel: (editor: Editor) => void
  accept: (ctx: EditorSlotContext) => void
  reject: (editor: Editor) => void
  drop: (editor: Editor, message: string) => void
  reset: (editor: Editor) => void
}

let counter = 0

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

  const set = (next: AssistantState) => {
    state = next
    for (const listener of Array.from(listeners)) listener()
  }

  const abort = () => {
    controller?.abort()
    controller = null
  }

  const fail = (failure: AssistantFailure) => set({ ...IDLE, phase: 'failed', failure })

  return {
    get: () => state,
    subscribe: (listener) => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
    send: (ctx, input) => {
      if (state.phase === 'pending') return
      const message = input.message?.trim()
      const comment = input.comment
      if (!input.action && !message && !comment) return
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
      const id = nextId()
      const revision = ctx.getRevision()
      clearTarget(ctx.editor)
      beginTarget(ctx, { id, kind: reading.kind, from: reading.from, to: reading.to })
      abort()
      controller = new AbortController()
      const mine = controller
      set({
        ...IDLE,
        phase: 'pending',
        requestId: id,
        viaComment: Boolean(comment),
        asked: comment
          ? 'Fix this comment'
          : input.action
            ? (QUICK_ACTIONS.find((item) => item.value === input.action)?.label ?? '')
            : (message ?? ''),
      })
      void ctx.api
        .assist(
          ctx.workingCopyId,
          {
            ...(comment
              ? { action: 'comment' as const, comment_id: comment.id }
              : input.action
                ? { action: input.action }
                : { message }),
            selection: { markdown: reading.markdown, context: reading.context },
            base_revision: revision,
          },
          mine.signal,
        )
        .then((turn) => {
          if (state.requestId !== id || mine.signal.aborted) return
          const target = currentTarget(ctx.editor)
          if (
            !target ||
            target.id !== id ||
            !target.valid ||
            target.generation !== ctx.getGeneration()
          ) {
            clearTarget(ctx.editor)
            set({
              ...IDLE,
              phase: 'dropped',
              failure: {
                message:
                  'The text changed while Agnes was working, so the proposal was dropped. Select the text and ask again.',
                tone: 'warn',
              },
            })
            return
          }
          const markdown = turn.operation?.markdown ?? null
          if (markdown === null) {
            clearTarget(ctx.editor)
            set({
              ...IDLE,
              phase: 'reply',
              requestId: id,
              asked: state.asked,
              reply: turn.reply,
              comment: turn.comment ?? null,
              viaComment: state.viaComment,
            })
            return
          }
          fillTarget(ctx.editor, id, markdown)
          const fits = fitsTarget(ctx.editor, reading.kind, markdown)
          set({
            ...IDLE,
            phase: 'proposal',
            requestId: id,
            asked: state.asked,
            reply: turn.reply,
            comment: turn.comment ?? null,
            viaComment: state.viaComment,
            proposal: markdown,
            canApply: fits,
            applyNote: fits
              ? null
              : 'This proposal changes the structure of the text, which cannot be applied in place. Copy it instead.',
          })
        })
        .catch((error: unknown) => {
          if (state.requestId !== id || mine.signal.aborted) return
          clearTarget(ctx.editor)
          fail(describe(error))
        })
    },
    cancel: (editor) => {
      abort()
      clearTarget(editor)
      set(IDLE)
    },
    accept: (ctx) => {
      if (state.phase !== 'proposal' || !state.requestId || !state.canApply) return
      const target = currentTarget(ctx.editor)
      const sizeBefore = ctx.editor.state.doc.content.size
      const result = acceptTarget(ctx, state.requestId)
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
        set({ ...IDLE, phase: 'applied', viaComment: state.viaComment })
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
    reject: (editor) => {
      clearTarget(editor)
      set(IDLE)
    },
    drop: (editor, message) => {
      if (state.phase === 'idle' && !currentTarget(editor)) return
      abort()
      clearTarget(editor)
      set({ ...IDLE, phase: 'dropped', failure: { message, tone: 'warn' } })
    },
    reset: (editor) => {
      abort()
      clearTarget(editor)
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
    editor.on('destroy', () => created.reset(editor))
  }
  return store
}
