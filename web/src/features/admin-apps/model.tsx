import { Badge } from '@keboola/design'
import { StatusMark, TitleCell, Timestamp, type Column, type IndexOrdering } from '../../patterns'
import type { AdminAppRow } from './api'

export const ORDERINGS: IndexOrdering<AdminAppRow>[] = [
  {
    id: 'idle',
    label: 'Days unused',
    compare: (a, b) => (b.idle_days ?? -1) - (a.idle_days ?? -1),
  },
  {
    id: 'opens',
    label: 'Most opens',
    compare: (a, b) => (b.opens_total ?? -1) - (a.opens_total ?? -1),
  },
  {
    id: 'people',
    label: 'Most people',
    compare: (a, b) => (b.opens_unique ?? -1) - (a.opens_unique ?? -1),
  },
  {
    id: 'opened',
    label: 'Recently opened',
    compare: (a, b) =>
      (b.last_opened_at ? Date.parse(b.last_opened_at) : -1) -
      (a.last_opened_at ? Date.parse(a.last_opened_at) : -1),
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

const BADGE_COLOR = {
  running: 'green-inverse',
  deploying: 'blue-inverse',
  sleeping: 'amber-inverse',
} as const

function StateCell({ row }: { row: AdminAppRow }) {
  if (row.kind === 'hosted' && row.state === 'error') return <StatusMark tone="failed" />
  if (row.kind === 'hosted' && row.state === 'stopped') return <StatusMark tone="stopped" />
  const color =
    row.kind === 'hosted' ? BADGE_COLOR[row.state as keyof typeof BADGE_COLOR] : undefined
  return <Badge color={color ?? 'gray-inverse'}>{stateWord(row)}</Badge>
}

function idleText(days: number | null | undefined): string | null {
  if (days === null || days === undefined) return null
  return days === 1 ? 'unused for 1 day' : `unused for ${days} days`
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

function CountCell({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined)
    return <span className="tw:text-muted-foreground">—</span>
  return <span>{value}</span>
}

function LastOpenedCell({ row }: { row: AdminAppRow }) {
  if (row.opens_total === null || row.opens_total === undefined)
    return <span className="tw:text-muted-foreground">—</span>
  return row.last_opened_at ? (
    <Timestamp value={row.last_opened_at} />
  ) : (
    <span className="tw:text-muted-foreground">Not in this period</span>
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
    headTitle: 'Opens in the chosen period',
    cell: (row) => <CountCell value={row.opens_total} />,
  },
  {
    id: 'people',
    header: 'People',
    headTitle: 'Different people who opened it in the chosen period',
    cell: (row) => <CountCell value={row.opens_unique} />,
  },
  {
    id: 'last_opened',
    header: 'Last opened',
    cell: (row) => <LastOpenedCell row={row} />,
  },
  { id: 'identity', header: 'Data identity', cell: (row) => row.data_identity },
]
