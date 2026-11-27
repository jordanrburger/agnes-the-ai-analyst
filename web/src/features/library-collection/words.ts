import type { StatusTone } from '../../patterns'
import type { CollectionFile, CollectionPage, FileStatus } from './types'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

export const STATUS_LABEL: Record<FileStatus, string> = {
  indexed: 'Indexed',
  processing: 'Processing',
  pending: 'Pending',
  needs_review: 'Needs review',
  rejected: 'Rejected',
}

const STATUS_TONE: Record<string, StatusTone> = {
  indexed: 'ready',
  processing: 'running',
  pending: 'running',
  rejected: 'failed',
  needs_review: 'needs-you',
}

export const statusTone = (status: string): StatusTone => STATUS_TONE[status] ?? 'running'

export const statusWord = (status: string): string => {
  const words = (status || 'pending').replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1).toLowerCase()
}

export const isFileStatus = (value: string): value is FileStatus => value in STATUS_LABEL

export const isSingle = (page: CollectionPage): boolean =>
  !page.is_folder && page.files_total_all === 1

export const noun = (page: CollectionPage): 'file' | 'folder' | 'collection' =>
  page.is_folder ? 'folder' : isSingle(page) ? 'file' : 'collection'

export const pageTitle = (page: CollectionPage): string =>
  page.name || page.single_file?.filename || ''

export const pageDescription = (page: CollectionPage): string =>
  page.description ||
  (isSingle(page)
    ? 'One file in your library — add more to build a collection.'
    : 'The files in this collection, indexed so your agents can search them.')

export const filesNotReady = (page: CollectionPage): number =>
  page.files_total_all - page.files_indexed_total

export const filesCount = (n: number): string => pluralize(n, 'file')

export const headerMeta = (page: CollectionPage): string =>
  isSingle(page) && page.single_file
    ? `${page.single_file.filename} · ${page.single_file.size_label}`
    : filesCount(page.files_total_all)

export const fileMeta = (file: CollectionFile): string => {
  if (file.bundle_children != null)
    return `archive · ${file.bundle_children} files · ${file.bundle_indexed ?? 0} indexed`
  if (file.from_archive) return `${file.file_type || 'file'} · from archive`
  return file.file_type || 'file'
}

export const folderLabel = (file: CollectionFile): string => (file.path_segments ?? []).join(' / ')

export const fileNote = (file: CollectionFile): string => {
  const status = file.processing_status
  if (status === 'pending' || status === 'processing') return ''
  if (status === 'indexed' && fileKind(file.file_type) === 'table') return ''
  return file.reason ?? ''
}

export const fileKind = (fileType: string): 'table' | 'image' | 'doc' => {
  if (['csv', 'tsv', 'xlsx', 'xlsm', 'xls', 'parquet', 'json', 'jsonl'].includes(fileType))
    return 'table'
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'tif', 'tiff'].includes(fileType)) return 'image'
  return 'doc'
}

export const askPrompt = (page: CollectionPage): string =>
  `Search the ${pageTitle(page)} ${noun(page)} and answer from its files.`

export const filterNote = (page: CollectionPage): string => {
  const matches = page.q ? ` ${pluralWord(page.files_total, 'matches', 'match')} “${page.q}”` : ''
  const status = page.status
    ? ` with status ${(isFileStatus(page.status) ? STATUS_LABEL[page.status] : page.status).toLowerCase()}`
    : ''
  return `${page.files_total} of ${pluralize(page.files_total_all, 'file')}${matches}${status}.`
}

export const shareNote = (page: CollectionPage): string =>
  isSingle(page)
    ? 'Sharing covers this file. If it grows into a collection, the same sharing covers every file added to it.'
    : 'Covers every file in it. A file can also be shared on its own from its page.'

export const deleteFileMessage = 'It stops being searchable immediately, and this cannot be undone.'

export const deleteCollectionMessage = (page: CollectionPage): string =>
  `It holds ${pluralize(page.files_total_all, 'file')}. They stop being searchable by your agents immediately, and their text, stored copies and the graph claims taken from them are deleted in the background. This cannot be undone.`

export const REINDEX_FAILED = 'the reindex did not finish, try again or tell an admin'

