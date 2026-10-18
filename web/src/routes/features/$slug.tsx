import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink, PageSkeleton, StateView } from '../../patterns'
import { agnesFeaturesApi } from '../../features/agnes-features/api'
import { Article } from '../../features/agnes-features/Article'

export const Route = createFileRoute('/features/$slug')({
  component: FeaturePageRoute,
})

function FeaturePageRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => agnesFeaturesApi(api), [api])
  const page = useQuery({
    queryKey: ['agnes-features', 'page', slug],
    queryFn: () => client.page(slug),
  })

  useEffect(() => {
    if (page.data) document.title = `${page.data.header.title} — ${bootstrap.instance.brand}`
  }, [page.data, bootstrap.instance.brand])

  if (page.isPending) return <PageSkeleton kind="prose" label="Loading this page…" />
  if (page.isError) {
    if (page.error instanceof ApiError && page.error.status === 404) {
      return (
        <StateView
          state="not_found"
          message="Feature page not found."
          action={<AppLink href="/features">All features</AppLink>}
        />
      )
    }
    return <StateView state="failed" message="Failed to load this page." />
  }
  return <Article page={page.data} />
}
