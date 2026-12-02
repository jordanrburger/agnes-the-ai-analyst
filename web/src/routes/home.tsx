import { createFileRoute, redirect } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { connectTarget } from '../features/connect/redirect'
import { homeApi } from '../features/home/api'
import { HomePage } from '../features/home/HomePage'
import { searchFlag } from '../searchParams'
import { termParams } from '../patterns/listState'
import { brandNames } from '../brand'
import { useValidatedSearch } from '../useValidatedSearch'

interface HomeSearch {
  installed?: boolean
  tool?: string
  agents_q?: string
  tools_q?: string
}

export const Route = createFileRoute('/home')({
  validateSearch: (raw: Record<string, unknown>): HomeSearch => ({
    ...(searchFlag(raw.installed) ? { installed: true } : {}),
    ...(typeof raw.tool === 'string' ? { tool: raw.tool } : {}),
    ...termParams(raw, ['agents_q', 'tools_q']),
  }),
  beforeLoad: ({ context, location, search }) => {
    if (context.bootstrap.switches?.connect_page !== true) return
    const target = connectTarget(location.hash, search.tool)
    if (target) throw redirect({ href: target, replace: true })
  },
  component: HomeRoute,
})

function HomeRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const client = useMemo(() => homeApi(api), [api])

  useEffect(() => {
    document.title = `Home — ${bootstrap.instance.name || 'AI Harness'}`
  }, [bootstrap.instance.name])

  return (
    <HomePage
      client={client}
      userName={bootstrap.user.name}
      userEmail={bootstrap.user.email}
      brand={brandNames(bootstrap.instance).full}
      brandShort={brandNames(bootstrap.instance).short}
      support={bootstrap.instance.support ?? []}
      installed={Boolean(search.installed)}
      tool={search.tool ?? null}
      searching={Boolean(search.agents_q || search.tools_q)}
      connectPage={bootstrap.switches?.connect_page === true}
    />
  )
}
