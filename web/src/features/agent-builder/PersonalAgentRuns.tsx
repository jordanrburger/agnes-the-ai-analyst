import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { guardOn } from '../../bootstrap'
import { AppLink, Note } from '../../patterns'
import { agentKeys, personalAgentApi, type AgentSettings } from '../personal-agent/api'

const SETTINGS_PATH = '/me/artifact-updates'
const UNAVAILABLE = new Set([403, 404, 409, 501])

export type PersonalAgentState =
  | { kind: 'none' }
  | { kind: 'failed'; retry: () => void }
  | { kind: 'loaded'; settings: AgentSettings }

const expectedRefusal = (error: unknown): boolean =>
  error instanceof ApiError && UNAVAILABLE.has(error.status)

export function usePersonalAgentSettings(
  api: ApiClient,
  agentId: string,
  enabled: boolean,
): PersonalAgentState {
  const client = personalAgentApi(api)
  const [personalOn] = useState(() => guardOn('personal_artifact_agent'))
  const status = useQuery({
    queryKey: agentKeys.status,
    queryFn: client.status,
    enabled: enabled && personalOn,
    retry: false,
  })
  const mine = enabled && personalOn && status.data?.agent_id === agentId
  const settings = useQuery({
    queryKey: agentKeys.settings,
    queryFn: client.settings,
    enabled: mine,
    retry: false,
  })
  if (status.isError && !expectedRefusal(status.error))
    return { kind: 'failed', retry: () => void status.refetch() }
  if (!mine) return { kind: 'none' }
  if (settings.isError) return { kind: 'failed', retry: () => void settings.refetch() }
  return settings.data ? { kind: 'loaded', settings: settings.data } : { kind: 'none' }
}

const digestAt = (settings: AgentSettings): string =>
  `${settings.digest_local_time} (${settings.timezone})`

export function personalRunsSummary(state: PersonalAgentState): string | null {
  if (state.kind !== 'loaded') return null
  const { settings } = state
  if (settings.paused && settings.pause_reason !== 'budget') return 'Paused'
  return `Daily digest ${digestAt(settings)}`
}

function runsText(settings: AgentSettings): string {
  if (!settings.paused)
    return `It also runs on its own: a daily digest at ${digestAt(settings)}, and when artifacts you follow change. `
  if (settings.pause_reason === 'budget')
    return `This month's budget is used, so artifact updates wait until next month or until an administrator raises it. The daily digest still arrives at ${digestAt(settings)}. `
  return 'Its daily digest and artifact updates are paused. '
}

const linkText = (settings: AgentSettings): string =>
  settings.paused && settings.pause_reason === 'user'
    ? 'Resume in Agent settings'
    : 'Change in Agent settings'

export function PersonalAgentRuns({ state }: { state: PersonalAgentState }) {
  const [dismissed, setDismissed] = useState(false)
  if (state.kind === 'failed')
    return dismissed ? null : (
      <Note
        tone="danger"
        actions={[{ label: 'Try again', onClick: state.retry }]}
        onDismiss={() => setDismissed(true)}
      >
        Couldn't check whether this agent also runs on its own.
      </Note>
    )
  if (state.kind !== 'loaded') return null
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      {runsText(state.settings)}
      <AppLink href={SETTINGS_PATH}>{linkText(state.settings)}</AppLink>
    </p>
  )
}
