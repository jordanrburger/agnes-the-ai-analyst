import { AppLink, FactList, Note, Timestamp, type Fact } from '../../patterns'
import { decisionPath } from './types'
import { askedByText, type DecisionRequest } from './requests'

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
        confirm it.
      </Note>
    )
  }
  if (row.status === 'open' && row.unowned) {
    return (
      <Note tone="neutral">
        Nobody holds decision rights for this request’s area, so the admins decide it.
      </Note>
    )
  }
  return null
}

export function QuestionSection({ row }: { row: DecisionRequest }) {
  return (
    <>
      <p>{row.context || 'No context was given.'}</p>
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

function requestFacts(row: DecisionRequest, viewerId: string | null): Fact[] {
  const facts: Fact[] = [
    {
      label: 'Asked by',
      value: askedByText(row.requested_by_name, row.votes, viewerId === row.requested_by),
    },
    { label: 'Asked', value: <Timestamp value={row.requested_at} mode="absolute" dateOnly /> },
  ]
  if (row.decision) {
    facts.push({
      label: row.linked_by ? 'Answered by' : 'Decided',
      value: <AppLink href={decisionPath(row.decision.id)}>{row.decision.title}</AppLink>,
    })
  }
  if (row.decided_at)
    facts.push({
      label: 'Closed',
      value: <Timestamp value={row.decided_at} mode="absolute" dateOnly />,
    })
  if (row.closed_at) {
    facts.push({
      label: row.status === 'declined' ? 'Declined' : 'Withdrawn',
      value: (
        <>
          <Timestamp value={row.closed_at} mode="absolute" dateOnly />
          {row.close_note && ` — ${row.close_note}`}
        </>
      ),
    })
  }
  return facts
}

export function RequestFacts({
  row,
  viewerId = null,
}: {
  row: DecisionRequest
  viewerId?: string | null
}) {
  return <FactList facts={requestFacts(row, viewerId)} layout="properties" />
}
