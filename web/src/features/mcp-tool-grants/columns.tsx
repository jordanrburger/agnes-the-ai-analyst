import { Badge } from '@keboola/design'
import type { Column } from '../../patterns'
import { KindGlyph } from '../../patterns'
import type { GroupGrantRow } from './types'

const MUTED = { color: 'var(--ds-text-secondary)' }

type OriginColor = 'orange' | 'gray' | 'green'

const ORIGIN_COLOR: Record<string, OriginColor> = {
  system: 'orange',
  custom: 'gray',
  google_sync: 'green',
}

function originOf(row: GroupGrantRow): string {
  return row.group.origin || (row.group.is_system ? 'system' : 'custom')
}

function OriginBadge({ row }: { row: GroupGrantRow }) {
  const origin = originOf(row)
  return (
    <Badge color={ORIGIN_COLOR[origin] ?? 'gray'} variant="pill">
      {origin.replace('_', ' ')}
    </Badge>
  )
}

function GroupName({ row }: { row: GroupGrantRow }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <KindGlyph kind="group" />
      {row.group.name}
      <OriginBadge row={row} />
    </span>
  )
}

export function matchesFilter(row: GroupGrantRow, term: string): boolean {
  const needle = term.trim().toLowerCase()
  if (!needle) return true
  return (
    row.group.name.toLowerCase().includes(needle) ||
    (row.group.description ?? '').toLowerCase().includes(needle)
  )
}

export function groupGrantColumns(
  onToggle: (row: GroupGrantRow) => void,
  pendingIds: readonly string[],
): Column<GroupGrantRow>[] {
  return [
    {
      id: 'access',
      header: '',
      className: 'num',
      col: { width: '40px' },
      cell: (row) => (
        <input
          type="checkbox"
          checked={row.granted}
          disabled={pendingIds.includes(row.group.id)}
          aria-label={`Grant ${row.group.name}`}
          onChange={() => onToggle(row)}
        />
      ),
    },
    {
      id: 'group',
      header: 'Group',
      cell: (row) => <GroupName row={row} />,
    },
    {
      id: 'description',
      header: 'Description',
      cell: (row) => <span style={MUTED}>{row.group.description}</span>,
    },
  ]
}
