import { StandingInstructions } from '../personal-agent/StandingInstructions'
import type { StandingApi } from '../personal-agent/standing'
import type { AgentPanel } from './api'

export function InstructionsTab({
  api,
  panel,
  active,
  onEditing,
}: {
  api: StandingApi
  panel: AgentPanel
  active: boolean
  onEditing: (editing: boolean) => void
}) {
  return (
    <StandingInstructions
      api={api}
      agentId={panel.agent_id}
      inPanel
      active={active}
      onEditing={onEditing}
      canShare={panel.relation === 'owner' && panel.kind !== 'personal'}
    />
  )
}
