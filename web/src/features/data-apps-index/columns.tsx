import type { ReactNode } from 'react'
import {
  IndexCardLink,
  OverflowMenu,
  Timestamp,
  type Column,
  type OverflowMenuItem,
} from '../../patterns'
import { linkedBadge, appState } from '../data-app-detail/present'
import { AppArt } from './appArt'
import { opensOf, type DataAppRow } from './types'
import { StatusMark } from '../../patterns/StatusMark'

export function stateBadge(row: DataAppRow) {
  return linkedBadge(row) ?? <StatusMark {...appState(row)} />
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
  return row.kind === 'linked' ? 'Linked' : appState(row).label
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
      description={plainDescription(row.effective_description) || undefined}
      detail={
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-1.5">
          {stateBadge(row)}
          {meta.map((part, index) => (
            <span key={index}>· {part}</span>
          ))}
        </span>
      }
    />
  )
}
