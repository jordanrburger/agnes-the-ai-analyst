import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { errorStatus } from './api'
import {
  itemFromRow,
  restoreArtifacts,
  stageArtifact,
  type ArtifactRow,
  type StageOutcome,
  type StagedArtifact,
} from './artifactPick'
import {
  addRefusal,
  MAX_ATTACHMENTS,
  fromStash,
  isEmptyTaken,
  kindFor,
  keepForChat,
  readyAttachment,
  safeUploadName,
  type Attachment,
  type TakenAttachments,
  type UploadKind,
  type UploadRow,
} from './attachments'
import { requestErrorCopy } from './errorCopy'
import type { SignInExtras } from './signIn'
import { pollDelay } from './uploadConversion'
import { uploadsApi, type TableRequest, type UploadResult } from './uploadsApi'

export interface ComposerAttachmentsOptions {
  api: ApiClient
  brand: string
  chatId: string | null
  recovered: SignInExtras
  ensureChat: () => Promise<string>
  currentChatId: () => string | null
  coDrive?: boolean
}

const MAX_CONVERSION_POLLS = 60

export const CO_DRIVE_ATTACHMENTS_COPY =
  "Attachments aren't available in a co-drive session — the shared sandbox can't reach your workspace."

export type AttachExistingOutcome = 'attached' | 'elsewhere' | 'full'

const warnDelivery = (warning: string | null | undefined) => {
  if (warning) toast.warning(warning, { timeout: 9000 })
}

