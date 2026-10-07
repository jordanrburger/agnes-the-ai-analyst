import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ProseView } from '../../../patterns/ProseView'
import { StateView } from '../../../patterns/StateView'
import {
  guideHeader,
  guideQuery,
  type MarketplaceGuide,
} from '../../../features/marketplace-guide/guides'

export const Route = createFileRoute('/marketplace/guide/curated')({
  component: CuratedGuideRoute,
})

function CuratedGuideRoute() {
  const { bootstrap } = Route.useRouteContext()
  const brand = bootstrap.instance.brand
  const query = useMemo(() => guideQuery('curated', brand), [brand])

  return (
    <ProseView<MarketplaceGuide>
      query={query}
      header={guideHeader}
      source={(guide) => guide.markdown}
      loading={<StateView state="loading" message="Loading guide…" />}
      notFound={<StateView state="not_found" message="Guide not found." />}
    />
  )
}
