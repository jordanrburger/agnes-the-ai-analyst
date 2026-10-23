import type { ApiClient } from '../../api/client'
import { apiErrorCode } from '../../api/errorMessages'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import type { ConnectionSource } from '../my-connections/api'

export type Suggestion = components['schemas']['Suggestion']
export type ScheduleRun = components['schemas']['ScheduleRunOut']
export type InboxItem = components['schemas']['NotificationItem']
export type AdminSignal = components['schemas']['DashboardSignal']

export type CatalogTable = components['schemas']['CatalogTablesResponse']['tables'][number]
export type ArtifactRow = components['schemas']['ArtifactListItem']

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
}

export interface HomeFeatures {
  artifacts: boolean
  agents: boolean
}

export const ALL_FEATURES: HomeFeatures = { artifacts: true, agents: true }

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
                params: { query: { view: 'mine', sort: 'updated', limit: RECENT_ARTIFACTS } },
              }),
            )
          ).data,
        [],
      ),
  }
}
