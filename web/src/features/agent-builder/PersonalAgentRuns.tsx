import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { AppLink } from '../../patterns'
import { agentKeys, personalAgentApi, type AgentSettings } from '../personal-agent/api'

const SETTINGS_PATH = '/me/personal-agent'

export function usePersonalAgentSettings(api: ApiClient, agentId: string, enabled: boolean) {
  const client = personalAgentApi(api)
  const status = useQuery({
    queryKey: agentKeys.status,
    queryFn: client.status,
    enabled,
    retry: false,
  })
  const mine = enabled && status.data?.agent_id === agentId
  const settings = useQuery({
    queryKey: agentKeys.settings,
    queryFn: client.settings,
    enabled: mine,
    retry: false,
  })
  return mine ? settings.data : undefined
}

export const digestAt = (settings: AgentSettings): string =>
  `${settings.digest_local_time} (${settings.timezone})`

export const personalRunsSummary = (settings: AgentSettings): string =>
  settings.paused ? 'Digest paused' : `Daily digest ${digestAt(settings)}`

export function PersonalAgentRuns({ settings }: { settings: AgentSettings }) {
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      {settings.paused
        ? 'Its daily digest and artifact updates are paused. '
        : `It also runs on its own: a daily digest at ${digestAt(settings)}, and when artifacts you follow change. `}
      <AppLink href={SETTINGS_PATH}>
        {settings.paused ? 'Resume in Agent settings' : 'Change in Agent settings'}
      </AppLink>
    </p>
  )
}
