import { AppLink, dateTime, FactList, Note, Timestamp, type Fact } from '../../patterns'
import { agentSchedulesPath, type ScheduleProposal } from './api'

export const conversationPath = (sessionId: string) =>
  `/chat?session=${encodeURIComponent(sessionId)}`

export function ProposalNotes({ row }: { row: ScheduleProposal }) {
  if ((row.status === 'created' || row.status === 'declined') && row.session_id) {
    return (
      <Note tone="neutral">
        {row.status === 'created' ? 'The schedule is created.' : 'Declined. Nothing was scheduled.'}{' '}
        <AppLink href={conversationPath(row.session_id)}>Back to the conversation</AppLink>
      </Note>
    )
  }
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
  const facts: Fact[] = [{ label: 'Cadence', value: row.schedule_label ?? row.schedule }]
  if (row.next_runs.length > 0) {
    facts.push({
      label: 'Next runs (your time)',
      value: row.next_runs.map((at) => dateTime(at)).join(' · '),
    })
  }
  return <FactList facts={facts} />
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
  if (row.session_id) {
    facts.push({
      label: 'Conversation',
      value: <AppLink href={conversationPath(row.session_id)}>Back to the conversation</AppLink>,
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