export const REINDEX_REFUSALS: Record<string, string> = {
  folder_not_reindexable: 'this folder cannot be reindexed from here',
  sharepoint_unavailable: 'SharePoint did not answer, try again in a minute',
  folder_moved: 'the folder moved in SharePoint, search for its new path and try again',
  destinations_changed: "the folder's permissions changed, reload the page and try again",
  access_revoked: 'you can no longer read everything this folder feeds',
  scope_gone: 'this folder is no longer synced from SharePoint',
  folder_is_large:
    'the folder grew past 5,000 files since the page loaded, reload the page and try again',
  reindex_failed: REINDEX_FAILED,
}

export const reindexSizeText = (level: string, files: number): string => {
  const n = formatNumber(files)
  return level === 'warning'
    ? `This folder has about ${n} files. Reindexing it may take hours. Reindex a subfolder instead if you can.`
    : `This folder has about ${n} files. Reindexing it may take several minutes. A subfolder is faster.`
}

const VISIBILITY_HINT: Record<string, string> = {
  private: 'only you can see this',
  shared: 'shared with specific groups',
  workspace: 'everyone in the organization can see this',
  public: 'anyone with the link can open this',
}

export const sharingActionLabel = (page: CollectionPage, label: string): string =>
  `Sharing: ${label} — ${VISIBILITY_HINT[page.visibility] ?? VISIBILITY_HINT.private}. Change who can see ${pageTitle(page) || 'this item'}.`

export const reopenIn = (href: string, collectionId: string): string => {
  const [path, query = ''] = href.split('?')
  const params = new URLSearchParams(query)
  params.set('open', collectionId)
  return `${path}?${params.toString()}`
}

export const folderName = (path: string): string => path.split('/').filter(Boolean).pop() ?? path

export const sharedWithLine = (names: readonly string[], canShare: boolean): string => {
  if (names.length === 0) return ''
  const list = names.join(', ')
  return canShare ? `Shared with ${list}` : `You have access through ${list}`
}

export interface UploadTarget {
  id: string
  files: File[]
  folder: string
  place: string
  replaced: string[]
  copies: string[]
}

export const sameNameTwice = (files: readonly File[]): string | undefined => {
  const seen = new Set<string>()
  for (const file of files) {
    if (seen.has(file.name)) return file.name
    seen.add(file.name)
  }
  return undefined
}

export const uploadPath = (folder: string, name: string): string =>
  folder ? `${folder}/${name}` : name

const storedPath = (file: CollectionFile): string => (file.path ?? '').replace(/^\/+/, '')

export const clashes = (
  files: readonly File[],
  folder: string,
  here: readonly CollectionFile[],
): { replaced: string[]; copies: string[] } => {
  const paths = new Set(here.map(storedPath))
  const names = new Set(here.map((file) => file.filename))
  const replaced = files.filter((f) => paths.has(uploadPath(folder, f.name))).map((f) => f.name)
  const copies = files
    .filter((f) => !paths.has(uploadPath(folder, f.name)) && names.has(f.name))
    .map((f) => f.name)
  return { replaced, copies }
}

export const clashTitle = (target: UploadTarget): string => {
  const names = [...target.replaced, ...target.copies]
  if (target.replaced.length === 0)
    return names.length === 1
      ? `Add another “${names[0]}”?`
      : `Add ${filesCount(names.length)} again?`
  return names.length === 1 ? `Replace “${names[0]}”?` : `Replace ${filesCount(names.length)}?`
}

export const clashMessage = (target: UploadTarget): string => {
  const parts: string[] = []
  if (target.replaced.length === 1)
    parts.push(
      `A file with this name is already in ${target.place}. Replacing keeps the same link and updates the contents your agents search.`,
    )
  else if (target.replaced.length > 1)
    parts.push(
      `${target.replaced.join(', ')} are already in ${target.place}. Replacing keeps the same links and updates the contents your agents search.`,
    )
  if (target.copies.length)
    parts.push(
      `${target.copies.join(', ')} ${pluralWord(target.copies.length, 'is', 'are')} already here from an earlier upload, so ${pluralWord(target.copies.length, 'it', 'they')} will be added as a second copy.`,
    )
  return parts.join(' ')
}

export const clashConfirm = (target: UploadTarget): string =>
  target.replaced.length ? 'Replace' : 'Add anyway'

export const uploadedMessage = (target: UploadTarget, rejected: boolean): string => {
  if (rejected) return `Added to ${target.place}, but some files were rejected`
  const added = target.files.length - target.replaced.length
  const replaced = target.replaced.length
  if (!replaced) return `Added ${filesCount(added)} to ${target.place}`
  if (!added) return `Replaced ${filesCount(replaced)} in ${target.place}`
  return `Added ${filesCount(added)} to ${target.place} and replaced ${filesCount(replaced)}`
}
