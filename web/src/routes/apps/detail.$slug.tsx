import { createFileRoute } from '@tanstack/react-router'
import { useValidatedSearch } from '../../useValidatedSearch'
import { DetailPage } from '../../patterns'
import type { DataAppDetail } from '../../features/data-app-detail/types'
import {
  useDataAppDetailPage,
  validateDataAppDetailSearch,
} from '../../features/data-app-detail/useDataAppDetailPage'

export const Route = createFileRoute('/apps/detail/$slug')({
  validateSearch: validateDataAppDetailSearch,
  component: DataAppDetailRoute,
})

function DataAppDetailRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const page = useDataAppDetailPage(slug, api, bootstrap, useValidatedSearch(Route), false)
  return <DetailPage<DataAppDetail> {...page.props}>{page.body}</DetailPage>
}
