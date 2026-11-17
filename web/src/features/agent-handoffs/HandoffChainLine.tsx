import { Button } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { Fragment, useEffect, useState } from 'react'
import {
  AgentSteps,
  AppLink,
  AgentTrail,
  ChatCard,
  ChatCardActions,
  ChatCardHead,
  ChatCardStage,
  StatusMark,
} from '../../patterns'
import { handoffKeys, type HandoffChainLineData, type HandoffsApi } from './api'
import { agentHref, chainMark, chainSteps, SETTLED_CHAIN } from './chainStatus'

const STOP_FAILED = 'Couldn’t stop the chain. Try again.'

export const HandoffChainLine = ({
  chain,
  api,
  quiet = false,
}: {
  chain: HandoffChainLineData
  api: HandoffsApi
  quiet?: boolean
}) => {
  const queryClient = useQueryClient()
  const [current, setCurrent] = useState(chain)
  useEffect(() => setCurrent(chain), [chain])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const mark = chainMark(current.status)
  const names = current.agents.map((agent) => agent.name).join(' → ')
  const stop = () => {
    setBusy(true)
    setError('')
    api.stop(current.chain_id).then(
      (next) => {
        setBusy(false)
        setCurrent(next)
        void queryClient.invalidateQueries({ queryKey: handoffKeys.all })
      },
      () => {
        setBusy(false)
        setError(STOP_FAILED)
      },
    )
  }
  const stopButton = current.stoppable && (
    <Button size="small" variant="secondary" onClick={stop} disabled={busy}>
      Stop
    </Button>
  )
  const errorLine = error && (
    <span role="status" className="tw:text-sm">
      {error}
    </span>
  )
  if (quiet || SETTLED_CHAIN.has(current.status)) {
    return (
      <div
        className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm"
        data-handoff-chain={current.chain_id}
      >
        <AgentTrail agents={current.agents} decorative />
        <span className="tw:text-muted-foreground">
          {current.agents.map((agent, index) => (
            <Fragment key={`${agent.id}-${index}`}>
              {index > 0 && ' → '}
              {agent.openable ? (
                <AppLink href={agentHref(agent.id)}>{agent.name}</AppLink>
              ) : (
                agent.name
              )}
            </Fragment>
          ))}
        </span>
        <StatusMark tone={mark.tone} label={mark.label} quiet={quiet} />
        {stopButton}
        {errorLine}
      </div>
    )
  }
  return (
    <div data-handoff-chain={current.chain_id}>
      <ChatCard label={`Handed-off work: ${names}`}>
        <ChatCardHead
          mark={
            <AgentTrail
              agents={current.agents}
              size={20}
              lastState={current.status === 'waiting_for_permission' ? undefined : 'working'}
            />
          }
          title="Handed on"
          sub={names}
        />
        <ChatCardStage>
          <AgentSteps steps={chainSteps(current.agents, current.status)} />
        </ChatCardStage>
        {stopButton && <ChatCardActions>{stopButton}</ChatCardActions>}
        {errorLine}
      </ChatCard>
    </div>
  )
}
