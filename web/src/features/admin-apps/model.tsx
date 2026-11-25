import { Badge } from '@keboola/design'
import { useRouter } from '@tanstack/react-router'
import type { Bootstrap } from '../../bootstrap'
import {
  StatusMark,
  TitleCell,
  Timestamp,
  type Column,
  type IndexOrdering,
  type StatusMarkProps,
} from '../../patterns'
import type { AdminAppRow } from './api'
import { identityKind, type IdentityKind } from '../data-app-detail/identityCopy'
import { pluralize } from '../../patterns/pluralize'

const IDENTITY_WORDS: Record<IdentityKind, string> = {
  owner: 'owner',
  viewer: 'viewer',
  service_account: 'service account',
}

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
  if (row.trashed_at) return 'in trash'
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

const HOSTED_MARK: Partial<Record<string, StatusMarkProps>> = {
  running: { tone: 'ready', label: 'Running', quiet: true },
  deploying: { tone: 'running', label: 'Deploying' },
  sleeping: { tone: 'paused', label: 'Sleeping' },
  stopped: { tone: 'stopped' },
  error: { tone: 'failed' },
}

function StateCell({ row }: { row: AdminAppRow }) {
  const context = useRouter().options.context as { bootstrap?: Bootstrap } | undefined
  const marks = context?.bootstrap?.switches?.admin_apps_status_marks === true
  if (row.trashed_at) return <StatusMark tone="stopped" label="In trash" />
  const mark = marks && row.kind === 'hosted' ? HOSTED_MARK[row.state] : undefined
  if (mark) return <StatusMark {...mark} />
  if (row.kind === 'hosted' && row.state === 'error') return <StatusMark tone="failed" />
  if (row.kind === 'hosted' && row.state === 'stopped') return <StatusMark tone="stopped" />
  const color =
    row.kind === 'hosted' ? BADGE_COLOR[row.state as keyof typeof BADGE_COLOR] : undefined
  return <Badge color={color ?? 'gray-inverse'}>{stateWord(row)}</Badge>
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
  {
    id: 'identity',
    header: 'Data identity',
    cell: (row) => IDENTITY_WORDS[identityKind(row.data_identity)],
  },
]
