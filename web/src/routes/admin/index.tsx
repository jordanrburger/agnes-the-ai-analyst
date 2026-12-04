import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import {
  ADMIN_OVERVIEW_KEY,
  dashboardApi,
  type DashboardOverview,
} from '../../features/admin-dashboard/api'
import { overviewHeader } from '../../features/admin-dashboard/header'
import { overviewSections } from '../../features/admin-dashboard/sections'
import { DetailPage, LoadFailed, StateView } from '../../patterns'

export const Route = createFileRoute('/admin/')({
  component: AdminOverviewRoute,
})

function AdminOverviewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const query = useQuery({
    queryKey: ADMIN_OVERVIEW_KEY,
    queryFn: () => dashboardApi(api).overview(),
  })

  useEffect(() => {
    document.title = `Admin — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<DashboardOverview>
      query={query}
      header={overviewHeader}
      sections={(overview) => overviewSections(overview, api)}
      wide
      loading="Loading overview…"
      failed={<LoadFailed what="the overview" query={query} />}
      notFound={<StateView state="not_found" message="The overview is not available." />}
    />
  )
}
