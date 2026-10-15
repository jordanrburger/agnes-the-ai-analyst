import { Badge } from '@keboola/design'
import { IndexBody, Timestamp, formatTimestamp, type Column } from '../../patterns'
import { label, SIGNAL_LABELS } from './format'
import type { Evidence } from './types'

const EVIDENCE_COLUMNS: Column<Evidence>[] = [
  {
    id: 'kind',
    header: 'Signal',
    cell: (row) => label(SIGNAL_LABELS, row.signal_kind) || row.evidence_kind,
  },
  {
    id: 'quote',
    header: 'What was said',
    cell: (row) => (
      <>
        {row.evidence_quote || row.statement}{' '}
        {row.agent_name && (
          <Badge variant="pill" color="gray-inverse">
            Learned in agent {row.agent_name}
          </Badge>
        )}
        {row.confirmed_by_user === false && (
          <Badge variant="pill" color="gray-inverse">
            Not confirmed
          </Badge>
        )}
        {row.withdrawn_at && (
          <Badge
            variant="pill"
            color="gray-inverse"
            title={`Withdrawn ${formatTimestamp(row.withdrawn_at)}`}
          >
            Withdrawn
          </Badge>
        )}
      </>
    ),
  },
  {
    id: 'conversation',
    header: 'Conversation',
    cell: (row) => [row.source, row.thread_id].filter(Boolean).join(' · '),
  },
  { id: 'user', header: 'Person', cell: (row) => row.user_id ?? '' },
  { id: 'when', header: 'When', cell: (row) => <Timestamp value={row.conversation_end} /> },
]

export function EvidenceTable({ rows, empty }: { rows: Evidence[]; empty: string }) {
  return (
    <IndexBody
      columns={EVIDENCE_COLUMNS}
      rows={rows}
      rowKey={(row) => row.id}
      state={rows.length ? 'ready' : 'empty'}
      messages={{ loading: null, empty }}
    />
  )
}
