import { useQuery } from '@tanstack/react-query'
import { createFileRoute, redirect } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { ConnectFailed } from '../features/connect/ConnectFailed'
import { ConnectBody, ConnectChoice, useToolSelection } from '../features/connect/ConnectTools'
import { connectGate } from '../features/connect/redirect'
import { homeApi } from '../features/home/api'
import { LandingPage, LandingSkeletonRows } from '../patterns/LandingPage'
import { brandNames } from '../brand'
import { useValidatedSearch } from '../useValidatedSearch'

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
  const search = useValidatedSearch(Route)
  const client = useMemo(() => homeApi(api), [api])
  const query = useQuery({ queryKey: ['home', 'page'], queryFn: () => client.page() })
  const { full: brand, short: brandShort } = brandNames(bootstrap.instance)
  const data = query.data
  const selection = useToolSelection(data, search.tool ?? null)

  useEffect(() => {
    document.title = `Use ${brand} in your AI tool — ${bootstrap.instance.name || 'AI Harness'}`
  }, [brand, bootstrap.instance.name])

  return (
    <LandingPage
      title={`Use ${brand} in your AI tool`}
      lead={
        <p className="fact-line">
          Ask about your company’s data and documents from the AI tool you already use. You only see
          what you already have access to.
        </p>
      }
      hero={
        data ? (
          <ConnectChoice
            agents={data.agents}
            connectorUi={data.mcp_connector_ui}
            choice={selection.choice}
            onPick={selection.pickChoice}
          />
        ) : undefined
      }
    >
      {query.isPending ? <LandingSkeletonRows rows={4} /> : null}
      {query.isError ? <ConnectFailed onRetry={() => void query.refetch()} /> : null}
      {data ? (
        <ConnectBody
          client={client}
          data={data}
          brand={brand}
          brandShort={brandShort}
          choice={selection.choice}
          other={selection.other}
          onPickOther={selection.pickOther}
        />
      ) : null}
    </LandingPage>
  )
}
