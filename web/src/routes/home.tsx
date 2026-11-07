import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { homeApi } from '../features/home/api'
import { HomePage } from '../features/home/HomePage'

interface HomeSearch {
  installed?: boolean
  tool?: string
}

export const Route = createFileRoute('/home')({
  validateSearch: (raw: Record<string, unknown>): HomeSearch => ({
    ...(raw.installed === '1' || raw.installed === 'true' || raw.installed === 1 || raw.installed === true
      ? { installed: true }
      : {}),
    ...(typeof raw.tool === 'string' ? { tool: raw.tool } : {}),
  }),
  component: HomeRoute,
})

function HomeRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const client = useMemo(() => homeApi(api), [api])

  useEffect(() => {
    document.title = `Home — ${bootstrap.instance.name || 'AI Harness'}`
  }, [bootstrap.instance.name])

  return (
    <HomePage
      client={client}
      userName={bootstrap.user.name}
      userEmail={bootstrap.user.email}
      brand={bootstrap.instance.brand || 'Agnes'}
      brandShort={bootstrap.instance.brand_short || bootstrap.instance.brand || 'Agnes'}
      support={bootstrap.instance.support ?? []}
      installed={Boolean(search.installed)}
      tool={search.tool ?? null}
    />
  )
}
