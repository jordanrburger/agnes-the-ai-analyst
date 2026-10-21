import { Badge } from '@keboola/design'
import { useMemo } from 'react'
import { AppLink, IndexBody, ReadMore, Timestamp, type Column } from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import { label, SIGNAL_LABELS } from './format'
import { PersonName } from './PersonName'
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

function ConversationCell({ row }: { row: Evidence }) {
  const text = conversationLabel(row)
  return row.conversation_url ? (
    <AppLink href={row.conversation_url}>{`Open ${text.toLowerCase()}`}</AppLink>
  ) : (
    text
  )
}

function evidenceColumns(isAdmin: boolean): Column<Evidence>[] {
  return [
    {
      id: 'kind',
      header: 'Signal',
      cell: (row) => label(SIGNAL_LABELS, row.signal_kind) || row.evidence_kind,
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
            <Badge variant="pill" color="gray-inverse">
              Not confirmed
            </Badge>
          )}
          {row.withdrawn_at && (
            <Badge variant="pill" color="gray-inverse">
              Withdrawn <Timestamp value={row.withdrawn_at} />
            </Badge>
          )}
        </>
      ),
    },
    { id: 'conversation', header: 'Conversation', cell: (row) => <ConversationCell row={row} /> },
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
