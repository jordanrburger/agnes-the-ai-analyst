import { useQuery } from '@tanstack/react-query'
import { StateView } from '../../patterns'
import { handoffKeys, type HandoffsApi } from './api'
import { HandoffChainSection } from './HandoffChainSection'

export const HandoffsTab = ({
  api,
  agentId,
  active,
}: {
  api: HandoffsApi
  agentId: string
  active: boolean
}) => {
  const query = useQuery({
    queryKey: handoffKeys.forAgent(agentId),
    queryFn: () => api.forAgent(agentId),
    enabled: active,
    retry: false,
  })
  if (query.isPending) return <StateView state="loading" message="Loading handoffs…" />
  if (query.error)
    return <StateView state="failed" message="Couldn’t load the handoffs. Try again." />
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
