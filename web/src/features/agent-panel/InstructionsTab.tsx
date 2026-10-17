import { StandingInstructions } from '../personal-agent/StandingInstructions'
import type { StandingApi } from '../personal-agent/standing'
import type { AgentPanel } from './api'

export function InstructionsTab({ api, panel }: { api: StandingApi; panel: AgentPanel }) {
  return (
    <StandingInstructions
      api={api}
      agentId={panel.agent_id}
      inPanel
      canShare={panel.relation === 'owner' && panel.kind !== 'personal'}
    />
  )
}
