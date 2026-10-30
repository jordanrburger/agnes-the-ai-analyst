import { AppLink, FactList, Note, Timestamp, type Fact } from '../../patterns'
import {
  ACTIONS,
  actionOf,
  agentPath,
  agentSchedulesPath,
  isActionable,
  type ScheduleProposal,
} from './api'
import { ProposalChanges, ProposalStateNote } from './changes'

export const conversationPath = (sessionId: string) =>
  `/chat?session=${encodeURIComponent(sessionId)}`

export function ProposalNotes({ row }: { row: ScheduleProposal }) {
  if (isActionable(row)) {
    return (
      <Note tone="warn">
        Your agent proposed this. Nothing changes until you press {ACTIONS[actionOf(row)].button}.
        {row.action === 'pause' || row.action === 'delete'
          ? ''
          : ' Once applied, the schedule runs on its own as you, with your access, whenever it is due.'}
      </Note>
    )
  }
  return <ProposalStateNote row={row} />
}

export function TermsSection({ row }: { row: ScheduleProposal }) {
  return <ProposalChanges row={row} />
}

export function ProposalFacts({ row }: { row: ScheduleProposal }) {
  const facts: Fact[] = [
    { label: 'Agent', value: row.agent_name ?? 'Unknown agent' },
    { label: 'Name', value: row.name },
    { label: 'Time zone', value: row.timezone },
    { label: 'Action', value: ACTIONS[actionOf(row)].noun },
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
  if (row.status === 'applied') {
    facts.push({
      label: row.action === 'delete' ? 'Runs' : 'Schedule',
      value:
        row.action === 'delete' ? (
          <AppLink href={agentPath(row)}>Open the agent’s runs</AppLink>
        ) : (
          <AppLink href={agentSchedulesPath(row)}>Open the agent’s schedules</AppLink>
        ),
    })
  }
  return <FactList facts={facts} />
}
