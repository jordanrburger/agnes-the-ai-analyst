import type { Column } from '../../patterns'
import type { DigestPreview } from './types'

export function matchesFilter(d: DigestPreview, filter: string): boolean {
  const q = filter.trim().toLowerCase()
  if (!q) return true
  return d.slug.toLowerCase().includes(q) || d.title.toLowerCase().includes(q)
}

export function StatusPill({ status, reason }: { status: string; reason?: string | null }) {
  const label = status ? status.charAt(0).toUpperCase() + status.slice(1) : ''
  return (
    <span className={'status-pill status-' + status} title={reason ?? undefined}>
      {label}
    </span>
  )
}

const MUTED = { color: 'var(--ds-text-muted)' } as const

// The spans and the .row-actions wrapper are not decoration: the shared
// stylesheet (app/web/static/css/knowledge_digests.css) styles the cells
// through them, so a row without them renders unlike its Jinja twin.
export const DIGEST_COLUMNS: Column<DigestPreview>[] = [
  { id: 'title', header: 'Title', cell: (d) => <span className="kd-title">{d.title}</span> },
  { id: 'slug', header: 'Slug', cell: (d) => <span className="kd-slug">{d.slug}</span> },
  {
    id: 'sources',
    header: <span title="Number of source collections feeding this digest">Sources</span>,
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
