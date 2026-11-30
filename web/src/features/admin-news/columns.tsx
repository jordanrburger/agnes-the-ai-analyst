import { StatusMark } from '../../patterns/StatusMark'
import { sentenceWord } from '../../patterns/statusWords'
import type { ReactNode } from 'react'
import { RowActions, Timestamp, type Column, type RowAction } from '../../patterns'
import type { NewsVersionSummary } from './api'

export function searchText(v: NewsVersionSummary): string[] {
  return [String(v.version), v.status, v.created_by ?? '', v.intro_preview]
}

export const VERSION_COLUMNS: Column<NewsVersionSummary>[] = [
  { id: 'version', header: 'v', cell: (v) => <strong>{v.version}</strong> },
  {
    id: 'status',
    header: 'Status',
    cell: (v) => (
      <StatusMark
        tone={v.published ? 'ready' : 'draft'}
        label={sentenceWord(v.status)}
        quiet
      />
    ),
  },
  { id: 'created', header: 'Created', cell: (v) => <Timestamp value={v.created_at} /> },
  { id: 'by', header: 'By', cell: (v) => v.created_by ?? '' },
  {
    id: 'published',
    header: 'Published',
    cell: (v) => <Timestamp value={v.published_at} empty="" />,
  },
  { id: 'intro', header: 'Intro preview', cell: (v) => v.intro_preview },
]

export function versionRowActions(
  v: NewsVersionSummary,
  onUnpublish: (v: NewsVersionSummary) => void,
): ReactNode {
  if (!v.published) return null
  const actions: RowAction[] = [
    { label: 'Unpublish', tone: 'danger', onClick: () => onUnpublish(v) },
  ]
  return <RowActions actions={actions} />
}
