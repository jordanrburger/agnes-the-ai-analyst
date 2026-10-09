import { Badge } from '@keboola/design'
import type { Column } from '../../patterns'
import type { DataAppRow } from './types'

type BadgeColor = 'green-inverse' | 'blue-inverse' | 'amber-inverse' | 'red' | 'gray-inverse'

const STATE_BADGE_COLOR: Record<string, BadgeColor> = {
  running: 'green-inverse',
  deploying: 'blue-inverse',
  sleeping: 'amber-inverse',
  error: 'red',
}

function stateBadge(row: DataAppRow) {
  if (row.kind === 'linked') return <Badge color="gray-inverse">linked</Badge>
  return <Badge color={STATE_BADGE_COLOR[row.state] ?? 'gray-inverse'}>{row.state}</Badge>
}

function Muted({ children }: { children: string }) {
  return <span className="tw:text-muted-foreground">{children}</span>
}

function lastDeployedCell(row: DataAppRow) {
  if (row.kind === 'linked' || !row.last_deploy_at) return <Muted>—</Muted>
  return <>{row.last_deploy_at.replace('T', ' ').slice(0, 16)}</>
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
    cell: (r) => (r.kind === 'linked' ? <Muted>Keboola</Muted> : r.owner_email),
  },
  {
    id: 'last_deployed',
    header: 'Last deployed',
    cell: lastDeployedCell,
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
        <Muted>not running</Muted>
      ),
  },
]
