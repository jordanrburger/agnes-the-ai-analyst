import { shortDate, toDate } from '../../patterns/moment'
import type { CommentThread } from './api'
import { hasCommentImages, plainCommentImages } from './commentImages'
import { pluralize } from '../../patterns/pluralize'

export const COMMENT_TITLE_MAX = 200
export const COMMENT_BODY_MAX = 204800

const lines = (body: string | null | undefined) =>
  plainCommentImages(String(body ?? ''))
    .trim()
    .split('\n')
    .filter((line) => line.trim())

export const isDocument = (row: CommentThread) => row.kind === 'document'

export const commentHeading = (row: CommentThread): string => {
  if (!isDocument(row)) {
    const exact = row.selector && 'exact' in row.selector ? row.selector.exact : ''
    return `“${String(exact ?? '').slice(0, 120)}”`
  }
  const first =
    plainCommentImages(String(row.body ?? ''))
      .trim()
      .split('\n')[0] ?? ''
  return row.title || first.replace(/^#+\s*/, '').slice(0, 120) || 'Document comment'
}

export const commentPreview = (row: CommentThread) =>
  lines(row.body).slice(0, 3).join(' ').slice(0, 280)

export const commentExpandable = (row: CommentThread) =>
  isDocument(row) || lines(row.body).length > 3 || hasCommentImages(row.body)

export const commentStatusText = (row: CommentThread) =>
  row.status === 'addressed'
    ? `Addressed in v${row.addressed_in_version ?? '?'}`
    : row.status === 'dismissed'
      ? 'Dismissed'
      : 'Open'

export const originallyLabel = (row: {
  imported_author_name?: string | null
  imported_created_at?: string | null
}): string | null => {
  const name = row.imported_author_name?.trim()
  const at = toDate(row.imported_created_at)
  const parts = [name, at ? shortDate(at) : ''].filter(Boolean)
  return parts.length ? `Originally ${parts.join(', ')}` : null
}

const importedLead = (row: {
  imported_author_name?: string | null
  imported_created_at?: string | null
}): string | null => {
  const name = row.imported_author_name?.trim()
  const at = toDate(row.imported_created_at)
  const parts = [name, at ? shortDate(at) : ''].filter(Boolean)
  return parts.length ? parts.join(', ') : null
}

export const commentMeta = (row: CommentThread, importedFirst = false) => {
  const replies = (row.replies ?? []).length
  const original = importedFirst ? importedLead(row) : null
  return [
    ...(original
      ? [original, `imported by ${row.author_name || 'a reader'}`]
      : [
          row.author_name || 'a reader',
          ...(originallyLabel(row) ? [originallyLabel(row) as string] : []),
        ]),
    `on v${row.version_number ?? '?'}`,
    ...(replies ? [pluralize(replies, 'reply', 'replies')] : []),
  ].join(' · ')
}

export const emptyText = (filter: string, scope: string) =>
  `${filter === 'open' ? 'No open comments.' : 'No comments here.'}${scope === 'own' ? ' You see only your own comments.' : ''}`

export function guestDiscussionNote(visibility: string | null | undefined): string | null {
  if (visibility === 'all') return 'Invited guests can read this discussion, not only members.'
  if (visibility === 'own')
    return 'Invited guests can read the threads they start, including the replies in them.'
  return null
}
