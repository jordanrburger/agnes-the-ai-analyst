import type { ReactNode } from 'react'
import { AppLink, FactList, Note, Timestamp, formatAbsolute, type Fact } from '../../patterns'
import { decisionPath, type Decision } from './types'

const NOT_BINDING: Record<string, string> = {
  pending: 'waiting for its decider to confirm it',
  superseded: 'superseded by a later decision',
  retired: 'retired',
  rejected: 'rejected',
}

function settledByRecorder(row: Decision): boolean {
  return row.rejected_by !== null && row.rejected_by === row.recorded_by
}

export function BindingNote({ row }: { row: Decision }) {
  if (row.binding) return null
  return (
    <Note tone={row.status === 'pending' ? 'warn' : 'neutral'}>
      Not binding: this decision is {NOT_BINDING[row.status] ?? row.status}. No agent follows it.
    </Note>
  )
}

export function StatementSection({ row }: { row: Decision }) {
  return (
    <>
      <p className="tw:wrap-anywhere">{row.statement}</p>
      {row.rationale && (
        <>
          <p>
            <strong>Why</strong>
          </p>
          <p className="tw:wrap-anywhere">{row.rationale}</p>
        </>
      )}
    </>
  )
}

function settled(at: string | null, text: string | null): ReactNode {
  if (!at) return text
  return (
    <>
      <Timestamp value={at} mode="absolute" dateOnly />
      {text && ` — ${text}`}
    </>
  )
}

function provenanceFacts(row: Decision, viewerId: string | null): Fact[] {
  const facts: Fact[] = [
    {
      label: 'Decided by',
      value: (
        <>
          {viewerId !== null && row.decided_by_user_id === viewerId ? 'You' : row.decided_by_name},{' '}
          <Timestamp value={row.decided_at} mode="absolute" dateOnly />
        </>
      ),
    },
    { label: 'Recorded', value: <Timestamp value={row.recorded_at} mode="absolute" dateOnly /> },
  ]
  if (row.confirmed_at) {
    facts.push({
      label: 'Confirmed',
      value: <Timestamp value={row.confirmed_at} mode="absolute" dateOnly />,
    })
  }
  if (row.supersedes_id) {
    facts.push({
      label: 'Replaces',
      value: row.supersedes ? (
        <AppLink href={decisionPath(row.supersedes.id)}>{row.supersedes.title}</AppLink>
      ) : (
        'an earlier decision'
      ),
    })
  }
  if (row.review_by) {
    const reviewBy = formatAbsolute(row.review_by, { dateOnly: true })
    facts.push({
      label: 'Review by',
      value: row.review_overdue ? `${reviewBy} (overdue)` : reviewBy,
      tone: row.review_overdue ? 'warn' : undefined,
    })
  }
  if (row.reaffirmed_at) {
    facts.push({
      label: 'Reaffirmed',
      value: <Timestamp value={row.reaffirmed_at} mode="absolute" dateOnly />,
    })
  }
  if (row.retired_at || row.retire_reason) {
    facts.push({ label: 'Retired', value: settled(row.retired_at, row.retire_reason) })
  }
  if (row.rejected_at || row.reject_note) {
    facts.push({
      label: settledByRecorder(row) ? 'Withdrawn' : 'Rejected',
      value: settled(row.rejected_at, row.reject_note),
    })
  }
  return facts
}

export function ProvenanceSection({
  row,
  viewerId = null,
}: {
  row: Decision
  viewerId?: string | null
}) {
  return <FactList facts={provenanceFacts(row, viewerId)} layout="properties" />
}
