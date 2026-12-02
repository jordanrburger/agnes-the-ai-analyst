import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { ApiError } from '../../api/errors'
import { DetailPage, StateView, useLookNext } from '../../patterns'
import {
  AGENT_NAMES_KEY,
  artifactWatchesApi,
  MY_WATCHES_KEY,
} from '../../features/artifact-watches/api'
import { ChannelList } from '../../features/artifact-watches/ChannelList'
import { NewChannelForm } from '../../features/artifact-watches/NewChannelForm'
import { WatchList } from '../../features/artifact-watches/WatchList'
import { artifactStatusOn } from '../../features/artifact-detail/settings'
import {
  WATCH_CHANNEL_KEYS,
  watchChannelApi,
  watchErrorText,
} from '../../features/artifacts-filters/watchChannelApi'
import { useValidatedSearch } from '../../useValidatedSearch'

type WatchesSearch = { from?: string }

const validateSearch = (raw: Record<string, unknown>): WatchesSearch =>
  typeof raw.from === 'string' && raw.from ? { from: raw.from } : {}

export const Route = createFileRoute('/me/artifact-watches')({
  validateSearch,
  component: ArtifactWatchesRoute,
})

function backLink(lookNext: boolean, from: string | undefined) {
  if (!lookNext) return { href: '/settings/notifications', label: 'Back to Settings' }
  if (from === 'artifacts') return { href: '/artifacts', label: 'Artifacts' }
  return { href: '/settings/notifications', label: 'Notifications' }
}

function ArtifactWatchesRoute() {
  const lookNext = useLookNext()
  const { api: client, bootstrap } = Route.useRouteContext()
  const { from } = useValidatedSearch(Route)
  const queryClient = useQueryClient()
  const channelApi = useMemo(() => watchChannelApi(client), [client])
  const api = useMemo(() => artifactWatchesApi(client), [client])

  const channels = useQuery({ queryKey: WATCH_CHANNEL_KEYS.channels, queryFn: channelApi.channels })
  const watches = useQuery({ queryKey: MY_WATCHES_KEY, queryFn: api.myWatches })
  const agentProfiles = bootstrap.flags?.guards.agent_profiles !== false
  const agents = useQuery({
    queryKey: WATCH_CHANNEL_KEYS.agents,
    queryFn: channelApi.agents,
    enabled: agentProfiles,
    retry: false,
  })
  const agentNames = useQuery({
    queryKey: AGENT_NAMES_KEY,
    queryFn: api.agentNames,
    enabled: agentProfiles,
    retry: false,
  })
  const agentsFailed = !agentProfiles || agents.isError
  const canEdit = bootstrap.switches?.watch_channel_edit === true
  const refreshAgents = async () => (agentProfiles ? ((await agents.refetch()).data ?? []) : [])

  useEffect(() => {
    document.title = `My watches — ${bootstrap.instance.brand || bootstrap.instance.name}`
  }, [bootstrap.instance.brand, bootstrap.instance.name])

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: WATCH_CHANNEL_KEYS.channels })
    void queryClient.invalidateQueries({ queryKey: MY_WATCHES_KEY })
  }

  return (
    <DetailPage
      wide
      query={channels}
      loading="Loading your watches…"
      failed={watchErrorText(channels.error, 'Could not load your channels')}
      notFound={channels.error instanceof ApiError && channels.error.status === 404}
      header={() => ({
        eyebrow: lookNext ? undefined : 'Settings',
        title: 'My watches',
        subtitle:
          'Artifacts you watch, and where their changes reach you. One channel can carry many artifacts — changes arrive bundled.',
        back: backLink(lookNext, from),
      })}
      sections={(data) => [
        {
          id: 'channels',
          title: 'Channels',
          description: (
            <>
              Your <strong>default</strong> channel is the one <strong>Watch</strong> on the
              artifacts list uses.
            </>
          ),
          body: (
            <ChannelList
              api={api}
              channels={data.data}
              agentNames={agentNames.data ?? {}}
              agentsAvailable={data.agent_runs_available !== false}
              onChanged={refresh}
              edit={
                canEdit
                  ? {
                      api: channelApi,
                      channels: data.data,
                      surfaces: data.surface_status,
                      agents: agents.data,
                      agentsFailed,
                      refreshAgents,
                    }
                  : undefined
              }
            />
          ),
        },
        {
          id: 'watches',
          title: 'Watched artifacts',
          body: watches.data ? (
            <WatchList
              api={api}
              watches={watches.data}
              onChanged={refresh}
              statusOn={artifactStatusOn(bootstrap.artifacts)}
            />
          ) : (
            <StateView
              state={watches.isError ? 'failed' : 'loading'}
              message={
                watches.isError
                  ? watchErrorText(watches.error, 'Could not load your watches')
                  : 'Loading your watches…'
              }
            />
          ),
        },
        {
          id: 'new-channel',
          title: 'New channel',
          description:
            'Example: one agent for every policy you watch, delivered to Telegram as an hourly summary.',
          body: (
            <NewChannelForm
              api={channelApi}
              channels={data.data}
              surfaces={data.surface_status}
              agents={agents.data}
              agentsFailed={agentsFailed}
              refreshAgents={refreshAgents}
              onCreated={refresh}
            />
          ),
        },
      ]}
    />
  )
}
