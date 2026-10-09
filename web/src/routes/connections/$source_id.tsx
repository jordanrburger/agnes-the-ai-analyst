import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { detailBackFor } from '../../bootstrap'
import { DetailPage, StateView } from '../../patterns'
import { connectionDetailApi } from '../../features/connection-detail/api'
import {
  asideSections,
  connectionNotes,
  headerFacts,
  headerSignIn,
  mainSections,
} from '../../features/connection-detail/sections'
import type { SourceDetail } from '../../features/connection-detail/types'

const FALLBACK_BACK = { href: '/library?section=mcp_source', label: 'All connections' }

export const Route = createFileRoute('/connections/$source_id')({
  component: ConnectionDetailRoute,
})

function ConnectionDetailRoute() {
  const { source_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = connectionDetailApi(api)
  const back = detailBackFor(bootstrap, `/connections/${source_id}`) ?? FALLBACK_BACK

  const query = useQuery({
    queryKey: ['connection-detail', source_id],
    queryFn: () => client.get(source_id),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.name} — Connection — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<SourceDetail>
      query={query}
      header={(source) => ({
        eyebrow: 'Connection',
        title: source.name,
        subtitle:
          source.scope === 'per_user'
            ? 'An external system your agents can use. It runs on your own sign-in.'
            : 'An external system your agents can use. Your workspace is signed in for everyone.',
        back,
        facts: headerFacts(source),
        ...headerSignIn(source),
      })}
      notes={connectionNotes}
      sections={mainSections}
      aside={asideSections}
      loading={<StateView state="loading" message="Loading connection…" />}
      failed={<StateView state="failed" message="Failed to load this connection." />}
      notFound={<StateView state="not_found" message="This connection no longer exists." />}
    />
  )
}
