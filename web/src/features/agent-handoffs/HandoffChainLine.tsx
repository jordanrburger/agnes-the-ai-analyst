import { ButtonInline } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { Fragment, useEffect, useState } from 'react'
import { ResourceChip, StatusMark } from '../../patterns'
import { handoffKeys, type HandoffChainLineData, type HandoffsApi } from './api'
import { agentHref, chainMark } from './chainStatus'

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
            <ResourceChip
              kind="agent"
              name={agent.name}
              href={agent.openable ? agentHref(agent.id) : undefined}
            />
          </Fragment>
        ))}
      </span>
      <StatusMark tone={mark.tone} label={mark.label} quiet={quiet} />
      {current.stoppable && (
        <ButtonInline color="link" onClick={stop} disabled={busy}>
          Stop
        </ButtonInline>
      )}
      {error && <span role="status">{error}</span>}
    </div>
  )
}
