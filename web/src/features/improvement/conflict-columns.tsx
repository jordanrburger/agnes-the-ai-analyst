import { AppLink, Timestamp, type Column } from '../../patterns'
import { CheckMark } from './CheckMark'
import { label, STATUS_LABELS, WAITING_STATUSES } from './format'
import { proposalPath } from './paths'
import type { ProposalSummary } from './types'

export type ConflictView = 'open' | 'settled'

export const CONFLICT_VIEWS: readonly { id: ConflictView; label: string }[] = [
  { id: 'open', label: 'Open' },
  { id: 'settled', label: 'Settled' },
]

export function inConflictView(row: ProposalSummary, view: ConflictView): boolean {
  return WAITING_STATUSES.includes(row.status) === (view === 'open')
}

export function conflictColumns(titles: ReadonlyMap<string, string>): Column<ProposalSummary>[] {
  const named = (id: string) => titles.get(id) ?? id
  return [
    {
      id: 'subject',
      header: 'Conflict',
      cell: (row) => <AppLink href={proposalPath(row.id)}>{row.title}</AppLink>,
    },
    {
      id: 'items',
      header: 'Items involved',
      cell: (row) =>
        [row.target_id, ...row.conflict_item_ids]
          .filter(Boolean)
          .map((id) => named(id as string))
          .join(' · '),
    },
    { id: 'support', header: 'People', cell: (row) => row.support_distinct_users },
    {
      id: 'status',
      header: 'Status',
      cell: (row) => (
        <span className="tw:inline-flex tw:items-center tw:gap-2">
          {label(STATUS_LABELS, row.status)}
          <CheckMark proposal={row} />
        </span>
      ),
    },
    { id: 'created', header: 'Created', cell: (row) => <Timestamp value={row.created_at} /> },
  ]
}
