import { AppLink, FactList, Note, type Fact } from '../../patterns'
import { decisionPath, type Decision } from './types'

const NOT_BINDING: Record<string, string> = {
  pending: 'waiting for its decider to confirm it',
  superseded: 'superseded by a later decision',
  retired: 'retired',
  rejected: 'rejected',
}

function day(value: string): string {
  return value.slice(0, 10)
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
      <p>{row.statement}</p>
      {row.rationale && <p>{row.rationale}</p>}
    </>
  )
}

function provenanceFacts(row: Decision): Fact[] {
  const facts: Fact[] = [
    { label: 'Decided by', value: `${row.decided_by_name}, ${day(row.decided_at)}` },
    { label: 'Recorded', value: day(row.recorded_at) },
  ]
  if (row.confirmed_at) facts.push({ label: 'Confirmed', value: day(row.confirmed_at) })
  if (row.supersedes_id) {
    facts.push({
      label: 'Replaces',
      value: <AppLink href={decisionPath(row.supersedes_id)}>{row.supersedes_id}</AppLink>,
    })
  }
  if (row.review_by) {
    facts.push({
      label: 'Review by',
      value: row.review_overdue ? `${row.review_by} (overdue)` : row.review_by,
      tone: row.review_overdue ? 'warn' : undefined,
    })
  }
  if (row.reaffirmed_at) facts.push({ label: 'Reaffirmed', value: day(row.reaffirmed_at) })
  if (row.retire_reason) facts.push({ label: 'Retired', value: row.retire_reason })
  if (row.reject_note) {
    facts.push({
      label: settledByRecorder(row) ? 'Withdrawn' : 'Rejected',
      value: row.reject_note,
    })
  }
  return facts
}

export function ProvenanceSection({ row }: { row: Decision }) {
  return <FactList facts={provenanceFacts(row)} />
}
