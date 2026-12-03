import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { ApiError } from '../../api/errors'
import { PageSkeleton, StateView } from '../../patterns'
import { agnesFeaturesApi } from '../../features/agnes-features/api'
import { Landing } from '../../features/agnes-features/Landing'
import { useBrand } from '../../brand'

export const Route = createFileRoute('/features/')({
  component: FeaturesOverviewRoute,
})

function FeaturesOverviewRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => agnesFeaturesApi(api), [api])
  const overview = useQuery({
    queryKey: ['agnes-features', 'overview'],
    queryFn: () => client.overview(),
  })

  useEffect(() => {
    document.title = `${brand.full} features — ${bootstrap.instance.brand}`
  }, [brand.full, bootstrap.instance.brand])

  if (overview.isPending)
    return <PageSkeleton kind="detail" label={`Loading ${brand.full} features…`} />
  if (overview.isError) {
    const missing = overview.error instanceof ApiError && overview.error.status === 404
    return (
      <StateView
        state={missing ? 'not_found' : 'failed'}
        message={
          missing
            ? `${brand.full} features are not available.`
            : `Failed to load ${brand.full} features.`
        }
      />
    )
  }
  return <Landing data={overview.data} />
}
