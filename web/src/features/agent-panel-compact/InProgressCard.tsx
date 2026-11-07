import type { HandoffChain, HandoffsApi } from '../agent-handoffs/api'
import { HandoffChainSection } from '../agent-handoffs/HandoffChainSection'
import { shownChains, useAgentChains } from '../agent-handoffs/useAgentChains'
import { PanelCard } from './PanelCard'

const ACTIVE: ReadonlySet<HandoffChain['status']> = new Set([
  'queued',
  'working',
  'waiting_for_permission',
])

export function InProgressCard({ api, agentId }: { api: HandoffsApi; agentId: string }) {
  const active = shownChains(useAgentChains(api, agentId)).filter((c) => ACTIVE.has(c.status))
  if (active.length === 0) return null
  return (
    <PanelCard card="progress" title="In progress">
      {active.map((chain) => (
        <HandoffChainSection key={chain.chain_id} chain={chain} api={api} />
      ))}
    </PanelCard>
  )
}
