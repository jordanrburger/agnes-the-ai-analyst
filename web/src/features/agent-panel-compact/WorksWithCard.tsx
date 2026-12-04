import { ButtonInline } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ConfirmAction, OverflowMenu, StateView } from '../../patterns'
import type { AgentReach, AgentsListApi } from '../agents-list/api'
import { reachesEverything, reachGroups } from '../agents-list/AgentDetail'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import { ReachChips, type RemovalTarget } from '../agent-conversation/ReachChips'
import { agentDetailKey, agentReachKey, agentReachQuery } from '../agents-list/agentQueries'
import { connectionCardsKey } from '../chat-connections/api'
import { CardFailed } from './CardFailed'
import { reconnectCount } from './model'
import { PanelCard } from './PanelCard'
import { useState, type ReactNode } from 'react'

type ReachGroups = ReturnType<typeof reachGroups>

function withoutCollectionTables(groups: ReachGroups): ReachGroups {
  const collections = groups
    .flatMap((g) => g.items)
    .filter((item) => item.type === 'collection' && item.id)
    .map((item) => `collection_${item.id}_`)
  if (!collections.length) return groups
  return groups.map((g) => ({
    ...g,
    items: g.items.filter(
      (item) =>
        item.type !== 'table' || !collections.some((prefix) => (item.id ?? '').startsWith(prefix)),
    ),
  }))
}

export function WorksWithCard({
  agent,
  client,
  onAdd,
  onAddData,
  onAddSkill,
  connectionMarks = false,
  extra,
  onConnect,
  onRemoveConnection,
}: {
  onConnect?: (sourceId: string, fixHref: string) => void
  onRemoveConnection?: (sourceId: string) => Promise<unknown>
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
  const queryClient = useQueryClient()
  const [removing, setRemoving] = useState<RemovalTarget | null>(null)
  const [confirming, setConfirming] = useState(false)
  const remove = useMutation({
    mutationFn: async (target: RemovalTarget) => {
      await onRemoveConnection?.(target.id)
      return target.deleted
        ? 'Removed the deleted connection from this agent.'
        : `${target.name} removed from this agent.`
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: agentReachKey(agent.id) })
      void queryClient.invalidateQueries({ queryKey: agentDetailKey(agent.id) })
      void queryClient.invalidateQueries({ queryKey: connectionCardsKey })
    },
    meta: {
      success: (message: unknown) =>
        typeof message === 'string' ? message : 'Connection removed from this agent.',
    },
  })
  const recipient = isRecipient(agent)
  const owner = agent.ownership.owner_name || 'its owner'
  const areas = reach.data?.areas ?? []
  const everywhere = reachesEverything(areas)
  const groups = withoutCollectionTables(reachGroups(areas, everywhere))
  const missing = reach.data?.missing ?? 0
  const allConnections =
    Boolean(onRemoveConnection) && areas.some((a) => a.area === 'connections' && a.open_ended)
  const addItems = [
    ...(onAddData ? [{ label: 'Data or files…', onSelect: onAddData }] : []),
    ...(onAddSkill ? [{ label: 'Skill or plugin…', onSelect: onAddSkill }] : []),
    ...(onAdd ? [{ label: 'Connection…', onSelect: onAdd }] : []),
  ]
  const only = addItems.length === 1 ? addItems[0] : undefined
  const add =
    addItems.length > 1 ? (
      <OverflowMenu
        label="Add to this agent"
        trigger={
          <ButtonInline color="link" type="button" className="pattern-hit">
            Add
          </ButtonInline>
        }
        items={addItems}
      />
    ) : only ? (
      <ButtonInline color="link" className="pattern-hit" onClick={only.onSelect}>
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
      {!reach.isSuccess ? null : empty ? (
        <StateView state="empty" message="No connections yet." />
      ) : (
        <ReachChips
          lead={everywhere && !recipient ? 'Everything you can reach, including:' : undefined}
          groups={groups}
          missing={missing}
          recipient={recipient}
          owner={owner}
          connectionMarks={connectionMarks}
          note={
            allConnections
              ? 'It uses every connection you can reach, so there is none to remove here.'
              : undefined
          }
          onConnect={onConnect}
          onRemove={
            onRemoveConnection
              ? (target) => {
                  setRemoving(target)
                  setConfirming(true)
                }
              : undefined
          }
        />
      )}
      {extra}
      <ConfirmAction
        open={confirming}
        title={
          removing?.deleted
            ? 'Remove the deleted connection from this agent?'
            : `Remove ${removing?.name ?? ''} from this agent?`
        }
        body={
          removing?.deleted
            ? 'An admin deleted it, so the agent already can’t use it. Removing it only takes it off this list.'
            : `The agent can no longer use the tools of ${removing?.name ?? 'this connection'}. An open conversation with the agent loses them at your next message.`
        }
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={remove.isPending}
        onCancel={() => {
          if (!remove.isPending) setConfirming(false)
        }}
        onConfirm={() => {
          if (removing) remove.mutate(removing, { onSettled: () => setConfirming(false) })
        }}
      />
    </PanelCard>
  )
}
