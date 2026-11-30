import { Badge } from '@keboola/design'
import { useMemo } from 'react'
import { IndexBody, ReadMore, Timestamp, type Column } from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import { StatusMark } from '../../patterns/StatusMark'
import { ConversationLink } from './ConversationLink'
import { label, SIGNAL_LABELS } from './format'
import { PersonName } from './PersonName'
import type { Evidence } from './types'

function evidenceColumns(isAdmin: boolean): Column<Evidence>[] {
  return [
    {
      id: 'kind',
      header: 'Signal',
      cell: (row) => label(SIGNAL_LABELS, row.signal_kind || row.evidence_kind),
    },
    {
      id: 'quote',
      header: 'What was said',
      className: 'tw:w-full',
      cell: (row) => (
        <>
          <ReadMore lines={6}>
            <ProseInline source={row.evidence_quote || row.statement} />
          </ReadMore>
          {row.agent_name && (
            <Badge variant="pill" color="gray-inverse">
              Learned in agent {row.agent_name}
            </Badge>
          )}
          {row.confirmed_by_user === false && (
            <StatusMark tone="draft" label="Not confirmed" quiet />
          )}
          {row.withdrawn_at && (
            <span>
              <StatusMark tone="unavailable" label="Withdrawn" quiet />{' '}
              <Timestamp value={row.withdrawn_at} />
            </span>
          )}
        </>
      ),
    },
    {
      id: 'conversation',
      header: 'Conversation',
      cell: (row) => (
        <ConversationLink source={row.source} threadId={row.thread_id} url={row.conversation_url} />
      ),
    },
    {
      id: 'user',
      header: 'Person',
      cell: (row) =>
        row.user_id ? (
          <PersonName userId={row.user_id} name={row.user_name} isAdmin={isAdmin} />
        ) : null,
    },
    { id: 'when', header: 'When', cell: (row) => <Timestamp value={row.conversation_end} /> },
  ]
}

interface EvidenceTableProps {
  rows: Evidence[]
  empty: string
  isAdmin: boolean
}

export function EvidenceTable({ rows, empty, isAdmin }: EvidenceTableProps) {
  const columns = useMemo(() => evidenceColumns(isAdmin), [isAdmin])
  return (
    <IndexBody
      columns={columns}
      rows={rows}
      rowKey={(row) => row.id}
      state={rows.length ? 'ready' : 'empty'}
      messages={{ loading: null, empty }}
    />
  )
}
