import { AppLink, FactList, Note, Timestamp, type Fact } from '../../patterns'
import { decisionPath } from './types'
import type { DecisionRequest } from './requests'

const ORIGIN: Record<string, string> = {
  open_question: 'An open knowledge question',
  decision_review: 'A review of an existing decision',
  memory_conflict: 'A conflict in corporate memory',
  person: 'Asked by a person',
  agent: 'Drafted by an agent',
}

const VIA: Record<string, string> = {
  web: 'web',
  cli: 'command line',
  mcp: 'AI connector',
  chat: 'web chat',
}

export function RequestNotes({ row }: { row: DecisionRequest }) {
  if (row.status === 'draft') {
    return (
      <Note tone="warn">
        Only you can see this draft. Your agent filed it for you; confirm it to send it to the
        people who decide.
      </Note>
    )
  }
  if (row.status === 'open' && row.pending_decision_id) {
    return (
      <Note tone="warn">
        A decision for this request was recorded for someone else. It closes the request once they
        confirm it. <AppLink href={decisionPath(row.pending_decision_id)}>See the decision</AppLink>
      </Note>
    )
  }
  if (row.status === 'open' && row.unowned) {
    return (
      <Note tone="neutral">
        Nobody holds decision rights for this request’s domain, so the admins decide it.
      </Note>
    )
  }
  return null
}

export function QuestionSection({ row }: { row: DecisionRequest }) {
  return (
    <>
      <p>{row.question}</p>
      {row.context && <p>{row.context}</p>}
      {row.readings.length > 0 && (
        <ul>
          {row.readings.map((reading, index) => (
            <li key={index}>
              <strong>{String(reading.label ?? '')}</strong>: {String(reading.statement ?? '')}
              {reading.implies ? ` (${String(reading.implies)})` : ''}
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

function requestFacts(row: DecisionRequest, domainName: string | null): Fact[] {
  const facts: Fact[] = [
    { label: 'Asked', value: <Timestamp value={row.requested_at} /> },
    {
      label: 'From',
      value: `${ORIGIN[row.origin] ?? row.origin}, through ${VIA[row.requested_via] ?? row.requested_via}`,
    },
    { label: 'Asking', value: String(row.votes) },
    {
      label: 'Domain',
      value: domainName ?? (row.domain_id ? 'A domain you cannot see' : 'None (admins decide)'),
    },
  ]
  if (row.decision) {
    facts.push({
      label: row.linked_by ? 'Answered by' : 'Decided',
      value: <AppLink href={decisionPath(row.decision.id)}>{row.decision.title}</AppLink>,
    })
  }
  if (row.decided_at) facts.push({ label: 'Closed', value: <Timestamp value={row.decided_at} /> })
  if (row.closed_at) {
    facts.push({
      label: row.status === 'declined' ? 'Declined' : 'Withdrawn',
      value: (
        <>
          <Timestamp value={row.closed_at} />
          {row.close_note && ` — ${row.close_note}`}
        </>
      ),
    })
  }
  return facts
}

export function RequestFacts({
  row,
  domainName,
}: {
  row: DecisionRequest
  domainName: string | null
}) {
  return <FactList facts={requestFacts(row, domainName)} />
}
