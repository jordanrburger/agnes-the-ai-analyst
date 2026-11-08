import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { PanelBody } from '../../islands/agent-panel/AgentPanelIsland'
import { useNarrow } from '../../patterns'
import { handoffsApi } from '../agent-handoffs/api'
import { agentPanelApi } from '../agent-panel/api'
import { agentSchedulesApi } from '../agent-schedules/api'
import { standingApi } from '../personal-agent/standing'

export const AgentPane = ({
  api,
  agentId,
  sheet = false,
  onClose,
}: {
  api: ApiClient
  agentId: string
  sheet?: boolean
  onClose: () => void
}) => {
  const phone = useNarrow()
  const apis = useMemo(
    () => ({
      panel: agentPanelApi(api),
      schedules: agentSchedulesApi(api),
      standing: standingApi(api),
      handoffs: handoffsApi(api),
    }),
    [api],
  )
  return (
    <PanelBody
      key={agentId}
      api={apis}
      target={{ agentId }}
      docked={!sheet && !phone}
      onClose={onClose}
    />
  )
}
