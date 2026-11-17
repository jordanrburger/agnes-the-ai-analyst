import { SquareIcon } from '@keboola/design/icons'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { AgentTrail, IconButton, ListRow, momentText } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { handoffKeys, type HandoffChain, type HandoffsApi } from '../agent-handoffs/api'
import { shownChains, switchedOff, useAgentChains } from '../agent-handoffs/useAgentChains'
import { CardFailed } from './CardFailed'
import { PanelCard } from './PanelCard'

const ACTIVE: ReadonlySet<HandoffChain['status']> = new Set([
  'queued',
  'working',
  'waiting_for_permission',
])

const STATE_WORDS: Readonly<Record<string, string>> = {
  waiting_for_permission: 'Waiting for your OK',
  queued: 'Queued',
  working: 'Working on it',
}

const names = (chain: HandoffChain) => chain.agents.map((agent) => agent.name).join(' → ')

export function InProgressCard({ api, agentId }: { api: HandoffsApi; agentId: string }) {
  const queryClient = useQueryClient()
  const [error, setError] = useState('')
  const query = useAgentChains(api, agentId)
  const stop = useMutation({
    mutationFn: (chainId: string) => api.stop(chainId),
    meta: { success: { inPlace: true } },
    onMutate: () => setError(''),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: handoffKeys.all }),
    onError: () => setError('Couldn’t stop it. Try again.'),
  })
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
    <PanelCard card="progress" title="In progress" summary={formatNumber(active.length)}>
      <div className="agent-panel-compact__handoffs">
        {active.map((chain) => {
          const asking = chain.status === 'waiting_for_permission'
          const started = chain.steps[0]?.created_at
          return (
            <ListRow
              key={chain.chain_id}
              interactive={false}
              mark={
                <AgentTrail agents={chain.agents} lastState={asking ? 'attention' : 'working'} />
              }
              title={chain.agents[chain.agents.length - 1]?.name ?? names(chain)}
              sub={chain.steps[0]?.goal}
              clamp={2}
              note={[STATE_WORDS[chain.status], started ? momentText(started) : null]
                .filter(Boolean)
                .join(' · ')}
              noteTone={asking ? 'warning' : undefined}
              actionReveal={chain.stoppable ? 'hover' : undefined}
              action={
                chain.stoppable ? (
                  <span className="agent-panel-compact__row-actions">
                    <IconButton
                      variant="invisible"
                      size="icon-xs"
                      label={`Stop ${names(chain)}`}
                      disabled={stop.isPending && stop.variables === chain.chain_id}
                      onClick={() => stop.mutate(chain.chain_id)}
                    >
                      <SquareIcon />
                    </IconButton>
                  </span>
                ) : undefined
              }
            />
          )
        })}
        {error && <span role="status">{error}</span>}
      </div>
    </PanelCard>
  )
}
