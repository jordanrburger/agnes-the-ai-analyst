import type { ApiClient } from '../../api/client'
import { apiErrorCode } from '../../api/errorMessages'
import { ApiError, errorDetail, fieldErrors, rawDetail, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import type { ConnectionSource } from '../my-connections/api'
import type { SavedLayout } from './homeLayout'

export type Suggestion = components['schemas']['Suggestion']
export type HomePin = components['schemas']['HomePin']
export type HomePinFromQuery = components['schemas']['HomePinFromQuery']
export type HomePinList = components['schemas']['HomePinList']
export type TileCandidate = components['schemas']['TileCandidate']
export type TileCandidateList = components['schemas']['TileCandidateList']
export type UsageCandidate = components['schemas']['UsageCandidate']
export type MetricCandidate = components['schemas']['MetricCandidate']
export type AppCandidate = components['schemas']['AppCandidate']
export type TileData = components['schemas']['ArtifactQueryResult']
export type ScheduleRun = components['schemas']['ScheduleRunOut']
export type InboxItem = components['schemas']['NotificationItem']
export type AdminSignal = components['schemas']['DashboardSignal']
export type DayFeed = components['schemas']['DayFeed']
export type DayFeedKind = 'meetings' | 'tasks'
export type DayBrief = components['schemas']['DayBrief']
export type IssueDetail = components['schemas']['LinearIssueDetail']
export type BriefRequest = components['schemas']['BriefRequest']

export type CatalogTable = components['schemas']['CatalogTablesResponse']['tables'][number]
export type ArtifactRow = components['schemas']['ArtifactListItem']

export interface ArtifactAccess {
  canEdit: boolean
  ownerName: string | null
}

export const PINS_KEY = ['home-dashboard', 'pins'] as const
export const CANDIDATES_KEY = ['home-dashboard', 'tile-candidates'] as const
const RECENT_ARTIFACTS = 4
export const UPDATES_FETCH = 50

export interface AgentResult {
  run: ScheduleRun
  schedule: ScheduleRow
}

export type Loaded<T> = T | null | undefined

export interface HomeSummary {
  agents: Loaded<AgentIndexRow[]>
  schedules: Loaded<ScheduleRow[]>
  connections: Loaded<ConnectionSource[]>
  inbox?: Loaded<InboxItem[]>
  signals?: Loaded<AdminSignal[]>
  meetings?: Loaded<DayFeed>
  tasks?: Loaded<DayFeed>
  retries?: Partial<Record<DayFeedKind, number>>
}

export interface HomeFeatures {
  artifacts: boolean
  agents: boolean
}

export const ALL_FEATURES: HomeFeatures = { artifacts: true, agents: true }

const NO_PINS: HomePinList = { pins: [], limit: 0 }

const NO_CANDIDATES: TileCandidateList = { candidates: [], usage: [], metrics: [], apps: [] }

export const isFeatureOff = (error: unknown) => apiErrorCode(error) === 'artifacts_disabled'

const unlessOff =
  <T>(fallback: T) =>
  (error: unknown): T => {
    if (isFeatureOff(error)) return fallback
    throw error
  }

const retryOnce = <T>(request: () => Promise<T>): Promise<T> => request().catch(() => request())

const agentsOff = (error: unknown) =>
  error instanceof ApiError &&
  typeof error.detail === 'object' &&
  error.detail !== null &&
  (error.detail as { kind?: unknown }).kind === 'agent_profiles_disabled'

export function homeDashboardApi(api: ApiClient, features: HomeFeatures = ALL_FEATURES) {
  const artifacts = <T>(request: () => Promise<T>, fallback: T): Promise<T> =>
    features.artifacts ? request().catch(unlessOff(fallback)) : Promise.resolve(fallback)
  const agents = async <T>(request: () => Promise<T>, fallback: T): Promise<T> => {
    if (!features.agents) return fallback
    try {
      return await retryOnce(request)
    } catch (error) {
      if (agentsOff(error)) return fallback
      throw error
    }
  }
  return {
    features,
    agents: (): Promise<AgentIndexRow[]> =>
      agents(async () => (await unwrap(api.GET('/api/v1/agents/index'))).agents, []),
    schedules: (): Promise<ScheduleRow[]> =>
      agents(
        async () =>
          (
            await unwrap(
              api.GET('/api/v1/agent-schedules', {
                params: { query: { include_last_success: true } },
              }),
            )
          ).data,
        [],
      ),
    connections: async (): Promise<ConnectionSource[]> =>
      (await retryOnce(() => unwrap(api.GET('/api/me/connections', { params: { query: {} } }))))
        .sources,
    day: (kind: DayFeedKind, fresh = false): Promise<DayFeed> =>
      unwrap(
        api.GET('/api/me/home/day/{kind}', {
          params: {
            path: { kind },
            query: { tz: Intl.DateTimeFormat().resolvedOptions().timeZone, fresh },
          },
        }),
      ),
    issue: (key: string, fresh = false): Promise<IssueDetail> =>
      unwrap(
        api.GET('/api/me/home/day/tasks/{key}', { params: { path: { key }, query: { fresh } } }),
      ),
    brief: (body: Omit<BriefRequest, 'tz'>): Promise<DayBrief> =>
      unwrap(
        api.POST('/api/me/home/day/brief', {
          body: { ...body, tz: Intl.DateTimeFormat().resolvedOptions().timeZone },
        }),
      ),
    updates: async (): Promise<InboxItem[]> =>
      (
        await unwrap(
          api.GET('/api/notifications', {
            params: { query: { section: 'updates', unread: true, limit: UPDATES_FETCH } },
          }),
        )
      ).items,
    signals: async (): Promise<AdminSignal[]> =>
      (await unwrap(api.GET('/api/admin/dashboard/signals'))).signals,
    pins: (): Promise<HomePinList> =>
      artifacts(() => unwrap(api.GET('/api/me/home/pins')), NO_PINS),
    pin: (artifactId: string, queryName: string): Promise<HomePin> =>
      unwrap(
        api.POST('/api/me/home/pins', { body: { artifact_id: artifactId, query_name: queryName } }),
      ),
    pinFromQuery: async (body: HomePinFromQuery): Promise<{ pin: HomePin; reused: boolean }> => {
      const { data, error, response } = await api.POST('/api/me/home/pins/from-query', { body })
      if (error !== undefined || !response.ok || data === undefined) {
        throw new ApiError(
          errorDetail(error, response),
          response.status,
          fieldErrors(error),
          rawDetail(error),
        )
      }
      return { pin: data, reused: response.status === 200 }
    },
    pinUsage: (key: string): Promise<HomePin> =>
      unwrap(api.POST('/api/me/home/pins/usage', { body: { key } })),
    pinMetric: (metricId: string): Promise<HomePin> =>
      unwrap(api.POST('/api/me/home/pins/metric', { body: { metric_id: metricId } })),
    pinApp: (app: string, metric: string): Promise<HomePin> =>
      unwrap(api.POST('/api/me/home/pins/app', { body: { app, metric } })),
    repin: (pin: HomePin): Promise<HomePin> => {
      if (pin.kind === 'usage')
        return unwrap(api.POST('/api/me/home/pins/usage', { body: { key: pin.query_name } }))
      if (pin.kind === 'metric')
        return unwrap(api.POST('/api/me/home/pins/metric', { body: { metric_id: pin.query_name } }))
      if (pin.kind === 'app')
        return unwrap(
          api.POST('/api/me/home/pins/app', {
            body: { app: pin.artifact_id, metric: pin.query_name },
          }),
        )
      return unwrap(
        api.POST('/api/me/home/pins', {
          body: { artifact_id: pin.artifact_id, query_name: pin.query_name },
        }),
      )
    },
    unpin: (pinId: string) =>
      unwrap(api.DELETE('/api/me/home/pins/{pin_id}', { params: { path: { pin_id: pinId } } })),
    reorder: (ids: string[]): Promise<HomePinList> =>
      unwrap(api.PUT('/api/me/home/pins/order', { body: { ids } })),
    candidates: (): Promise<TileCandidateList> =>
      artifacts(() => unwrap(api.GET('/api/me/home/tile-candidates')), NO_CANDIDATES),
    usageData: (key: string): Promise<TileData> =>
      unwrap(api.GET('/api/me/home/usage/{key}', { params: { path: { key } } })),
    metricData: (metricId: string): Promise<TileData> =>
      unwrap(
        api.GET('/api/me/home/metrics/{metric_id}', { params: { path: { metric_id: metricId } } }),
      ),
    appData: (app: string, metric: string, refresh = false): Promise<TileData> =>
      unwrap(
        api.GET('/api/me/home/apps/{slug}/numbers/{metric}', {
          params: { path: { slug: app, metric }, query: { refresh } },
        }),
      ),
    candidateValue: (artifactId: string, name: string): Promise<TileData> =>
      unwrap(
        api.GET('/api/me/home/candidates/{artifact_id}/{name}/value', {
          params: { path: { artifact_id: artifactId, name } },
        }),
      ),
    pinValue: (pinId: string): Promise<TileData> =>
      unwrap(api.GET('/api/me/home/pins/{pin_id}/value', { params: { path: { pin_id: pinId } } })),
    tileData: (artifactId: string, name: string, compute = true): Promise<TileData> =>
      unwrap(
        api.GET('/api/artifacts/{artifact_id}/data/{name}', {
          params: { path: { artifact_id: artifactId, name }, query: { compute } },
        }),
      ),
    artifactAccess: async (artifactId: string): Promise<ArtifactAccess> => {
      const { data } = await unwrap(
        api.GET('/api/artifacts', { params: { query: { id: artifactId, limit: 1 } } }),
      )
      const row = data[0]
      return {
        canEdit: row?.capabilities?.edit ?? false,
        ownerName: row?.owner_name ?? null,
      }
    },
    layout: (): Promise<SavedLayout> => unwrap(api.GET('/api/me/home/layout')),
    saveLayout: (
      layout: Record<string, unknown>,
      ifUpdatedAt?: string | null,
    ): Promise<SavedLayout> =>
      unwrap(api.PUT('/api/me/home/layout', { body: { layout, if_updated_at: ifUpdatedAt } })),
    resetLayout: () => unwrap(api.DELETE('/api/me/home/layout')),
    recentChats: async () => {
      const look = document.documentElement.dataset.look === 'next'
      const data = await unwrap(
        api.GET('/api/chat/sessions', { params: { query: look ? { collapse: true } : {} } }),
      )
      return Array.isArray(data) ? data : data.sessions
    },
    suggestions: async (): Promise<Suggestion[]> =>
      (await unwrap(api.GET('/api/chat/suggestions'))).items,
    tables: async (): Promise<CatalogTable[]> =>
      (await unwrap(api.GET('/api/catalog/tables'))).tables,
    recentArtifacts: (): Promise<ArtifactRow[]> =>
      artifacts(
        async () =>
          (
            await unwrap(
              api.GET('/api/artifacts', {
                params: {
                  query: {
                    view: 'mine',
                    include_trashed: false,
                    sort: 'updated',
                    limit: RECENT_ARTIFACTS,
                  },
                },
              }),
            )
          ).data,
        [],
      ),
    popularArtifacts: (): Promise<ArtifactRow[]> =>
      artifacts(
        async () =>
          (
            await unwrap(
              api.GET('/api/artifacts', {
                params: {
                  query: {
                    view: 'all',
                    include_trashed: false,
                    sort: 'opens',
                    limit: RECENT_ARTIFACTS,
                  },
                },
              }),
            )
          ).data,
        [],
      ),
    sharedArtifacts: (): Promise<ArtifactRow[]> =>
      artifacts(
        async () =>
          (
            await unwrap(
              api.GET('/api/artifacts', {
                params: {
                  query: {
                    view: 'shared',
                    include_trashed: false,
                    sort: 'opens',
                    limit: RECENT_ARTIFACTS,
                  },
                },
              }),
            )
          ).data,
        [],
      ),
  }
}
