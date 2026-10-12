import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import type { ToastKind } from '../../components/Toaster'
import type { IssueComment, IssueCommentUpload } from './types'
import {
  deleteCommentUpload,
  detailMessage,
  isInlineImage,
  MAX_UPLOAD_BYTES,
  MAX_UPLOADS,
  refusalMessage,
  uploadCommentFile,
  validatePick,
} from './uploads'

export type PendingState = 'queued' | 'uploading' | 'error'

export interface PendingFile {
  key: string
  file: File
  issueId: string
  commentId: string | null
  posting: boolean
  state: PendingState
  error: string
  previewUrl: string | null
}

export interface IssueAttachments {
  entries: PendingFile[]
  draftCount: number
  onPick: (files: File[]) => void
  onRemove: (key: string) => void
  onRetry: (key: string) => void
  onDeleteUpload: (upload: IssueCommentUpload) => Promise<void>
}

export interface CommentComposer {
  draft: string
  setDraft: (value: string) => void
  posting: boolean
  canPost: boolean
  submit: () => void
  attachments: IssueAttachments
}

interface ComposerOptions {
  issueId: string | undefined
  postComment: (issueId: string, body: string, attachmentCount: number) => Promise<IssueComment>
  onChanged: () => unknown
  toast: (message: string, kind?: ToastKind) => void
  repliesClosed?: boolean
  maxUploadBytes?: number
}

function makePreviewUrl(file: File): string | null {
  if (!isInlineImage(file.type)) return null
  try {
    return window.URL.createObjectURL(file)
  } catch {
    return null
  }
}

function releasePreview(entry: PendingFile) {
  if (!entry.previewUrl) return
  try {
    window.URL.revokeObjectURL(entry.previewUrl)
  } catch {
    return
  }
}

