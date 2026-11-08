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
  connectionSubtitle,
  headerSignIn,
  mainSections,
} from '../../features/connection-detail/sections'
import type { SourceDetail } from '../../features/connection-detail/types'
import { mcpHeaderMedia } from '../../features/mcp-sources/McpIcon'
import { pluginsDestinationOn } from '../../features/library-classic/switch'

const fallbackBack = (pluginsOn: boolean) => ({
  href: pluginsOn ? '/plugins?view=connections' : '/library?section=mcp_source',
  label: 'All connections',
})

export const Route = createFileRoute('/connections/$source_id')({
  component: ConnectionDetailRoute,
})

function ConnectionDetailRoute() {
  const { source_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = connectionDetailApi(api)
  const back =
    detailBackFor(bootstrap, `/connections/${source_id}`) ??
    fallbackBack(pluginsDestinationOn(bootstrap))

  const query = useQuery({
    queryKey: ['connection-detail', source_id],
    queryFn: () => client.get(source_id),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.display_name || query.data.name} — Connection — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<SourceDetail>
      query={query}
      header={(source) => ({
        eyebrow: 'Connection',
        title: source.display_name || source.name,
        media: mcpHeaderMedia(
          source.catalog_slug,
          source.catalog_name || source.display_name || source.name,
        ),
        subtitle: connectionSubtitle(source),
        back,
        facts: headerFacts(source),
        ...headerSignIn(source),
      })}
      notes={connectionNotes}
      sections={mainSections}
      aside={asideSections}
      loading="Loading connection…"
      failed={<StateView state="failed" message="Failed to load this connection." />}
      notFound={<StateView state="not_found" message="This connection no longer exists." />}
    />
  )
}
