import { useCallback, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { currentBrand } from '../../brand'
import { SAME_TEXT, workingCopyApi, type WorkingCopy } from '../agnes-panel/workingCopy'
import { errorCode } from '../chat/api'
import {
  FrameActions,
  frameMessage,
  parsePubEdit,
  parsePubEditBegin,
  parsePubEditOpen,
  parsePubUndoChange,
  requestId,
  type PubEdit,
  type PubEditBegin,
} from './bridge'

export const ambiguousText = () =>
  `This text appears more than once. Ask ${currentBrand().full} to change it.`
export const OUTDATED = 'This text changed in the meantime. Showing the latest page.'
export const STALE = 'A newer version was published. Your change wasn’t saved.'
export const askBrandText = () => `Ask ${currentBrand().full} to change this text.`
const CLICK_AGAIN = 'Click the text again to edit it.'
const OWN_EDITS = 'You changed the page after this. Undo that first.'
const brandEditsText = () => `${currentBrand().full} changed the page after this. Undo that first.`
const NOTHING_TO_UNDO = 'Nothing to undo here.'
export const REPLACED = 'Those unpublished changes were discarded, so there is nothing to undo.'
const OUTLINE_PAGE = 500
const OUTLINE_PAGES = 20

export interface TypedEditsOptions {
  api: ApiClient
  artifactId: string
  enabled: boolean
  beginEnabled?: boolean
  undoEnabled?: boolean
  kind: WorkingCopy['kind'] | null
  copy: () => WorkingCopy | null
  head: () => number | null
  frame: () => HTMLIFrameElement | null
  post: (message: Record<string, unknown>) => void
  onBegin?: (quote: PubEditBegin) => void
  onStale: () => void
  onOutdated: () => void
  onChanged: (revision: number) => void
  onUndone: (revision: number) => void
}

export interface TypedEdits {
  handle: (event: MessageEvent) => boolean
  allowAction: () => boolean
  busy: boolean
  editing: boolean
}

type EditOp = { op: 'replace_text'; new: string } & ({ old: string } | { span: string })

interface OutlineSpan {
  id: string
  text: string
  chars?: number
  truncated: boolean
}

interface Applied {
  working_copy_id?: string | null
  working_copy_revision: number
  receipt?: { summary?: unknown; text_changes?: unknown }
}

interface OutlinePage {
  kind: string
  data: OutlineSpan[]
  has_more: boolean
  next_cursor?: string | null
}

class Refused extends Error {}

const call = async <T>(
  p: Promise<{ data?: unknown; error?: unknown; response: Response }>,
): Promise<T> => {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok)
    throw new ApiError(`Request failed (HTTP ${response.status})`, response.status, [], error)
  return data as T
}

