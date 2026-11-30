import { ApiError } from '../../api/errors'
import { momentText } from '../../patterns/moment'
import { formatBytes } from '../catalog-common/format'
import type { DeckRef } from '../../deck-preview/events'
import type { SessionFile } from './api'

export type FileRef = Pick<SessionFile, 'name' | 'path' | 'size_bytes'> &
  Partial<Pick<SessionFile, 'modified_at'>>

const OUTPUTS_PREFIX = 'outputs/'
const HELPER_SCRIPT = /\.(py|sh|bash|js|mjs|ts|rb|pl|ps1|bat)$/i
const DECK = /\.pptx$/i
const PUBLISHABLE = new Set(['html', 'htm', 'md', 'markdown'])

export interface Known {
  mtime: string | null
  size: number
}

export const isDeliverable = (file: FileRef) => file.path.startsWith(OUTPUTS_PREFIX)

export const isDeck = (file: FileRef) => DECK.test(file.name || file.path)

export const extensionOf = (name: string) => {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : ''
}

export const isPublishable = (file: FileRef) => PUBLISHABLE.has(extensionOf(file.name))

export const deliverablesFirst = <T extends FileRef>(files: readonly T[]): T[] => [
  ...files.filter(isDeliverable),
  ...files.filter((file) => !isDeliverable(file)),
]

export const withoutHelperScripts = <T extends FileRef>(files: readonly T[]): T[] => {
  const kept = files.filter((file) => !HELPER_SCRIPT.test(file.name || file.path))
  return kept.length > 0 ? kept : [...files]
}

export const knownFrom = (files: readonly SessionFile[]): Map<string, Known> =>
  new Map(
    files
      .filter(isDeliverable)
      .map((file) => [file.path, { mtime: file.modified_at ?? null, size: file.size_bytes }]),
  )

const savedAgain = (known: Known, file: SessionFile) =>
  (known.mtime !== null && !!file.modified_at && known.mtime !== file.modified_at) ||
  known.size !== file.size_bytes

export const saveStamp = (file: FileRef) =>
  `size:${file.size_bytes}${file.modified_at ? `@${file.modified_at}` : ''}`

export const decksFrom = (files: readonly SessionFile[]): DeckRef[] =>
  files.filter(isDeck).map((file) => ({
    path: file.path,
    name: file.name,
    version: saveStamp(file),
  }))

export interface Delivery {
  fresh: SessionFile[]
  rewritten: SessionFile[]
}

export const deliveryOf = (known: ReadonlyMap<string, Known>, files: readonly SessionFile[]) => {
  const deliverables = files.filter(isDeliverable)
  const previous = (file: SessionFile) => known.get(file.path)
  return {
    fresh: deliverables.filter((file) => !known.has(file.path)),
    rewritten: deliverables.filter((file) => {
      const before = previous(file)
      return isDeck(file) && before !== undefined && savedAgain(before, file)
    }),
  }
}

export const newestDeck = ({ fresh, rewritten }: Delivery): SessionFile | undefined =>
  [...rewritten.filter(isDeck), ...fresh.filter(isDeck)].pop()

export const fileWhen = (iso: string | null | undefined, now = new Date()) =>
  iso ? momentText(iso, now, { withDay: true }) : ''

export const fileDetail = (file: FileRef, now = new Date()) => {
  const dir = file.path.endsWith(file.name)
    ? file.path.slice(0, file.path.length - file.name.length)
    : ''
  return [
    dir && dir !== OUTPUTS_PREFIX ? dir : '',
    formatBytes(file.size_bytes) ?? '',
    fileWhen(file.modified_at, now),
  ]
    .filter(Boolean)
    .join(' · ')
}

const filesUrl = (
  chatId: string,
  verb: 'download' | 'preview' | 'thumb' | 'raw',
  filePath: string,
) =>
  `/api/chat/sessions/${encodeURIComponent(chatId)}/files/${verb}?path=${encodeURIComponent(filePath)}`

export const downloadHref = (chatId: string, filePath: string) =>
  filesUrl(chatId, 'download', filePath)

export const previewHref = (chatId: string, filePath: string) =>
  filesUrl(chatId, 'preview', filePath)

export const thumbHref = (chatId: string, filePath: string) => filesUrl(chatId, 'thumb', filePath)

export const rawHref = (chatId: string, filePath: string) => filesUrl(chatId, 'raw', filePath)

export const followDownload = (href: string, name: string) => {
  const link = document.createElement('a')
  link.href = href
  link.download = name
  link.hidden = true
  document.body.appendChild(link)
  link.click()
  link.remove()
}

export const downloadFile = (chatId: string, file: FileRef) =>
  followDownload(downloadHref(chatId, file.path), file.name)

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null

export const fileErrorMessage = (error: unknown, fallback: string): string => {
  if (!(error instanceof ApiError) || !isRecord(error.detail)) return fallback
  const detail = error.detail.detail
  if (typeof detail === 'string' && detail) return detail
  if (isRecord(detail)) {
    if (typeof detail.message === 'string' && detail.message) return detail.message
    if (typeof detail.error === 'string' && detail.error) return detail.error
  }
  return fallback
}

export interface PreviewTarget {
  previewUrl: string
  filename: string
  sizeLabel?: string
  downloadHref?: string
  downloadName?: string
}

export const previewTargetOf = (chatId: string, file: FileRef): PreviewTarget => ({
  previewUrl: previewHref(chatId, file.path),
  filename: file.name,
  sizeLabel: formatBytes(file.size_bytes) ?? undefined,
  downloadHref: downloadHref(chatId, file.path),
  downloadName: file.name,
})

const isSessionFilesUrl = (chatId: string, url: string, action: 'preview' | 'download') => {
  try {
    const parsed = new URL(url, 'https://preview.invalid')
    return (
      parsed.origin === 'https://preview.invalid' &&
      !url.startsWith('//') &&
      parsed.pathname === `/api/chat/sessions/${encodeURIComponent(chatId)}/files/${action}`
    )
  } catch {
    return false
  }
}

export const isSessionPreviewUrl = (chatId: string, url: string): boolean =>
  isSessionFilesUrl(chatId, url, 'preview')

export const isSessionDownloadUrl = (chatId: string, url: string): boolean =>
  isSessionFilesUrl(chatId, url, 'download')

export const asPreviewTarget = (chatId: string | null, detail: unknown): PreviewTarget | null => {
  if (!chatId || !isRecord(detail)) return null
  const { previewUrl, filename, sizeLabel, downloadHref: href, downloadName } = detail
  if (typeof previewUrl !== 'string' || typeof filename !== 'string') return null
  if (!isSessionPreviewUrl(chatId, previewUrl)) return null
  return {
    previewUrl,
    filename,
    sizeLabel: typeof sizeLabel === 'string' ? sizeLabel : undefined,
    downloadHref: typeof href === 'string' && isSessionDownloadUrl(chatId, href) ? href : undefined,
    downloadName: typeof downloadName === 'string' ? downloadName : undefined,
  }
}

export const sessionFileOf = (value: unknown): SessionFile | null => {
  if (typeof value !== 'object' || value === null) return null
  const path = Reflect.get(value, 'path')
  const name = Reflect.get(value, 'name')
  const size = Reflect.get(value, 'size_bytes')
  if (typeof path !== 'string' || typeof name !== 'string' || typeof size !== 'number') return null
  const modified = Reflect.get(value, 'modified_at')
  return {
    path,
    name,
    size_bytes: size,
    modified_at: typeof modified === 'string' ? modified : null,
  }
}
