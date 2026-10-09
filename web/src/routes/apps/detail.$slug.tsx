import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { DetailPage } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { dataAppDetailApi } from '../../features/data-app-detail/api'
import {
  asideSections,
  DETAIL_QUERY_KEY,
  mainSections,
} from '../../features/data-app-detail/sections'
import type { DataAppDetail } from '../../features/data-app-detail/types'

export const Route = createFileRoute('/apps/detail/$slug')({
  component: DataAppDetailRoute,
})

function DataAppDetailRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = dataAppDetailApi(api)

  const query = useQuery({
    queryKey: DETAIL_QUERY_KEY(slug),
    queryFn: () => client.get(slug),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.name} — Data apps — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const canManage =
    query.data !== undefined &&
    (query.data.owner_user_id === bootstrap.user.id || bootstrap.user.is_admin)

  return (
    <DetailPage<DataAppDetail>
      query={query}
      header={(app) => ({
        title: app.name,
        subtitle: app.effective_description || '',
        back: { href: '/library?section=data_app', label: 'All apps' },
      })}
      sections={(app) => mainSections(app, { api, canManage, isAdmin: bootstrap.user.is_admin })}
      aside={(app) => asideSections(app, api)}
      loading={<StateView state="loading" message="Loading data app…" />}
      failed={<StateView state="failed" message="Failed to load this data app." />}
      notFound={<StateView state="not_found" message="This data app no longer exists." />}
    />
  )
}
