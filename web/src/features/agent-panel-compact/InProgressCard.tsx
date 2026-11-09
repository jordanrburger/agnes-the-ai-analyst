import type { HandoffChain, HandoffsApi } from '../agent-handoffs/api'
import { HandoffChainSection } from '../agent-handoffs/HandoffChainSection'
import { shownChains, switchedOff, useAgentChains } from '../agent-handoffs/useAgentChains'
import { CardFailed } from './CardFailed'
import { PanelCard } from './PanelCard'

const ACTIVE: ReadonlySet<HandoffChain['status']> = new Set([
  'queued',
  'working',
  'waiting_for_permission',
])

export function InProgressCard({ api, agentId }: { api: HandoffsApi; agentId: string }) {
  const query = useAgentChains(api, agentId)
  const active = shownChains(query).filter((c) => ACTIVE.has(c.status))
  if (query.error && !query.data && !switchedOff(query.error))
    return (
      <PanelCard card="progress" title="In progress">
        <CardFailed
          message="Handed-off work could not be loaded."
          onRetry={() => void query.refetch()}
        />
      </PanelCard>
    )
  if (active.length === 0) return null
  return (
    <PanelCard card="progress" title="In progress">
      {active.map((chain) => (
        <HandoffChainSection key={chain.chain_id} chain={chain} api={api} />
      ))}
    </PanelCard>
  )
}