export function useCommentComposer({
  issueId,
  postComment,
  onChanged,
  toast,
  repliesClosed = false,
  maxUploadBytes = MAX_UPLOAD_BYTES,
}: ComposerOptions): CommentComposer {
  const [draft, setDraft] = useState('')
  const [posting, setPosting] = useState(false)
  const [entries, setEntries] = useState<PendingFile[]>([])
  const entriesRef = useRef<PendingFile[]>([])
  const controllers = useRef(new Map<string, AbortController>())
  const issueRef = useRef(issueId)
  const sequence = useRef(0)

  const commit = useCallback((next: PendingFile[]) => {
    entriesRef.current = next
    setEntries(next)
  }, [])

  const patch = useCallback(
    (key: string, changes: Partial<PendingFile>) => {
      commit(entriesRef.current.map((e) => (e.key === key ? { ...e, ...changes } : e)))
    },
    [commit],
  )

  const drop = useCallback(
    (key: string) => {
      const entry = entriesRef.current.find((e) => e.key === key)
      if (entry) releasePreview(entry)
      controllers.current.delete(key)
      commit(entriesRef.current.filter((e) => e.key !== key))
    },
    [commit],
  )

  useEffect(() => {
    issueRef.current = issueId
    setDraft('')
    const kept: PendingFile[] = []
    entriesRef.current.forEach((entry) => {
      if (entry.commentId || entry.posting || entry.issueId === issueId) kept.push(entry)
      else releasePreview(entry)
    })
    if (kept.length !== entriesRef.current.length) commit(kept)
  }, [issueId, commit])

  useEffect(
    () => () => {
      entriesRef.current.forEach(releasePreview)
    },
    [],
  )

  useEffect(() => {
    if (!repliesClosed) return
    setDraft('')
    const drafts = entriesRef.current.filter((e) => !e.commentId && !e.posting)
    if (drafts.length === 0) return
    drafts.forEach(releasePreview)
    commit(entriesRef.current.filter((e) => e.commentId || e.posting))
  }, [repliesClosed, commit])

  const refresh = useCallback(() => {
    void Promise.resolve(onChanged()).catch(() => undefined)
  }, [onChanged])

  const draftsOf = (id: string | undefined) =>
    entriesRef.current.filter((e) => !e.commentId && !e.posting && e.issueId === id)

  const uploadBatch = useCallback(
    async (keys: string[]) => {
      for (const key of keys) {
        const entry = entriesRef.current.find((e) => e.key === key)
        if (!entry || !entry.commentId) continue
        const controller = new AbortController()
        controllers.current.set(key, controller)
        patch(key, { state: 'uploading', error: '' })
        try {
          const result = await uploadCommentFile(
            entry.issueId,
            entry.commentId,
            entry.file,
            controller.signal,
          )
          if (!entriesRef.current.some((e) => e.key === key)) continue
          if (result.status === 201) {
            drop(key)
            refresh()
          } else if (result.status === 409) {
            const error = detailMessage(result.body, 'upload failed')
            keys.slice(keys.indexOf(key)).forEach((k) => patch(k, { state: 'error', error }))
            refresh()
            return
          } else {
            patch(key, { state: 'error', error: detailMessage(result.body, 'upload failed') })
          }
        } catch {
          if (!entriesRef.current.some((e) => e.key === key)) continue
          patch(key, { state: 'error', error: 'upload failed' })
        } finally {
          controllers.current.delete(key)
        }
      }
    },
    [drop, refresh, patch],
  )

  const onPick = useCallback(
    (files: File[]) => {
      if (!issueId || files.length === 0) return
      let refusal: string | null = null
      const added: PendingFile[] = []
      for (const file of files) {
        const draftCount = draftsOf(issueId).length + added.length
        const verdict = validatePick(file, draftCount, maxUploadBytes)
        if (!verdict.ok) {
          refusal = refusal ?? verdict.reason
          if (draftCount >= MAX_UPLOADS) break
          continue
        }
        sequence.current += 1
        added.push({
          key: 'pending-' + sequence.current,
          file,
          issueId,
          commentId: null,
          posting: false,
          state: 'queued',
          error: '',
          previewUrl: makePreviewUrl(file),
        })
      }
      if (added.length) commit([...entriesRef.current, ...added])
      if (refusal) toast(refusal, 'warning')
    },
    [issueId, commit, toast, maxUploadBytes],
  )

  const onRemove = useCallback(
    (key: string) => {
      controllers.current.get(key)?.abort()
      drop(key)
    },
    [drop],
  )

  const onRetry = useCallback(
    (key: string) => {
      void uploadBatch([key])
    },
    [uploadBatch],
  )

  const submit = useCallback(() => {
    const id = issueId
    if (!id || posting) return
    const body = draft.trim()
    const drafts = draftsOf(id)
    if (!body && drafts.length === 0) return
    const keys = drafts.map((e) => e.key)
    commit(entriesRef.current.map((e) => (keys.includes(e.key) ? { ...e, posting: true } : e)))
    setPosting(true)
    void (async () => {
      let comment: IssueComment
      try {
        comment = await postComment(id, body, keys.length)
      } catch (error) {
        commit(entriesRef.current.map((e) => (keys.includes(e.key) ? { ...e, posting: false } : e)))
        setPosting(false)
        const message =
          error instanceof ApiError
            ? detailMessage({ detail: error.detail }, error.message)
            : error instanceof Error
              ? error.message
              : String(error)
        toast('Comment failed: ' + message, 'error')
        if (error instanceof ApiError && error.status === 409) refresh()
        return
      }
      setPosting(false)
      commit(
        entriesRef.current.map((e) =>
          keys.includes(e.key) ? { ...e, posting: false, commentId: comment.id } : e,
        ),
      )
      if (issueRef.current === id) setDraft('')
      refresh()
      await uploadBatch(keys)
    })()
  }, [issueId, posting, draft, commit, postComment, toast, refresh, uploadBatch])

  const onDeleteUpload = useCallback(
    async (upload: IssueCommentUpload) => {
      const id = issueRef.current
      if (!id) return
      try {
        const result = await deleteCommentUpload(id, upload.id)
        if (result.status === 204) {
          await onChanged()
          return
        }
        toast(refusalMessage(result.body, "Couldn't delete the file."), 'warning')
        if (result.status === 409) await onChanged()
      } catch {
        toast("Couldn't delete the file — check your connection.", 'warning')
      }
    },
    [onChanged, toast],
  )

  const visible = entries.filter((e) => e.issueId === issueId)
  const draftCount = visible.filter((e) => !e.commentId && !e.posting).length
  const canPost = !posting && (draft.trim() !== '' || draftCount > 0)

  return {
    draft,
    setDraft,
    posting,
    canPost,
    submit,
    attachments: { entries: visible, draftCount, onPick, onRemove, onRetry, onDeleteUpload },
  }
}