export function useTypedEdits(options: TypedEditsOptions): TypedEdits {
  const opts = useRef(options)
  opts.current = options
  const { api, artifactId } = options
  const client = useMemo(() => workingCopyApi(api, artifactId), [api, artifactId])
  const chain = useRef<Promise<void>>(Promise.resolve())
  const waiting = useRef(0)
  const lastTyped = useRef<number | null>(null)
  const lastCopy = useRef<string | undefined>(undefined)
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = useState(false)
  const settle = useRef<ReturnType<typeof setTimeout> | null>(null)

  const gate = useRef<FrameActions | null>(null)
  gate.current ??= new FrameActions()

  const serial = useCallback((work: () => Promise<void>) => {
    waiting.current += 1
    setBusy(true)
    const next = chain.current
      .then(work)
      .catch(() => undefined)
      .finally(() => {
        waiting.current -= 1
        if (!waiting.current) setBusy(false)
      })
    chain.current = next
    return next
  }, [])

  const quiet = useCallback(() => {
    if (settle.current) clearTimeout(settle.current)
    settle.current = setTimeout(() => setEditing(false), QUIET_MS)
  }, [])

  const submit = useCallback(
    async (op: EditOp, base: number) =>
      call<Applied>(
        api.POST('/api/artifacts/{artifact_id}/edits', {
          params: { path: { artifact_id: artifactId } },
          body: {
            base_version: base,
            to: 'working_copy',
            ops: [op],
            idempotency_key: requestId(),
          } as never,
        }),
      ),
    [api, artifactId],
  )

  const exactMatches = useCallback(
    async (old: string, base: number): Promise<{ kind: string; ids: string[]; cut: boolean[] }> => {
      const ids: string[] = []
      const cut: boolean[] = []
      let cursor: string | undefined
      for (let page = 0; page < OUTLINE_PAGES; page++) {
        const outline = await call<OutlinePage>(
          api.GET('/api/artifacts/{artifact_id}/versions/{number}/outline', {
            params: {
              path: { artifact_id: artifactId, number: base },
              query: { working_copy: true, limit: OUTLINE_PAGE, ...(cursor ? { cursor } : {}) },
            },
          }),
        )
        for (const span of outline.data) {
          const same = span.truncated
            ? span.chars === [...old].length && old.startsWith(span.text)
            : span.text === old
          if (same) {
            ids.push(span.id)
            cut.push(span.truncated === true)
          }
        }
        if (!outline.has_more) return { kind: outline.kind, ids, cut }
        if (!outline.next_cursor) break
        cursor = outline.next_cursor
      }
      throw new Refused(askBrandText())
    },
    [api, artifactId],
  )

  const apply = useCallback(
    async (edit: PubEdit): Promise<Applied> => {
      const { copy, head, kind } = opts.current
      const base = copy()?.base_version ?? head()
      if (base === null) throw new Refused(STALE)
      const found = await exactMatches(edit.old, base)
      if (found.kind !== kind) throw new Refused(OUTDATED)
      if (!found.ids.length) throw new Refused(askBrandText())
      if (found.ids.length !== edit.count) throw new Refused(ambiguousText())
      const cut = found.cut[edit.occurrence - 1] === true
      const op: EditOp =
        kind === 'html' && !cut
          ? { op: 'replace_text', span: found.ids[edit.occurrence - 1]!, new: edit.new }
          : { op: 'replace_text', old: edit.old, new: edit.new }
      try {
        return await submit(op, base)
      } catch (error) {
        if (errorCode(error) === 'text_ambiguous') throw new Refused(ambiguousText())
        if (cut && errorCode(error) === 'text_not_found') throw new Refused(askBrandText())
        throw error
      }
    },
    [submit, exactMatches],
  )

  const restoreStep = useCallback(
    async (revision: number, copyId: string | undefined): Promise<Applied | null> => {
      try {
        const applied = (await client.restore(revision - 1, revision, undefined, copyId)) as Applied
        if (lastTyped.current === revision) lastTyped.current = null
        return applied
      } catch (error) {
        const code = errorCode(error)
        if (code === 'working_copy_not_found') {
          toast.error(REPLACED, { id: TOAST_PROBLEM })
          return null
        }
        if (code !== 'working_copy_revision_mismatch' && code !== 'working_copy_changed_since') {
          toast.error(humanError(error), { id: TOAST_PROBLEM })
          return null
        }
        const fresh = await client.get().catch(() => null)
        if (fresh && copyId && fresh.id !== copyId) {
          toast.error(REPLACED, { id: TOAST_PROBLEM })
          return null
        }
        if (fresh?.kind === 'html' && fresh.revision > revision) {
          try {
            const applied = (await client.restore(
              revision - 1,
              fresh.revision,
              revision,
              copyId ?? fresh.id,
            )) as Applied
            if (lastTyped.current === revision) lastTyped.current = null
            return applied
          } catch (again) {
            if (errorCode(again) === 'working_copy_not_found') {
              toast.error(REPLACED, { id: TOAST_PROBLEM })
              return null
            }
            if (errorCode(again) !== 'working_copy_undo_overlaps') {
              toast.error(humanError(again), { id: TOAST_PROBLEM })
              return null
            }
          }
          toast.error(SAME_TEXT, { id: TOAST_PROBLEM })
          return null
        }
        const agnes = !!fresh?.revisions.some((r) => r.revision > revision && !!r.turn_id)
        toast.error(agnes ? brandEditsText() : OWN_EDITS, { id: TOAST_PROBLEM })
        return null
      }
    },
    [client],
  )

  const undo = useCallback(
    (revision: number, copyId?: string) =>
      serial(async () => {
        if ((await restoreStep(revision, copyId)) !== null) opts.current.onUndone(revision)
      }),
    [restoreStep, serial],
  )

  const refusal = useCallback((error: unknown): string => {
    if (error instanceof Refused) {
      if (error.message === STALE) opts.current.onStale()
      return error.message
    }
    const code = errorCode(error)
    if (code === 'base_not_head') {
      opts.current.onStale()
      return STALE
    }
    if (code === 'text_not_found') {
      opts.current.onOutdated()
      return OUTDATED
    }
    return humanError(error)
  }, [])

  const revert = useCallback(
    (edit: PubEdit, typed: number, copyId: string | undefined) =>
      serial(async () => {
        try {
          const { copy, head, kind } = opts.current
          let revision: number
          let restoredCopy = copyId
          if (kind === 'html') {
            const restored = await restoreStep(typed, copyId)
            if (restored === null) return
            revision = restored.working_copy_revision
            restoredCopy = restored.working_copy_id ?? copyId
          } else {
            const base = copy()?.base_version ?? head()
            if (base === null) throw new Refused(STALE)
            try {
              revision = (await submit({ op: 'replace_text', old: edit.new, new: edit.old }, base))
                .working_copy_revision
            } catch (error) {
              if (errorCode(error) === 'text_ambiguous') throw new Refused(ambiguousText())
              throw error
            }
          }
          lastTyped.current = null
          opts.current.onUndone(revision)
          toast('Change undone', '', {
            id: TOAST_CHANGE,
            action: { label: 'Redo', onClick: () => void undo(revision, restoredCopy) },
          })
        } catch (error) {
          toast.error(refusal(error), { id: TOAST_PROBLEM })
        }
      }),
    [submit, restoreStep, undo, refusal, serial],
  )

  const run = useCallback(
    (edit: PubEdit) =>
      serial(async () => {
        const answer = reply('pub-edit-result', edit.id, opts.current.post)
        try {
          const applied = await apply(edit)
          const revision = applied.working_copy_revision
          lastTyped.current = revision
          lastCopy.current = applied.working_copy_id ?? undefined
          answer(true)
          opts.current.onChanged(revision)
          toast(`Changed \u201c${named(edit.new)}\u201d`, '', {
            id: TOAST_CHANGE,
            action: {
              label: 'Undo',
              onClick: () => void revert(edit, revision, applied.working_copy_id ?? undefined),
            },
          })
        } catch (error) {
          answer(false, refusal(error))
        } finally {
          quiet()
        }
      }),
    [apply, revert, refusal, serial, quiet],
  )

  const undoChange = useCallback(
    (edit: PubEdit) =>
      serial(async () => {
        const answer = reply('pub-undo-result', edit.id, opts.current.post)
        try {
          const { copy, head, kind } = opts.current
          let applied: Applied
          if (kind === 'markdown') {
            const base = copy()?.base_version ?? head()
            if (base === null) throw new Refused(STALE)
            try {
              applied = await submit({ op: 'replace_text', old: edit.old, new: edit.new }, base)
            } catch (error) {
              if (errorCode(error) === 'text_ambiguous') throw new Refused(ambiguousText())
              throw error
            }
          } else applied = await apply(edit)
          const revision = applied.working_copy_revision
          answer(true)
          opts.current.onUndone(revision)
          toast('Change undone', '', {
            id: TOAST_CHANGE,
            action: {
              label: 'Redo',
              onClick: () => void undo(revision, applied.working_copy_id ?? undefined),
            },
          })
        } catch (error) {
          answer(false, refusal(error))
        }
      }),
    [apply, submit, undo, refusal, serial],
  )

  const undoLast = useCallback(() => {
    const revision = lastTyped.current
    if (revision === null) {
      toast.info(NOTHING_TO_UNDO, { id: TOAST_PROBLEM })
      return
    }
    void undo(revision, lastCopy.current)
  }, [undo])

  const handle = useCallback(
    (event: MessageEvent) => {
      const msg = frameMessage(event, opts.current.frame())
      if (!msg || !FRAME_TYPES.has(msg.type)) return false
      const actions = gate.current!
      if (msg.type === 'pub-undo-open' || msg.type === 'pub-undo-change') {
        const { undoEnabled, kind } = opts.current
        if (!undoEnabled || (kind !== 'html' && kind !== 'composed' && kind !== 'markdown'))
          return true
        const refuse = (id: string) =>
          opts.current.post({ type: 'pub-undo-result', id, ok: false, message: CLICK_AGAIN })
        if (msg.type === 'pub-undo-open') {
          const request = parsePubEditOpen(msg, 'pub-undo-open')
          if (!request) return true
          if (!actions.open({ id: UNDO_KEY + request.id, old: request.old })) {
            refuse(request.id)
            return true
          }
          const by = changedBy(opts.current.copy(), request.old)
          if (by) opts.current.post({ type: 'pub-undo-who', id: request.id, by })
          return true
        }
        const change = parsePubUndoChange(msg)
        if (!change) return true
        if (!actions.claim({ id: UNDO_KEY + change.id, old: change.old }) || !actions.allowed()) {
          refuse(change.id)
          return true
        }
        void undoChange(change)
        return true
      }
      if (msg.type === 'pub-undo') {
        const { enabled, kind } = opts.current
        if (enabled && (kind === 'html' || kind === 'composed') && msg.page == null)
          if (actions.allowed()) undoLast()
        return true
      }
      if (msg.type === 'pub-edit-begin') {
        const quote = opts.current.beginEnabled ? parsePubEditBegin(msg) : null
        if (quote && actions.allowed()) opts.current.onBegin?.(quote)
        return true
      }
      const { enabled, kind } = opts.current
      if (!enabled || (kind !== 'html' && kind !== 'composed')) return true
      if (msg.type === 'pub-edit-close') {
        quiet()
        return true
      }
      if (msg.type === 'pub-edit-open') {
        const request = parsePubEditOpen(msg)
        if (request) {
          if (settle.current) clearTimeout(settle.current)
          setEditing(true)
        }
        if (request && !actions.open(request))
          opts.current.post({
            type: 'pub-edit-result',
            id: request.id,
            ok: false,
            message: CLICK_AGAIN,
          })
        return true
      }
      const edit = parsePubEdit(msg)
      if (!edit) return true
      if (settle.current) clearTimeout(settle.current)
      if (!actions.claim(edit) || !actions.allowed()) {
        opts.current.post({ type: 'pub-edit-result', id: edit.id, ok: false, message: CLICK_AGAIN })
        quiet()
        return true
      }
      void run(edit)
      return true
    },
    [run, undoChange, undoLast, quiet],
  )

  const allowAction = useCallback(() => gate.current!.allowed('ask'), [])

  return { handle, allowAction, busy, editing }
}

