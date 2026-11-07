import { useQuery } from '@tanstack/react-query'
import type { AgentReach, AgentsListApi } from '../agents-list/api'
import { reachGroups } from '../agents-list/AgentDetail'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import { ReachChips } from '../agent-conversation/ReachChips'
import { CardFailed } from './CardFailed'
import { reconnectCount } from './model'
import { PanelCard } from './PanelCard'

export function WorksWithCard({ agent, client }: { agent: AgentIndexRow; client: AgentsListApi }) {
  const reach = useQuery<AgentReach>({
    queryKey: ['agent-reach', agent.id],
    queryFn: () => client.reach(agent.id),
    retry: false,
  })
  const recipient = isRecipient(agent)
  const owner = agent.ownership.owner_name || 'its owner'
  const areas = reach.data?.areas ?? []
  const groups = reachGroups(areas, areas.length > 0 && areas.every((a) => a.open_ended))
  const missing = reach.data?.missing ?? 0
  if (reach.isError)
    return (
      <PanelCard card="works" title="Works with">
        <CardFailed
          message="What this agent works with could not be loaded."
          onRetry={() => void reach.refetch()}
        />
      </PanelCard>
    )
  if (groups.length === 0 && missing === 0) return null
  const reconnect = reconnectCount(
    groups.flatMap((g) => g.items),
    recipient ? owner : null,
  )
  return (
    <PanelCard
      card="works"
      title="Works with"
      meta={reconnect > 0 ? `${reconnect} to reconnect` : undefined}
    >
      <ReachChips groups={groups} missing={missing} recipient={recipient} owner={owner} />
    </PanelCard>
  )
}
