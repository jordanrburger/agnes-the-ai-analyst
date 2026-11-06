import { Button } from '@keboola/design'
import { StateView } from '../../patterns'
import type { HandoffsApi } from './api'
import { HandoffChainSection } from './HandoffChainSection'
import { useAgentChains } from './useAgentChains'

export const HandoffsTab = ({
  api,
  agentId,
  active,
}: {
  api: HandoffsApi
  agentId: string
  active: boolean
}) => {
  const query = useAgentChains(api, agentId, active)
  if (query.isPending) return <StateView state="loading" message="Loading handoffs…" />
  if (query.error && !query.data)
    return (
      <StateView
        state="failed"
        message="Couldn’t load the handoffs."
        action={
          <Button variant="secondary" size="small" onClick={() => void query.refetch()}>
            Try again
          </Button>
        }
      />
    )
  if (query.data.length === 0)
    return (
      <StateView
        state="empty"
        message="No work handed between this agent and your other agents yet. When it hands work on, or gets some, the chain shows here."
      />
    )
  return (
    <>
      {query.data.map((chain) => (
        <HandoffChainSection key={chain.chain_id} chain={chain} api={api} />
      ))}
    </>
  )
}
