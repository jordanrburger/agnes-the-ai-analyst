import { createFileRoute } from '@tanstack/react-router'
import { useValidatedSearch } from '../../useValidatedSearch'
import { DetailPage } from '../../patterns'
import type { DataAppDetail } from '../../features/data-app-detail/types'
import {
  useDataAppDetailPage,
  validateDataAppDetailSearch,
} from '../../features/data-app-detail/useDataAppDetailPage'

export const Route = createFileRoute('/admin/apps_/$slug')({
  validateSearch: validateDataAppDetailSearch,
  component: AdminDataAppDetailRoute,
})

function AdminDataAppDetailRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const page = useDataAppDetailPage(slug, api, bootstrap, useValidatedSearch(Route), true)
  return <DetailPage<DataAppDetail> {...page.props}>{page.body}</DetailPage>
}
