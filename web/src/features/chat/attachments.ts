import type { StagedArtifact } from './artifactPick'

export const MAX_ATTACHMENTS = 8
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024

export type UploadKind = 'data' | 'image' | 'document'
export type UploadStatus = 'uploading' | 'ready' | 'error'

export interface Attachment {
  id: string
  uploadName: string
  kind: UploadKind
  status: UploadStatus
  path: string | null
  error: string | null
  uploadId: string | null
  uploadChatId: string | null
  deliveryWarning: string | null
  previewUrl: string | null
  settled: Promise<Attachment> | null
  file: File | null
}

export interface ReadyAttachment extends Attachment {
  path: string
}

export interface UploadRow {
  id: string
  filename: string
  owner_chat_id: string | null
  visible_chat_ids: string[]
  created_at?: string | null
}

export interface TakenAttachments {
  uploads: readonly Attachment[]
  artifacts: readonly StagedArtifact[]
}

export const EMPTY_TAKEN: TakenAttachments = { uploads: [], artifacts: [] }

export const isEmptyTaken = (taken: TakenAttachments) =>
  taken.uploads.length === 0 && taken.artifacts.length === 0

const DATA_EXTENSIONS = ['csv', 'parquet', 'xlsx', 'xls']
const IMAGE_EXTENSIONS = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg']
const THUMBNAIL_EXTENSIONS = ['png', 'jpg', 'jpeg', 'gif', 'webp']

const MIME_EXTENSIONS: Readonly<Record<string, string>> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/gif': 'gif',
  'image/webp': 'webp',
  'image/svg+xml': 'svg',
  'application/pdf': 'pdf',
  'text/plain': 'txt',
  'text/markdown': 'md',
  'text/csv': 'csv',
}

const pad = (n: number) => String(n).padStart(2, '0')

export const stampFor = (date: Date) =>
  `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`

const extensionOf = (name: string) => {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : ''
}

export const safeUploadName = (rawName: string, mime: string, date: Date, seq: number) => {
  const dot = rawName.lastIndexOf('.')
  const given = extensionOf(rawName)
  const ext = /^[a-z0-9]{1,8}$/.test(given) ? given : (MIME_EXTENSIONS[mime.toLowerCase()] ?? 'bin')
  const rawStem = (dot > 0 ? rawName.slice(0, dot) : rawName)
    .replace(/[^A-Za-z0-9._-]+/g, '_')
    .replace(/_+/g, '_')
    .replace(/^[^A-Za-z0-9]+/, '')
    .slice(0, 60)
  const stem = !rawStem || rawStem.toLowerCase() === 'image' ? 'pasted' : rawStem
  return `${stem}-${stampFor(date)}-${seq}.${ext}`
}

export const kindFor = (name: string, mime: string): UploadKind => {
  const ext = extensionOf(name)
  if (DATA_EXTENSIONS.includes(ext)) return 'data'
  if (mime.toLowerCase().startsWith('image/') || IMAGE_EXTENSIONS.includes(ext)) return 'image'
  return 'document'
}

export const thumbnailable = (name: string) => THUMBNAIL_EXTENSIONS.includes(extensionOf(name))

export const mediaKindFor = (name: string, mime: string): UploadKind =>
  kindFor(name, mime) === 'image' ? 'image' : 'document'

export const addRefusal = (count: number, file?: { name: string; size: number }) => {
  if (count >= MAX_ATTACHMENTS) return `Up to ${MAX_ATTACHMENTS} attachments per message.`
  if (file && file.size > MAX_UPLOAD_BYTES)
    return `${file.name || 'That file'} is over the 20 MB attachment limit.`
  return null
}

export const isReady = (item: Attachment): item is ReadyAttachment =>
  item.status === 'ready' && item.path !== null

export const uploadLine = (file: { kind: UploadKind; path: string }) =>
  file.kind === 'image'
    ? `[Attached image: ${file.path} — open it with the Read tool before answering.]`
    : `[Attached file: ${file.path} — read it from your working directory before answering.]`

export const composeText = (text: string, files: readonly ReadyAttachment[]) => {
  const lines = files.map(uploadLine).filter((line) => !text.includes(line))
  return [text.trim(), lines.join('\n')].filter(Boolean).join('\n\n')
}

export const stripLines = (text: string, files: readonly Attachment[]) => {
  const drop = new Set(files.filter(isReady).map(uploadLine))
  return text
    .split('\n')
    .filter((line) => !drop.has(line.trim()))
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

export const settleUploads = async (items: readonly Attachment[]) => {
  const done = await Promise.all(items.map((item) => item.settled ?? Promise.resolve(item)))
  return { ready: done.filter(isReady), failed: done.filter((item) => !isReady(item)) }
}

export const keepForChat = (items: readonly Attachment[], next: string | null) =>
  next ? items.filter((item) => item.uploadChatId === next) : []

export const needsCarry = (item: Attachment, chatId: string): item is ReadyAttachment =>
  isReady(item) && item.uploadChatId !== null && item.uploadChatId !== chatId

export const matchUpload = (rows: readonly UploadRow[], item: Attachment) =>
  rows.find(
    (row) =>
      row.filename === item.uploadName &&
      item.uploadChatId !== null &&
      row.visible_chat_ids.includes(item.uploadChatId),
  )

export interface StashedUpload {
  uploadName: string
  path: string
  kind: UploadKind
  uploadId: string | null
  uploadChatId: string | null
}

export const toStash = (items: readonly Attachment[]): StashedUpload[] =>
  items.filter(isReady).map((item) => ({
    uploadName: item.uploadName,
    path: item.path,
    kind: item.kind,
    uploadId: item.uploadId,
    uploadChatId: item.uploadChatId,
  }))

export const readyAttachment = (
  id: string,
  fields: Pick<ReadyAttachment, 'uploadName' | 'path' | 'kind'> &
    Partial<Pick<Attachment, 'uploadId' | 'uploadChatId' | 'deliveryWarning' | 'previewUrl'>>,
): ReadyAttachment => ({
  id,
  status: 'ready',
  error: null,
  uploadId: null,
  uploadChatId: null,
  deliveryWarning: null,
  previewUrl: null,
  settled: null,
  file: null,
  ...fields,
})

export const fromStash = (stashed: readonly StashedUpload[], nextId: () => string) =>
  stashed.map((item) => readyAttachment(nextId(), item))
