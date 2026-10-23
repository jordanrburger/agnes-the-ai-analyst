import type { ReactNode } from 'react'
import { Badge } from '@keboola/design'
import { Link2, Server } from '@keboola/design/icons'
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

function kindBadge(row: DataAppRow) {
  return row.kind === 'linked' ? (
    <Badge color="gray-inverse">Linked</Badge>
  ) : (
    <Badge color="blue-inverse">Hosted</Badge>
  )
}

function stateBadge(row: DataAppRow) {
  if (row.kind === 'linked') return <Muted>—</Muted>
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
    cell: (r) => (
      <>
        <a href={`/apps/detail/${r.slug}`}>{r.name}</a>
        {r.visible_as_admin && <Muted> · Visible as admin</Muted>}
      </>
    ),
  },
  { id: 'slug', header: 'Slug', cell: (r) => <code>{r.slug}</code> },
  { id: 'kind', header: 'Kind', cell: kindBadge },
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

export function plainDescription(source: string | null | undefined): string {
  return (source ?? '')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^\s{0,3}#{1,6}\s*/gm, '')
    .replace(/[*_`>~]+/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

export function stateLabel(row: DataAppRow): string {
  return row.state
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
    ...(row.visible_as_admin ? ['Visible as admin'] : []),
    ...(deployed ? [<Timestamp key="deployed" value={deployed} />] : []),
    ...(opens ? [`${opens.total} ${opens.total === 1 ? 'open' : 'opens'}`] : []),
  ]
  return (
    <IndexCardLink
      href={`/apps/detail/${row.slug}`}
      onActivate={onActivate}
      media={
        <div style={{ position: 'relative', width: '100%', height: '100%' }}>
          {row.cover_url ? (
            <img
              src={row.cover_url}
              alt=""
              loading="lazy"
              style={{ width: '100%', height: '100%', objectFit: 'cover' }}
            />
          ) : (
            <AppArt name={row.name} slug={row.slug} description={row.effective_description} />
          )}
          <span style={{ position: 'absolute', left: 8, bottom: 8 }}>
            <Badge color={row.kind === 'linked' ? 'gray-inverse' : 'blue-inverse'}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                {row.kind === 'linked' ? (
                  <Link2 aria-hidden size={12} />
                ) : (
                  <Server aria-hidden size={12} />
                )}
                {row.kind === 'linked' ? 'Linked' : 'Hosted'}
              </span>
            </Badge>
          </span>
        </div>
      }
      actions={
        menu.length > 0 ? (
          <OverflowMenu label={`More actions for ${row.name}`} items={menu} />
        ) : undefined
      }
      title={row.name}
      description={plainDescription(row.effective_description) || undefined}
      detail={
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-1.5">
          {row.kind === 'hosted' && (
            <span style={STATUS_INK[STATE_TONE[row.state] ?? 'neutral']}>{stateLabel(row)}</span>
          )}
          {meta.map((part, index) => (
            <span key={index}>
              {index > 0 || row.kind === 'hosted' ? '· ' : ''}
              {part}
            </span>
          ))}
        </span>
      }
    />
  )
}
