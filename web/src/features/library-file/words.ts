import { levelOfVisibility, SHARING_LABEL, type StatusTone } from '../../patterns'
import type { FilePage } from './types'

export const statusLabel = (status: string): string => {
  if (status === 'indexed') return 'Indexed'
  if (status === 'rejected') return 'Rejected'
  if (status === 'needs_review') return 'Needs review'
  return status.charAt(0).toUpperCase() + status.slice(1)
}

const TONE: Record<string, StatusTone> = {
  indexed: 'ready',
  rejected: 'failed',
  needs_review: 'needs-you',
}

export const statusTone = (status: string): StatusTone => TONE[status] ?? 'running'

const REINGESTABLE = new Set(['rejected', 'needs_review', 'indexed'])

export const canReingest = (file: FilePage): boolean =>
  file.can_reingest && REINGESTABLE.has(file.processing_status)

export const indexingProse = (file: FilePage, brand: string): string => {
  const fix = canReingest(file)
    ? ' Once the cause is fixed, choose Re-ingest in the ⋯ menu.'
    : ' Someone who can edit this collection can re-ingest it.'
  if (file.processing_status === 'rejected')
    return `This file couldn’t be read, so your agents can’t search it.${fix}`
  if (file.processing_status === 'needs_review' && file.reingest_will_not_help)
    return `${brand} saved the table but can’t query it. Re-ingesting won’t help, so contact your ${brand} operator.`
  if (file.processing_status === 'needs_review')
    return `This file needs a look before your agents can search it.${fix}`
  return 'This file is still being read. Your agents can search it once that finishes.'
}

export const pageTitle = (file: FilePage): string =>
  file.collection_single ? file.collection_name : file.filename

export const ownShareLabel = (file: FilePage): string =>
  file.visibility === 'private' ? '' : SHARING_LABEL[levelOfVisibility(file.visibility)]

export const formatLine = (file: FilePage): string => {
  const type = file.file_type.toUpperCase() || 'File'
  const parts = [type, file.size_label ?? '']
  if (file.collection_single && file.filename !== file.collection_name) parts.push(file.filename)
  return parts.filter(Boolean).join(' · ')
}

export const askPrompt = (file: FilePage): string =>
  `Tell me what is in ${file.filename} from the ${file.collection_name} collection.`

const VISIBILITY_HINT: Record<string, string> = {
  private: 'only you can see this',
  shared: 'shared with specific groups',
  workspace: 'everyone in the organization can see this',
  public: 'anyone with the link can open this',
}

export const sharingActionLabel = (file: FilePage, label: string): string =>
  `Sharing: ${label} — ${VISIBILITY_HINT[file.visibility] ?? VISIBILITY_HINT.private}. Change who can see ${file.filename}.`

export const shareDialogNote = (file: FilePage): string =>
  `This file is shared on its own — the ${file.collection_name} collection is not affected.`
