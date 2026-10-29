import type { CommentThread, CommentsResponse } from './api'

export const COMMENT_TITLE_MAX = 200
export const COMMENT_BODY_MAX = 204800

const lines = (body: string | null | undefined) =>
  String(body ?? '')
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
    String(row.body ?? '')
      .trim()
      .split('\n')[0] ?? ''
  return row.title || first.replace(/^#+\s*/, '').slice(0, 120) || 'Document comment'
}

export const commentPreview = (row: CommentThread) =>
  lines(row.body).slice(0, 3).join(' ').slice(0, 280)

export const commentExpandable = (row: CommentThread) =>
  isDocument(row) || lines(row.body).length > 3

export const commentStatusText = (row: CommentThread) =>
  row.status === 'addressed'
    ? `Addressed in v${row.addressed_in_version ?? '?'}`
    : row.status === 'dismissed'
      ? 'Dismissed'
      : 'Open'

export const commentMeta = (row: CommentThread) => {
  const replies = (row.replies ?? []).length
  return [
    row.author_name || 'a reader',
    `on v${row.version_number ?? '?'}`,
    ...(replies ? [`${replies} ${replies === 1 ? 'reply' : 'replies'}`] : []),
  ].join(' · ')
}

export const countsText = (counts: CommentsResponse['counts']) =>
  `${counts.open} open · ${counts.addressed} addressed · ${counts.dismissed} dismissed`

export const emptyText = (filter: string, scope: string) =>
  `${filter === 'open' ? 'No open comments.' : 'No comments here.'}${scope === 'own' ? ' You see only your own comments.' : ''}`
