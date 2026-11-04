import { Badge } from '@keboola/design'
import {
  StatusMark,
  TitleCell,
  Timestamp,
  type Column,
  type IndexOrdering,
  type StatusMarkProps,
} from '../../patterns'
import type { AdminAppRow } from './api'
import { pluralize } from '../../patterns/pluralize'

export const ORDERINGS: IndexOrdering<AdminAppRow>[] = [
  {
    id: 'idle',
    label: 'Days unused',
    compare: (a, b) => (b.idle_days ?? -1) - (a.idle_days ?? -1),
  },
  {
    id: 'name',
    label: 'Name',
    compare: (a, b) => a.name.localeCompare(b.name),
  },
  {
    id: 'owner',
    label: 'Owner',
    compare: (a, b) => a.owner_email.localeCompare(b.owner_email),
  },
]

export function stateWord(row: AdminAppRow): string {
  return row.kind === 'linked' ? 'linked' : row.state
}

export function searchText(row: AdminAppRow): string[] {
  return [row.name, row.slug, row.owner_email]
}

const HOSTED_MARK: Partial<Record<string, StatusMarkProps>> = {
  running: { tone: 'ready', label: 'Running', quiet: true },
  deploying: { tone: 'running', label: 'Deploying' },
  sleeping: { tone: 'paused', label: 'Sleeping' },
  stopped: { tone: 'stopped' },
  error: { tone: 'failed' },
}

function StateCell({ row }: { row: AdminAppRow }) {
  const mark = row.kind === 'hosted' ? HOSTED_MARK[row.state] : undefined
  if (mark) return <StatusMark {...mark} />
  return <Badge color="gray-inverse">{stateWord(row)}</Badge>
}

function idleText(days: number | null | undefined): string | null {
  if (days === null || days === undefined) return null
  return `unused for ${pluralize(days, 'day')}`
}

function LastUsedCell({ row }: { row: AdminAppRow }) {
  if (row.kind === 'linked') return <span className="tw:text-muted-foreground">—</span>
  const idle = idleText(row.idle_days)
  return (
    <span className="tw:flex tw:flex-col">
      {row.last_request_at ? (
        <Timestamp value={row.last_request_at} />
      ) : (
        <span className="tw:text-muted-foreground">Never</span>
      )}
      {idle && <small className="tw:text-muted-foreground">{idle}</small>}
    </span>
  )
}

function OpensCell({ row }: { row: AdminAppRow }) {
  if (row.opens_total === null || row.opens_total === undefined)
    return <span className="tw:text-muted-foreground">—</span>
  return (
    <span>
      {row.opens_total} / {row.opens_unique ?? 0}
    </span>
  )
}

export const COLUMNS: Column<AdminAppRow>[] = [
  {
    id: 'app',
    header: 'App',
    cell: (row) => (
      <TitleCell href={`/apps/detail/${row.slug}`} title={row.name} description={row.slug} />
    ),
  },
  { id: 'owner', header: 'Owner', cell: (row) => row.owner_email },
  { id: 'state', header: 'State', cell: (row) => <StateCell row={row} /> },
  {
    id: 'last_used',
    header: 'Last used',
    cell: (row) => <LastUsedCell row={row} />,
  },
  {
    id: 'opens',
    header: 'Opens',
    headTitle: 'Total opens / people who opened it',
    cell: (row) => <OpensCell row={row} />,
  },
  { id: 'identity', header: 'Data identity', cell: (row) => row.data_identity },
]
