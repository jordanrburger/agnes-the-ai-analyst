import { ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { OverflowMenu, StateView } from '../../patterns'
import type { AgentReach, AgentsListApi } from '../agents-list/api'
import { reachGroups } from '../agents-list/AgentDetail'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import { ReachChips } from '../agent-conversation/ReachChips'
import { agentReachQuery } from '../agents-list/agentQueries'
import { CardFailed } from './CardFailed'
import { reconnectCount } from './model'
import { PanelCard } from './PanelCard'
import type { ReactNode } from 'react'

export function WorksWithCard({
  agent,
  client,
  onAdd,
  onAddData,
  onAddSkill,
  connectionMarks = false,
  extra,
}: {
  extra?: ReactNode
  agent: AgentIndexRow
  client: AgentsListApi
  onAdd?: () => void
  onAddData?: () => void
  onAddSkill?: () => void
  connectionMarks?: boolean
}) {
  const reach = useQuery<AgentReach>({
    ...agentReachQuery(agent.id, () => client.reach(agent.id)),
    retry: false,
  })
  const recipient = isRecipient(agent)
  const owner = agent.ownership.owner_name || 'its owner'
  const areas = reach.data?.areas ?? []
  const groups = reachGroups(areas, areas.length > 0 && areas.every((a) => a.open_ended))
  const missing = reach.data?.missing ?? 0
  const add =
    onAdd && onAddData ? (
      <OverflowMenu
        label="Add to this agent"
        trigger={
          <ButtonInline color="link" type="button">
            Add
          </ButtonInline>
        }
        items={[
          { label: 'Data or files…', onSelect: onAddData },
          ...(onAddSkill ? [{ label: 'Skill or plugin…', onSelect: onAddSkill }] : []),
          { label: 'Connection…', onSelect: onAdd },
        ]}
      />
    ) : onAdd ? (
      <ButtonInline color="link" onClick={onAdd}>
        Add
      </ButtonInline>
    ) : undefined
  if (reach.isError)
    return (
      <PanelCard card="works" title="Works with" actions={add}>
        <CardFailed
          message="What this agent works with could not be loaded."
          onRetry={() => void reach.refetch()}
        />
      </PanelCard>
    )
  const empty = groups.length === 0 && missing === 0
  if (empty && !extra && (!add || !reach.isSuccess)) return null
  const reconnect = reconnectCount(
    groups.flatMap((g) => g.items),
    recipient ? owner : null,
  )
  return (
    <PanelCard
      card="works"
      title="Works with"
      meta={reconnect > 0 ? `${reconnect} to reconnect` : undefined}
      actions={add}
    >
      {empty ? (
        <StateView state="empty" message="No connections yet." />
      ) : (
        <ReachChips
          groups={groups}
          missing={missing}
          recipient={recipient}
          owner={owner}
          connectionMarks={connectionMarks}
        />
      )}
      {extra}
    </PanelCard>
  )
}
