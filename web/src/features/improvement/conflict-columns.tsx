import { AppLink, Timestamp, type Column } from '../../patterns'
import { CheckMark } from './CheckMark'
import { label, STATUS_LABELS, WAITING_STATUSES } from './format'
import { proposalPath } from './paths'
import type { ProposalSummary } from './types'
import { pluralize } from '../../patterns/pluralize'

export type ConflictView = 'open' | 'settled'

export const CONFLICT_VIEWS: readonly { id: ConflictView; label: string }[] = [
  { id: 'open', label: 'Open' },
  { id: 'settled', label: 'Settled' },
]

export function inConflictView(row: ProposalSummary, view: ConflictView): boolean {
  return WAITING_STATUSES.includes(row.status) === (view === 'open')
}

export function itemsInvolved(row: ProposalSummary): string {
  const items = row.conflict_items ?? []
  const named = items.flatMap((item) => (item.title ? [item.title] : []))
  const hidden = items.length - named.length
  const outside = pluralize(hidden, 'item outside your domains', 'items outside your domains')
  return [...named, ...(hidden > 0 ? [outside] : [])].join(' · ')
}

export const ITEMS_INVOLVED_COLUMN: Column<ProposalSummary> = {
  id: 'items',
  header: 'Items involved',
  cell: itemsInvolved,
}

export function withItemsInvolved(columns: Column<ProposalSummary>[]): Column<ProposalSummary>[] {
  const at = columns.findIndex((column) => column.id === 'title') + 1
  return [...columns.slice(0, at), ITEMS_INVOLVED_COLUMN, ...columns.slice(at)]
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
