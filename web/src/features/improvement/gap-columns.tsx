import { AppLink, Timestamp, type Column } from '../../patterns'
import { GAP_KIND_LABELS, gapDestination, label, WAITING_STATUSES } from './format'
import { proposalPath } from './paths'
import type { ProposalSummary } from './types'

export function openGaps(rows: ProposalSummary[] | undefined): ProposalSummary[] | undefined {
  return rows?.filter((row) => WAITING_STATUSES.includes(row.status))
}

export const CONVERSATION_GAP_COLUMNS: Column<ProposalSummary>[] = [
  {
    id: 'title',
    header: 'Gap',
    cell: (row) => <AppLink href={proposalPath(row.id)}>{row.title}</AppLink>,
  },
  { id: 'statement', header: 'What it says', cell: (row) => row.statement || '–' },
  { id: 'kind', header: 'Kind', cell: (row) => label(GAP_KIND_LABELS, row.gap_kind) },
  { id: 'goes', header: 'Went to', cell: (row) => gapDestination(row.routed_to) },
  { id: 'support', header: 'People', cell: (row) => row.support_distinct_users },
  { id: 'created', header: 'Found', cell: (row) => <Timestamp value={row.created_at} /> },
]
