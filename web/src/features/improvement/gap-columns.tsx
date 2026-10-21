import { AppLink, Timestamp, type Column } from '../../patterns'
import { GAP_KIND_LABELS, gapDestination, label, WAITING_STATUSES } from './format'
import { proposalPath } from './paths'
import type { Annotation, ProposalSummary } from './types'

export function openGaps(rows: ProposalSummary[] | undefined): ProposalSummary[] | undefined {
  return rows?.filter((row) => WAITING_STATUSES.includes(row.status))
}

export const GAP_COLUMNS: Column<ProposalSummary>[] = [
  {
    id: 'address',
    header: 'Address',
    cell: (row) => (
      <AppLink href={proposalPath(row.id)}>{row.semantic?.address || row.title}</AppLink>
    ),
  },
  { id: 'model', header: 'Model', cell: (row) => row.semantic?.model_id ?? '' },
  { id: 'op', header: 'Change', cell: (row) => row.semantic?.op ?? '' },
  { id: 'probe', header: 'Data probe', cell: (row) => row.semantic?.probe_verdict ?? '' },
  { id: 'support', header: 'People', cell: (row) => row.support_distinct_users },
  { id: 'created', header: 'Created', cell: (row) => <Timestamp value={row.created_at} /> },
]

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

export const ANNOTATION_COLUMNS: Column<Annotation>[] = [
  { id: 'address', header: 'Address', cell: (row) => row.address },
  { id: 'model', header: 'Model', cell: (row) => row.model_id },
  { id: 'status', header: 'Status', cell: (row) => row.status },
  { id: 'reason', header: 'Why', cell: (row) => row.status_reason ?? '' },
  { id: 'created', header: 'Created', cell: (row) => <Timestamp value={row.created_at} /> },
]
