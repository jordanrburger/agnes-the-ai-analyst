import type { StatusTone } from '../../patterns'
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

export const indexingProse = (file: FilePage, brand: string): string => {
  if (file.processing_status === 'indexed')
    return 'This file is indexed — your agents can search it and answer from its contents.'
  if (file.processing_status === 'rejected')
    return 'This file was rejected during processing, so it is not searchable. Re-ingest it from the collection page once the cause is fixed.'
  if (file.processing_status === 'needs_review' && file.reingest_will_not_help)
    return `${brand} saved the table but cannot query it. Re-ingesting will not help, contact your ${brand} operator.`
  if (file.processing_status === 'needs_review')
    return 'This file needs review before it is searchable. An admin can re-ingest it from the collection page.'
  return 'This file is still being processed. It becomes searchable once indexing finishes.'
}

export const subtitle = (file: FilePage): string =>
  `One file in the ${file.collection_name} collection, with its own sharing.`

export const formatLine = (file: FilePage): string => {
  const type = file.file_type.toUpperCase() || 'File'
  return file.size_label ? `${type} · ${file.size_label}` : type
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
