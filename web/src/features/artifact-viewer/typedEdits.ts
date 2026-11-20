import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { workingCopyApi, type WorkingCopy } from '../agnes-panel/workingCopy'
import { errorCode } from '../chat/api'
import {
  frameMessage,
  parsePubEdit,
  parsePubEditBegin,
  requestId,
  type PubEdit,
  type PubEditBegin,
} from './bridge'

export const AMBIGUOUS = 'This text appears more than once. Ask Agnes to change it.'
export const OUTDATED = 'This text changed in the meantime. Showing the latest page.'
export const STALE = 'A newer version was published. Your change wasn’t saved.'
export const BUSY = 'Wait for the last change to save.'
const OWN_EDITS = 'You changed the page after this. Undo your own edits first.'

const FOCUS_GRACE_MS = 1500
const OUTLINE_PAGE = 500
const OUTLINE_PAGES = 20

export interface TypedEditsOptions {
  api: ApiClient
  artifactId: string
  enabled: boolean
  beginEnabled?: boolean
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
  busy: boolean
  typed: (revision: number) => boolean
}

type EditOp = { op: 'replace_text'; new: string } & ({ old: string } | { span: string })

interface OutlineSpan {
  id: string
  text: string
  truncated: boolean
  occurrence: number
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
  const inFlight = useRef(false)
  const typedRevisions = useRef(new Set<number>())
  const leftAt = useRef(0)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const onFocusOut = (event: FocusEvent) => {
      if (event.target && event.target === opts.current.frame()) leftAt.current = Date.now()
    }
    document.addEventListener('focusout', onFocusOut, true)
    return () => document.removeEventListener('focusout', onFocusOut, true)
  }, [])

  const focused = useCallback(() => {
    const frame = opts.current.frame()
    if (!frame) return false
    if (document.activeElement === frame) return true
    return leftAt.current > 0 && Date.now() - leftAt.current < FOCUS_GRACE_MS
  }, [])

  const submit = useCallback(
    async (op: EditOp, base: number) =>
      call<{ working_copy_revision: number }>(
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

  const spanFor = useCallback(
    async (edit: PubEdit, base: number): Promise<string | null> => {
      const matches: OutlineSpan[] = []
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
        if (outline.kind !== 'html') return null
        matches.push(...outline.data.filter((s) => !s.truncated && s.text === edit.old))
        if (!outline.has_more) {
          if (matches.length !== edit.count) return null
          return matches.find((s) => s.occurrence === edit.occurrence)?.id ?? null
        }
        if (!outline.next_cursor) return null
        cursor = outline.next_cursor
      }
      return null
    },
    [api, artifactId],
  )

  const apply = useCallback(
    async (edit: PubEdit): Promise<number> => {
      const { copy, head, kind } = opts.current
      const base = copy()?.base_version ?? head()
      if (base === null) throw new Refused(STALE)
      try {
        return (await submit({ op: 'replace_text', old: edit.old, new: edit.new }, base))
          .working_copy_revision
      } catch (error) {
        if (errorCode(error) !== 'text_ambiguous') throw error
        if (kind !== 'html') throw new Refused(AMBIGUOUS)
        const span = await spanFor(edit, base)
        if (!span) throw new Refused(AMBIGUOUS)
        return (await submit({ op: 'replace_text', span, new: edit.new }, base))
          .working_copy_revision
      }
    },
    [submit, spanFor],
  )

  const undo = useCallback(
    async (revision: number) => {
      if (inFlight.current) {
        toast.warning(BUSY)
        return
      }
      inFlight.current = true
      setBusy(true)
      try {
        await client.restore(revision - 1, revision)
        opts.current.onUndone(revision)
      } catch (error) {
        const code = errorCode(error)
        toast.error(
          code === 'working_copy_revision_mismatch' || code === 'working_copy_changed_since'
            ? OWN_EDITS
            : humanError(error),
        )
      } finally {
        inFlight.current = false
        setBusy(false)
      }
    },
    [client],
  )

  const run = useCallback(
    async (edit: PubEdit) => {
      const answer = (ok: boolean, message?: string) =>
        opts.current.post({
          type: 'pub-edit-result',
          id: edit.id,
          ok,
          ...(message ? { message } : {}),
        })
      if (inFlight.current) {
        answer(false, BUSY)
        return
      }
      inFlight.current = true
      setBusy(true)
      try {
        const revision = await apply(edit)
        typedRevisions.current.add(revision)
        answer(true)
        opts.current.onChanged(revision)
        toast.success('Changed', { action: { label: 'Undo', onClick: () => void undo(revision) } })
      } catch (error) {
        if (error instanceof Refused) {
          answer(false, error.message)
          if (error.message === STALE) opts.current.onStale()
          return
        }
        const code = errorCode(error)
        if (code === 'base_not_head') {
          answer(false, STALE)
          opts.current.onStale()
        } else if (code === 'text_not_found') {
          answer(false, OUTDATED)
          opts.current.onOutdated()
        } else answer(false, humanError(error))
      } finally {
        inFlight.current = false
        setBusy(false)
      }
    },
    [apply, undo],
  )

  const handle = useCallback(
    (event: MessageEvent) => {
      const msg = frameMessage(event, opts.current.frame())
      if (!msg || (msg.type !== 'pub-edit' && msg.type !== 'pub-edit-begin')) return false
      if (!focused()) return true
      if (msg.type === 'pub-edit-begin') {
        const quote = opts.current.beginEnabled ? parsePubEditBegin(msg) : null
        if (quote) opts.current.onBegin?.(quote)
        return true
      }
      const { enabled, kind } = opts.current
      if (!enabled || (kind !== 'html' && kind !== 'composed')) return true
      const edit = parsePubEdit(msg)
      if (edit) void run(edit)
      return true
    },
    [focused, run],
  )

  const typed = useCallback((revision: number) => typedRevisions.current.has(revision), [])

  return { handle, busy, typed }
}
