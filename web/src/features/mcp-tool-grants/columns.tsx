import { Badge, Checkbox } from '@keboola/design'
import type { Column } from '../../patterns'
import { KindGlyph } from '../../patterns'
import type { GroupGrantRow } from './types'

const MUTED = { color: 'var(--ds-text-secondary)' }

type OriginColor = 'orange-inverse' | 'gray-inverse' | 'green-inverse'

const ORIGIN_COLOR: Record<string, OriginColor> = {
  system: 'orange-inverse',
  custom: 'gray-inverse',
  google_sync: 'green-inverse',
}

function originOf(row: GroupGrantRow): string {
  return row.group.origin || (row.group.is_system ? 'system' : 'custom')
}

function OriginBadge({ row }: { row: GroupGrantRow }) {
  const origin = originOf(row)
  return (
    <Badge color={ORIGIN_COLOR[origin] ?? 'gray-inverse'} variant="pill">
      {origin.replace('_', ' ')}
    </Badge>
  )
}

function GroupName({ row }: { row: GroupGrantRow }) {
  return (
    <span className="tw:flex tw:h-5 tw:items-center tw:gap-1.5">
      <span className="tw:block tw:size-4 tw:shrink-0 tw:text-muted-foreground">
        <KindGlyph kind="group" />
      </span>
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

export interface MutatingGrantColumn {
  onToggle: (row: GroupGrantRow) => void
}

function mutatingColumn(
  mutating: MutatingGrantColumn,
  pendingIds: readonly string[],
): Column<GroupGrantRow> {
  return {
    id: 'allow_mutating',
    header: 'Can run mutating calls',
    cell: (row) => (
      <span className="tw:flex tw:h-5 tw:items-center">
        <Checkbox
          checked={row.granted && row.allowMutating}
          disabled={!row.granted || pendingIds.includes(row.group.id)}
          aria-label={`Allow ${row.group.name} to run mutating calls`}
          onCheckedChange={() => mutating.onToggle(row)}
        />
      </span>
    ),
  }
}

export function groupGrantColumns(
  onToggle: (row: GroupGrantRow) => void,
  pendingIds: readonly string[],
  mutating?: MutatingGrantColumn,
): Column<GroupGrantRow>[] {
  const columns: Column<GroupGrantRow>[] = [
    {
      id: 'access',
      header: '',
      className: 'num',
      col: { width: '40px' },
      cell: (row) => (
        <span className="tw:flex tw:h-5 tw:items-center">
          <Checkbox
            checked={row.granted}
            disabled={pendingIds.includes(row.group.id)}
            aria-label={`Grant ${row.group.name}`}
            onCheckedChange={() => onToggle(row)}
          />
        </span>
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
  return mutating ? [...columns, mutatingColumn(mutating, pendingIds)] : columns
}
