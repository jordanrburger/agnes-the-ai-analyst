import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type DashboardOverview = components['schemas']['DashboardOverviewResponse']
export type DashboardSignal = components['schemas']['DashboardSignal']
export type SetupChain = components['schemas']['SetupChain']
export type SetupStep = components['schemas']['app__api__admin_dashboard__SetupStep']

export function dashboardApi(api: ApiClient) {
  return {
    overview: (): Promise<DashboardOverview> => unwrap(api.GET('/api/admin/dashboard/overview')),
    signals: (): Promise<DashboardSignal[]> =>
      unwrap(api.GET('/api/admin/dashboard/signals')).then((response) => response.signals),
  }
}
