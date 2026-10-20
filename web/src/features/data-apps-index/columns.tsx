import type { ReactNode } from 'react'
import { Badge } from '@keboola/design'
import {
  IndexCardLink,
  OverflowMenu,
  Timestamp,
  type Column,
  type OverflowMenuItem,
} from '../../patterns'
import { STATUS_INK, type StatusTone } from '../../theme/status-ink'
import { AppArt } from './appArt'
import { opensOf, type DataAppRow } from './types'

type BadgeColor = 'green-inverse' | 'blue-inverse' | 'amber-inverse' | 'red' | 'gray-inverse'

const STATE_BADGE_COLOR: Record<string, BadgeColor> = {
  running: 'green-inverse',
  deploying: 'blue-inverse',
  sleeping: 'amber-inverse',
  error: 'red',
}

function stateBadge(row: DataAppRow) {
  if (row.kind === 'linked') return <Badge color="gray-inverse">External link</Badge>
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

export function stateLabel(row: DataAppRow): string {
  return row.kind === 'linked' ? 'External link' : row.state
}

export const STATE_TONE: Record<string, StatusTone> = {
  running: 'success',
  deploying: 'info',
  sleeping: 'warning',
  error: 'destructive',
}

export function dataAppCard(
  row: DataAppRow,
  menu: OverflowMenuItem[] = [],
  onActivate?: () => void,
) {
  const deployed = row.kind === 'linked' ? null : row.last_deploy_at
  const opens = opensOf(row)
  const meta: ReactNode[] = [
    row.kind === 'linked' ? 'Keboola' : row.owner_email,
    ...(deployed ? [<Timestamp key="deployed" value={deployed} />] : []),
    ...(opens ? [`${opens.total} ${opens.total === 1 ? 'open' : 'opens'}`] : []),
  ]
  return (
    <IndexCardLink
      href={`/apps/detail/${row.slug}`}
      onActivate={onActivate}
      media={
        row.cover_url ? (
          <img
            src={row.cover_url}
            alt=""
            loading="lazy"
            style={{ width: '100%', height: '100%', objectFit: 'cover' }}
          />
        ) : (
          <AppArt name={row.name} slug={row.slug} description={row.effective_description} />
        )
      }
      actions={
        menu.length > 0 ? (
          <OverflowMenu label={`More actions for ${row.name}`} items={menu} />
        ) : undefined
      }
      title={row.name}
      description={row.effective_description || undefined}
      detail={
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-1.5">
          <span style={STATUS_INK[STATE_TONE[row.state] ?? 'neutral']}>{stateLabel(row)}</span>
          {meta.map((part, index) => (
            <span key={index}>· {part}</span>
          ))}
        </span>
      }
    />
  )
}
