import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ProseView } from '../../patterns/ProseView'
import { StateView } from '../../patterns/StateView'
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
      loading={<StateView state="loading" message="Loading the format guide…" />}
      failed={<StateView state="failed" message="Failed to load the format guide." />}
      notFound={<StateView state="not_found" message="Format guide not found." />}
    />
  )
}
