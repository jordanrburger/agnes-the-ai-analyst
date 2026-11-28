import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ProseView } from '../../patterns/ProseView'
import { StateView } from '../../patterns/StateView'
import { LoadFailed } from '../../patterns/LoadFailed'
import {
  marketplaceFormatGuideApi,
  type MarketplaceFormatGuide,
} from '../../features/marketplace-format-guide/api'

export const Route = createFileRoute('/marketplace/format-guide')({
  component: MarketplaceFormatGuideRoute,
})

function MarketplaceFormatGuideRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => marketplaceFormatGuideApi(api), [api])
  const guide = useQuery({ queryKey: ['marketplace-format-guide'], queryFn: () => client.get() })

  return (
    <ProseView<MarketplaceFormatGuide>
      query={guide}
      header={(doc) => ({
        eyebrow: 'Marketplace',
        title: doc.title,
        back: { href: '/marketplace', label: 'Marketplace' },
      })}
      source={(doc) => doc.markdown}
      toc
      loading="Loading the format guide…"
      failed={<LoadFailed what="the format guide" query={guide} />}
      notFound={<StateView state="not_found" message="Format guide not found." />}
    />
  )
}
