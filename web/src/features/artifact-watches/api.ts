import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { watchErrorText } from '../artifacts-filters/watchChannelApi'

export type MyWatch = components['schemas']['ArtifactWatch']
type MyWatchesResponse = components['schemas']['MyWatchesResponse']
export type DeliveryTestResult = components['schemas']['DeliveryTestResult']
export type ChannelPatch = components['schemas']['WatchChannelUpdate']

export const MY_WATCHES_KEY = ['artifact-watches', 'mine']
export const AGENT_NAMES_KEY = ['artifact-watches', 'agent-names']

interface AgentRow {
  id: string
  name?: string | null
}

const isAgentRow = (value: unknown): value is AgentRow =>
  typeof value === 'object' && value !== null && 'id' in value && typeof value.id === 'string'

const agentRows = (body: unknown): AgentRow[] => {
  if (typeof body !== 'object' || body === null || !('data' in body)) return []
  return Array.isArray(body.data) ? body.data.filter(isAgentRow) : []
}

const withMessage = async <T>(call: Promise<T>, fallback: string): Promise<T> => {
  try {
    return await call
  } catch (error) {
    throw new Error(watchErrorText(error, fallback), { cause: error })
  }
}

const channelPath = (channelId: string) => ({ params: { path: { channel_id: channelId } } })

export function artifactWatchesApi(api: ApiClient) {
  return {
    myWatches: async (): Promise<MyWatch[]> => {
      const body: MyWatchesResponse = await withMessage(
        unwrap(api.GET('/api/me/artifact-watches')),
        'Could not load your watches',
      )
      return body.data
    },
    agentNames: async (): Promise<Record<string, string>> => {
      const body: unknown = await unwrap(api.GET('/api/v1/agents'))
      return Object.fromEntries(agentRows(body).flatMap((a) => (a.name ? [[a.id, a.name]] : [])))
    },
    testChannel: (channelId: string): Promise<DeliveryTestResult> =>
      withMessage(
        unwrap(
          api.POST('/api/me/artifact-watch-channels/{channel_id}/test', channelPath(channelId)),
        ),
        'Could not send the test',
      ),
    updateChannel: (channelId: string, body: ChannelPatch) =>
      withMessage(
        unwrap(
          api.PATCH('/api/me/artifact-watch-channels/{channel_id}', {
            ...channelPath(channelId),
            body,
          }),
        ),
        'Could not update the channel',
      ),
    removeChannel: (channelId: string) =>
      withMessage(
        unwrap(api.DELETE('/api/me/artifact-watch-channels/{channel_id}', channelPath(channelId))),
        'Could not remove the channel',
      ),
    unwatch: (artifactId: string, watchId: string) =>
      withMessage(
        unwrap(
          api.DELETE('/api/artifacts/{artifact_id}/watches/{watch_id}', {
            params: { path: { artifact_id: artifactId, watch_id: watchId } },
          }),
        ),
        'Could not stop watching',
      ),
  }
}

export type ArtifactWatchesApi = ReturnType<typeof artifactWatchesApi>
