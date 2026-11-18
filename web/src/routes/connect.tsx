import { useQuery } from '@tanstack/react-query'
import { createFileRoute, redirect } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { connectGate } from '../features/connect/redirect'
import { ConnectTools } from '../features/connect/ConnectTools'
import { homeApi } from '../features/home/api'
import { DetailPage, StateView } from '../patterns'

interface ConnectSearch {
  tool?: string
}

export const Route = createFileRoute('/connect')({
  validateSearch: (raw: Record<string, unknown>): ConnectSearch => ({
    ...(typeof raw.tool === 'string' ? { tool: raw.tool } : {}),
  }),
  beforeLoad: ({ context }) => {
    const target = connectGate(context.bootstrap.switches)
    if (target) throw redirect({ href: target, replace: true })
  },
  component: ConnectRoute,
})

function ConnectRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const client = useMemo(() => homeApi(api), [api])
  const query = useQuery({ queryKey: ['home', 'page'], queryFn: () => client.page() })
  const brand = bootstrap.instance.brand || 'Agnes'
  const brandShort = bootstrap.instance.brand_short || brand

  useEffect(() => {
    document.title = `Use ${brand} in your AI tool — ${bootstrap.instance.name || 'AI Harness'}`
  }, [brand, bootstrap.instance.name])

  return (
    <DetailPage
      query={query}
      wide
      header={() => ({
        title: `Use ${brand} in your AI tool`,
        subtitle:
          'Ask about your company’s data and documents from the AI tool you already use. Every answer shows its source, and you only see what you already have access to.',
      })}
      sections={(data) => [
        {
          id: 'connect',
          title: '',
          frame: false,
          body: (
            <ConnectTools
              client={client}
              data={data}
              brand={brand}
              brandShort={brandShort}
              tool={search.tool ?? null}
            />
          ),
        },
      ]}
      loading="Loading setup…"
      failed={<StateView state="failed" message="Couldn't load the setup. Reload to try again." />}
      notFound={<StateView state="not_found" message="This page isn't available." />}
    />
  )
}
