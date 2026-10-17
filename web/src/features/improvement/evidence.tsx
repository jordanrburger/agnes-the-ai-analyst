import { Badge } from '@keboola/design'
import { IndexBody, Timestamp, formatTimestamp, type Column } from '../../patterns'
import { label, SIGNAL_LABELS } from './format'
import type { Evidence } from './types'

const SOURCE_LABELS: Record<string, string> = {
  chat: 'Chat',
  analyst: 'Analyst session',
  memory_check: 'Memory check',
  memory_item: 'Item report',
  keboola_kai_memory: 'Kai note',
}

function humanizeSource(source: string): string {
  const words = source.replace(/_/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

function conversationLabel(row: Evidence): string {
  if (!row.source) return row.thread_id ? 'Conversation' : ''
  return SOURCE_LABELS[row.source] ?? humanizeSource(row.source)
}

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
    cell: (row) => <span title={row.thread_id ?? undefined}>{conversationLabel(row)}</span>,
  },
  {
    id: 'user',
    header: 'Person',
    cell: (row) =>
      row.user_id ? <span title={row.user_id}>{row.user_name ?? 'Unknown person'}</span> : null,
  },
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
