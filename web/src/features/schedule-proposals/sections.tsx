import { AppLink, FactList, Note, Timestamp, type Fact } from '../../patterns'
import { agentSchedulesPath, type ScheduleProposal } from './api'

export function ProposalNotes({ row }: { row: ScheduleProposal }) {
  if (row.status === 'pending') {
    return (
      <Note tone="warn">
        Your agent proposed this schedule. Nothing runs until you press Create schedule. Once
        created, it runs on its own as you, with your access, whenever it is due.
      </Note>
    )
  }
  if (row.status === 'expired') {
    return (
      <Note tone="neutral">
        This proposal expired before anyone created it. Ask your agent to propose it again.
      </Note>
    )
  }
  return null
}

export function TermsSection({ row }: { row: ScheduleProposal }) {
  return (
    <>
      <p>{row.schedule_label ?? row.schedule}</p>
      {row.next_runs_local.length > 0 && (
        <>
          <p>Next runs</p>
          <ul>
            {row.next_runs_local.map((moment) => (
              <li key={moment}>{moment}</li>
            ))}
          </ul>
        </>
      )}
    </>
  )
}

export function PromptSection({ row }: { row: ScheduleProposal }) {
  return <p className="tw:whitespace-pre-wrap">{row.prompt}</p>
}

export function ProposalFacts({ row }: { row: ScheduleProposal }) {
  const facts: Fact[] = [
    { label: 'Agent', value: row.agent_name ?? 'Unknown agent' },
    { label: 'Name', value: row.name },
    { label: 'Time zone', value: row.timezone },
    { label: 'Runs as', value: 'You, unattended' },
    { label: 'Proposed', value: <Timestamp value={row.created_at} /> },
  ]
  if (row.status === 'pending') {
    facts.push({ label: 'Expires', value: <Timestamp value={row.expires_at} /> })
  }
  if (row.decided_at) {
    facts.push({
      label: row.status === 'declined' ? 'Declined' : 'Decided',
      value: <Timestamp value={row.decided_at} />,
    })
  }
  if (row.status === 'created') {
    facts.push({
      label: 'Schedule',
      value: <AppLink href={agentSchedulesPath(row)}>Open the agent’s schedules</AppLink>,
    })
  }
  return <FactList facts={facts} />
}
