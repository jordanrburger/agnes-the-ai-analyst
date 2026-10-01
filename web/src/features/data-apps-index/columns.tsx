import type { Column } from '../../patterns'
import type { DataAppRow } from './types'

const MUTED = { color: 'var(--ds-text-muted)' } as const

const STATE_BADGE_CLASS: Record<string, string> = {
  running: 'badge--success',
  deploying: 'badge--info',
  sleeping: 'badge--warn',
  error: 'badge--danger',
}

function stateBadge(row: DataAppRow) {
  if (row.kind === 'linked') return <span className="badge">linked</span>
  const accent = STATE_BADGE_CLASS[row.state]
  return <span className={accent ? `badge ${accent}` : 'badge'}>{row.state}</span>
}

export const dataAppColumns: Column<DataAppRow>[] = [
  {
    id: 'name',
    header: 'Name',
    cell: (r) => <a href={`/apps/detail/${r.slug}`}>{r.name}</a>,
  },
  { id: 'slug', header: 'Slug', cell: (r) => <code>{r.slug}</code> },
  { id: 'state', header: 'State', cell: stateBadge },
  {
    id: 'owner',
    header: 'Owner',
    cell: (r) => (r.kind === 'linked' ? <span style={MUTED}>Keboola</span> : r.owner_email),
  },
  {
    id: 'open',
    header: 'Open',
    cell: (r) =>
      r.reachable ? (
        <a href={r.url} target="_blank" rel="noopener">
          Open ↗
        </a>
      ) : (
        <span style={MUTED}>not running</span>
      ),
  },
]
