import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type DashboardOverview = components['schemas']['DashboardOverviewResponse']
export type DashboardSignal = components['schemas']['DashboardSignal']
export type ServerResources = components['schemas']['ServerResourcesResponse']
export type SetupChain = components['schemas']['SetupChain']
export type SetupStep = components['schemas']['app__api__admin_dashboard__SetupStep']

export const ADMIN_OVERVIEW_KEY = ['improvement', 'admin-overview'] as const

export function dashboardApi(api: ApiClient) {
  return {
    overview: (): Promise<DashboardOverview> => unwrap(api.GET('/api/admin/dashboard/overview')),
    resources: (): Promise<ServerResources> => unwrap(api.GET('/api/admin/dashboard/resources')),
    signals: (): Promise<DashboardSignal[]> =>
      unwrap(api.GET('/api/admin/dashboard/signals')).then((response) => response.signals),
  }
}
