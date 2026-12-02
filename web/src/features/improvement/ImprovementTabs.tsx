import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { SectionTabs, type SectionTab } from '../../patterns'
import { dashboardApi, type DashboardOverview } from '../admin-dashboard/api'
import { improvementTabs } from './paths'

type TabWaiting = NonNullable<DashboardOverview['tabs']>[number]

export const WAITING_TABS_KEY = ['improvement', 'waiting-tabs'] as const

export function withWaiting(
  tabs: readonly SectionTab[],
  waiting: readonly TabWaiting[] | undefined,
): SectionTab[] {
  const counts = new Map((waiting ?? []).map((tab) => [tab.href, tab.count]))
  return tabs.map((tab) => {
    const count = counts.get(tab.href)
    return count ? { ...tab, count } : tab
  })
}

export function ImprovementTabs({
  api,
  bootstrap,
  path,
}: {
  api: ApiClient
  bootstrap: Bootstrap
  path: string
}) {
  const waiting = useQuery({
    queryKey: WAITING_TABS_KEY,
    queryFn: () => dashboardApi(api).overview(),
    select: (overview) => overview.tabs,
    enabled: bootstrap.user.is_admin,
    staleTime: 30_000,
  })
  return <SectionTabs items={withWaiting(improvementTabs(bootstrap, path), waiting.data)} />
}
