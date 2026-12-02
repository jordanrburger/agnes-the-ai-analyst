import { createFileRoute } from '@tanstack/react-router'
import { DetailPage } from '../../../../../patterns'
import { useMarketplaceDetailPage } from '../../../../../features/marketplace-detail/page'
import { useValidatedSearch } from '../../../../../useValidatedSearch'

export const Route = createFileRoute('/marketplace/flea/$entity_id/skill/$skill_name')({
  validateSearch: (search: Record<string, unknown>): { from?: string } =>
    typeof search.from === 'string' ? { from: search.from } : {},
  component: MarketplaceDetailRoute,
})

function MarketplaceDetailRoute() {
  const { entity_id, skill_name } = Route.useParams()
  const { from } = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const { page, dialogs } = useMarketplaceDetailPage({
    api,
    bootstrap,
    target: { source: 'flea', entityId: entity_id, inner: { kind: 'skill', name: skill_name } },
    path: `/marketplace/flea/${entity_id}/skill/${skill_name}`,
    from,
  })
  return <DetailPage {...page}>{dialogs}</DetailPage>
}
