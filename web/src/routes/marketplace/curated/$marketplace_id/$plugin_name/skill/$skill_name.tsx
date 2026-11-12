import { createFileRoute } from '@tanstack/react-router'
import { DetailPage } from '../../../../../../patterns'
import { useMarketplaceDetailPage } from '../../../../../../features/marketplace-detail/page'

export const Route = createFileRoute(
  '/marketplace/curated/$marketplace_id/$plugin_name/skill/$skill_name',
)({
  validateSearch: (search: Record<string, unknown>): { from?: string } =>
    typeof search.from === 'string' ? { from: search.from } : {},
  component: MarketplaceDetailRoute,
})

function MarketplaceDetailRoute() {
  const { marketplace_id, plugin_name, skill_name } = Route.useParams()
  const { from } = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const { page, dialogs } = useMarketplaceDetailPage({
    api,
    bootstrap,
    target: {
      source: 'curated',
      marketplaceId: marketplace_id,
      pluginName: plugin_name,
      inner: { kind: 'skill', name: skill_name },
    },
    path: `/marketplace/curated/${marketplace_id}/${plugin_name}/skill/${skill_name}`,
    from,
  })
  return <DetailPage {...page}>{dialogs}</DetailPage>
}