export const useComposerAttachments = ({
  api,
  brand,
  chatId,
  recovered,
  ensureChat,
  currentChatId,
  coDrive = false,
}: ComposerAttachmentsOptions) => {
  const uploads = useMemo(() => uploadsApi(api), [api])
  const seq = useRef(0)
  const nextId = useCallback(() => {
    seq.current += 1
    return `att-${seq.current}`
  }, [])
  const [boot] = useState(() => ({
    items: fromStash(recovered.attachments, () => {
      seq.current += 1
      return `att-${seq.current}`
    }),
    artifacts: [...recovered.artifacts],
  }))
  const [items, setItems] = useState<Attachment[]>(boot.items)
  const [artifacts, setArtifacts] = useState<StagedArtifact[]>(boot.artifacts)
  const itemsRef = useRef(items)
  const artifactsRef = useRef(artifacts)
  const polls = useRef(0)
  const [retry, setRetry] = useState(0)

  const commitItems = useCallback((next: Attachment[]) => {
    itemsRef.current = next
    setItems(next)
  }, [])

  const commitArtifacts = useCallback((next: StagedArtifact[]) => {
    artifactsRef.current = next
    setArtifacts(next)
  }, [])

  const patch = useCallback(
    (id: string, change: (item: Attachment) => Attachment) => {
      commitItems(itemsRef.current.map((item) => (item.id === id ? change(item) : item)))
    },
    [commitItems],
  )

  const previous = useRef(chatId)
  useEffect(() => {
    const before = previous.current
    previous.current = chatId
    if (!before || before === chatId || itemsRef.current.length === 0) return
    const kept = keepForChat(itemsRef.current, chatId)
    if (kept.length === itemsRef.current.length) return
    commitItems(kept)
    toast.warning('Attachments from the previous conversation were left behind.')
  }, [chatId, commitItems])

  const pending = items.some((item) => item.conversion === 'pending' && item.uploadId)
  useEffect(() => {
    if (!pending) {
      polls.current = 0
      return
    }
    if (polls.current >= MAX_CONVERSION_POLLS) return
    const timer = setTimeout(() => {
      polls.current += 1
      uploads.list().then(
        (rows) => {
          const byId = new Map(rows.map((row) => [row.id, row.conversion ?? null]))
          commitItems(
            itemsRef.current.map((item) => {
              const next = item.uploadId ? byId.get(item.uploadId) : null
              return next && next !== item.conversion ? { ...item, conversion: next } : item
            }),
          )
        },
        () => setRetry((count) => count + 1),
      )
    }, pollDelay(polls.current))
    return () => clearTimeout(timer)
  }, [pending, items, retry, uploads, commitItems])

  const failure = useCallback(
    (error: unknown, name: string) => {
      if (errorStatus(error) === 413) return 'Too large — max 20 MB per attachment.'
      return requestErrorCopy(brand, error, `${name}: upload failed.`).text
    },
    [brand],
  )

  const upload = useCallback(
    async (base: Attachment, file: File): Promise<Attachment> => {
      const { id, uploadName, kind } = base
      try {
        const chat = await ensureChat()
        const result = await uploads.upload(file, uploadName, kind, chat)
        const done: Attachment = {
          ...base,
          status: 'ready',
          uploadChatId: chat,
          path: result.workspace_path || `uploads/${uploadName}`,
          uploadId: result.upload_id ?? null,
          deliveryWarning: result.delivery_warning ?? null,
          settled: null,
          file: null,
        }
        warnDelivery(done.deliveryWarning)
        patch(id, () => done)
        return done
      } catch (error: unknown) {
        const message = failure(error, uploadName)
        const failed: Attachment = {
          ...base,
          status: 'error',
          error: message,
          settled: null,
          file,
        }
        toast.warning(`${uploadName}: ${message}`, { timeout: 6000 })
        patch(id, () => failed)
        return failed
      }
    },
    [ensureChat, uploads, patch, failure],
  )

  const refuseIfCoDrive = useCallback(() => {
    if (!coDrive) return false
    toast.error(CO_DRIVE_ATTACHMENTS_COPY, { timeout: 6000 })
    return true
  }, [coDrive])

  const addFiles = useCallback(
    (files: readonly File[]): number => {
      if (refuseIfCoDrive()) return 0
      const now = new Date()
      let added = 0
      for (const file of files) {
        const refusal = addRefusal(itemsRef.current.length, file)
        if (refusal) {
          toast.warning(refusal, { timeout: 6000 })
          if (itemsRef.current.length >= MAX_ATTACHMENTS) return added
          continue
        }
        const id = nextId()
        const uploadName = safeUploadName(file.name, file.type, now, seq.current)
        const kind = kindFor(file.name || uploadName, file.type)
        const item: Attachment = {
          id,
          uploadName,
          kind,
          status: 'uploading',
          path: null,
          error: null,
          uploadId: null,
          uploadChatId: null,
          conversion: null,
          deliveryWarning: null,
          previewUrl: file.type.startsWith('image/') ? URL.createObjectURL(file) : null,
          settled: null,
          file,
        }
        commitItems([...itemsRef.current, item])
        added += 1
        const settled = upload(item, file)
        patch(id, (current) => ({ ...current, settled }))
      }
      return added
    },
    [refuseIfCoDrive, commitItems, nextId, patch, upload],
  )

  const refuseIfFull = useCallback(() => {
    const refusal = addRefusal(itemsRef.current.length)
    if (!refusal) return false
    toast.warning(refusal)
    return true
  }, [])

  const uploadFromDialog = useCallback(
    async (file: File, kind: UploadKind, table?: TableRequest): Promise<UploadResult | null> => {
      if (refuseIfCoDrive() || refuseIfFull()) return null
      const chat = await ensureChat()
      seq.current += 1
      const uploadName = safeUploadName(file.name, file.type, new Date(), seq.current)
      const result = await uploads.upload(file, uploadName, kind, chat, table)
      warnDelivery(result.delivery_warning)
      if (refuseIfFull()) return result
      commitItems([
        ...itemsRef.current,
        readyAttachment(nextId(), {
          uploadName,
          path: result.workspace_path || `uploads/${uploadName}`,
          kind,
          uploadId: result.upload_id ?? null,
          uploadChatId: chat,
          deliveryWarning: result.delivery_warning ?? null,
        }),
      ])
      return result
    },
    [refuseIfCoDrive, refuseIfFull, ensureChat, uploads, commitItems, nextId],
  )

  const attachExisting = useCallback(
    async (row: UploadRow): Promise<AttachExistingOutcome> => {
      if (refuseIfCoDrive() || refuseIfFull()) return 'full'
      const chat = await ensureChat()
      const result = await uploads.attach(row.id, chat)
      if (currentChatId() !== chat) {
        toast.warning(`${result.filename} was attached to the other conversation, not this one.`)
        return 'elsewhere'
      }
      warnDelivery(result.delivery_warning)
      if (refuseIfFull()) return 'full'
      commitItems([
        readyAttachment(`att-existing-${result.id}`, {
          uploadName: result.filename,
          path: `uploads/${result.filename}`,
          kind: kindFor(result.filename, ''),
          uploadId: result.id,
          uploadChatId: chat,
          conversion: row.conversion ?? null,
          deliveryWarning: result.delivery_warning ?? null,
        }),
        ...itemsRef.current.filter((item) => item.id !== `att-existing-${result.id}`),
      ])
      toast.success(`${result.filename} is ready to use in this conversation.`)
      return 'attached'
    },
    [refuseIfCoDrive, refuseIfFull, ensureChat, uploads, currentChatId, commitItems],
  )

  const stage = useCallback(
    (item: StagedArtifact): StageOutcome => {
      const { outcome, staged } = stageArtifact(artifactsRef.current, item)
      if (outcome === 'added') commitArtifacts(staged)
      return outcome
    },
    [commitArtifacts],
  )

  const stageRow = useCallback((row: ArtifactRow) => stage(itemFromRow(row)), [stage])

  const remove = useCallback(
    (id: string) => {
      const item = itemsRef.current.find((i) => i.id === id)
      if (item?.previewUrl) URL.revokeObjectURL(item.previewUrl)
      commitItems(itemsRef.current.filter((i) => i.id !== id))
    },
    [commitItems],
  )

  const removeArtifact = useCallback(
    (ref: string) => commitArtifacts(artifactsRef.current.filter((a) => a.ref !== ref)),
    [commitArtifacts],
  )

  const take = useCallback((): TakenAttachments => {
    const taken = { uploads: itemsRef.current, artifacts: artifactsRef.current }
    commitItems([])
    commitArtifacts([])
    return taken
  }, [commitItems, commitArtifacts])

  const snapshot = useCallback(
    (): TakenAttachments => ({ uploads: itemsRef.current, artifacts: artifactsRef.current }),
    [],
  )

  const restore = useCallback(
    (taken: TakenAttachments) => {
      if (isEmptyTaken(taken)) return
      const known = new Set(itemsRef.current.map((item) => item.id))
      const revived = taken.uploads
        .filter((item) => !known.has(item.id))
        .map((item): Attachment => {
          const base = { ...item, previewUrl: null, settled: null }
          return item.status === 'error' && item.file
            ? { ...base, status: 'uploading', error: null }
            : base
        })
      commitItems([...revived, ...itemsRef.current])
      for (const item of revived) {
        if (item.status !== 'uploading' || !item.file) continue
        const settled = upload(item, item.file)
        patch(item.id, (current) => ({ ...current, settled }))
      }
      commitArtifacts(restoreArtifacts(artifactsRef.current, taken.artifacts))
    },
    [commitItems, commitArtifacts, upload, patch],
  )

  const discard = useCallback(
    (taken: TakenAttachments) => {
      const ids = new Set(taken.uploads.map((item) => item.id))
      const refs = new Set(taken.artifacts.map((a) => a.ref))
      commitItems(itemsRef.current.filter((item) => !ids.has(item.id)))
      commitArtifacts(artifactsRef.current.filter((a) => !refs.has(a.ref)))
    },
    [commitItems, commitArtifacts],
  )

  useEffect(
    () => () => {
      for (const item of itemsRef.current) if (item.previewUrl) URL.revokeObjectURL(item.previewUrl)
    },
    [],
  )

  return {
    items,
    artifacts,
    count: items.length + artifacts.length,
    addFiles,
    uploadFromDialog,
    attachExisting,
    stage,
    stageRow,
    remove,
    removeArtifact,
    take,
    snapshot,
    restore,
    discard,
    refuseIfFull,
    refuseIfCoDrive,
  }
}

export type ComposerAttachments = ReturnType<typeof useComposerAttachments>
