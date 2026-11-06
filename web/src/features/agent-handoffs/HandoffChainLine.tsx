import { ButtonInline } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { Fragment, useState } from 'react'
import { StatusMark } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { handoffKeys, type HandoffChainLineData, type HandoffsApi } from './api'
import { agentHref, chainMark } from './chainStatus'

const STOP_FAILED = "Couldn't stop the chain. Try again."

export const HandoffChainLine = ({
  chain,
  api,
}: {
  chain: HandoffChainLineData
  api: HandoffsApi
}) => {
  const queryClient = useQueryClient()
  const [current, setCurrent] = useState(chain)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const mark = chainMark(current.status)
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
  return (
    <div
      className="tw:flex tw:flex-wrap tw:items-center tw:gap-2"
      data-handoff-chain={current.chain_id}
    >
      <span aria-label="Agents in this chain">
        {current.agents.map((agent, index) => (
          <Fragment key={agent.id}>
            {index > 0 && ' → '}
            {agent.openable ? (
              <AppLink href={agentHref(agent.id)}>{agent.name}</AppLink>
            ) : (
              agent.name
            )}
          </Fragment>
        ))}
      </span>
      <StatusMark tone={mark.tone} label={mark.label} />
      {current.stoppable && (
        <ButtonInline color="link" onClick={stop} disabled={busy}>
          Stop
        </ButtonInline>
      )}
      {error && <span role="status">{error}</span>}
    </div>
  )
}
