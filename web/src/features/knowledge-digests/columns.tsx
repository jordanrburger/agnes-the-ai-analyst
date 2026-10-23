import { StatusMark, type Column } from '../../patterns'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import type { DigestPreview } from './types'

export function searchText(d: DigestPreview): string[] {
  return [d.slug, d.title]
}

function digestStatus(status: string): { tone: StatusTone; label: string } {
  if (status === 'fresh') return { tone: 'ready', label: 'Fresh' }
  if (status === 'stale') return { tone: 'needs-you', label: 'Stale' }
  if (status === 'pending') return { tone: 'scheduled', label: 'Pending' }
  return { tone: 'draft', label: sentenceWord(status || 'unknown') }
}

export function StatusPill({ status, reason }: { status: string; reason?: string | null }) {
  return (
    <span title={reason ?? undefined}>
      <StatusMark {...digestStatus(status)} />
    </span>
  )
}

const MUTED = { color: 'var(--ds-text-muted)' } as const

export const DIGEST_COLUMNS: Column<DigestPreview>[] = [
  { id: 'title', header: 'Title', cell: (d) => <span className="kd-title">{d.title}</span> },
  { id: 'slug', header: 'Slug', cell: (d) => <span className="kd-slug">{d.slug}</span> },
  {
    id: 'sources',
    header: 'Sources',
    headTitle: 'Number of source collections feeding this digest',
    cell: (d) =>
      d.source_corpus_ids.length > 0 ? (
        <span className="kd-sources-count">{d.source_corpus_ids.length}</span>
      ) : (
        <span style={MUTED}>0</span>
      ),
  },
  {
    id: 'status',
    header: 'Status',
    cell: (d) => <StatusPill status={d.status} reason={d.status_reason} />,
  },
  {
    id: 'generated',
    header: 'Generated',
    cell: (d) => (d.generated_at ? d.generated_at : <span style={MUTED}>never</span>),
  },
  {
    id: 'model',
    header: 'Model',
    cell: (d) => (d.model ? d.model : <span style={MUTED}>—</span>),
  },
]

export function digestRowActions(
  d: DigestPreview,
  onEdit: (d: DigestPreview) => void,
  onDelete: (d: DigestPreview) => void,
) {
  return (
    <div className="row-actions">
      <button className="icon-btn primary" data-act="edit" data-id={d.id} onClick={() => onEdit(d)}>
        Edit
      </button>
      <button
        className="icon-btn danger"
        data-act="delete"
        data-id={d.id}
        data-title={d.title}
        onClick={() => onDelete(d)}
      >
        Delete
      </button>
    </div>
  )
}