const FRAME_TYPES = new Set([
  'pub-edit',
  'pub-edit-open',
  'pub-edit-close',
  'pub-edit-begin',
  'pub-undo-open',
  'pub-undo-change',
  'pub-undo',
])
const UNDO_KEY = 'undo:'
const TOAST_CHANGE = 'typed-edit'
const TOAST_PROBLEM = 'typed-edit-problem'
const QUIET_MS = 1500

const reply =
  (type: string, id: string, post: TypedEditsOptions['post']) => (ok: boolean, message?: string) =>
    post({ type, id, ok, ...(message ? { message } : {}) })

const NAMED_MAX = 28

const named = (text: string) => {
  const flat = text.split(/\s+/).filter(Boolean).join(' ')
  if (flat.length <= NAMED_MAX) return flat
  const tail = flat.slice(-(NAMED_MAX - 1))
  const space = tail.indexOf(' ')
  return `\u2026${space > 0 && space < tail.length - 4 ? tail.slice(space + 1) : tail}`
}

const SUMMARY_RE = /^Changed \u201c([\s\S]*)\u201d to \u201c([\s\S]*)\u201d\./

export function changedBy(copy: WorkingCopy | null, shown: string): 'agnes' | 'you' | null {
  const revisions = [...(copy?.revisions ?? [])].sort((a, b) => b.revision - a.revision)
  for (const r of revisions) {
    if (r.restored_from != null) continue
    const added = SUMMARY_RE.exec(r.summary ?? '')?.[2]
      ?.replace(/\u2026$/, '')
      .trim()
    if (added && shown.includes(added)) return r.turn_id || r.chat_session_id ? 'agnes' : 'you'
  }
  return null
}
