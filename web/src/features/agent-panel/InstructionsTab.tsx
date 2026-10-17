import { StandingInstructions } from '../personal-agent/StandingInstructions'
import type { StandingApi } from '../personal-agent/standing'
import type { AgentPanel } from './api'

export function InstructionsTab({
  api,
  panel,
  onEditing,
}: {
  api: StandingApi
  panel: AgentPanel
  onEditing: (editing: boolean) => void
}) {
  return (
    <StandingInstructions
      api={api}
      agentId={panel.agent_id}
      inPanel
      onEditing={onEditing}
      canShare={panel.relation === 'owner' && panel.kind !== 'personal'}
    />
  )
}
