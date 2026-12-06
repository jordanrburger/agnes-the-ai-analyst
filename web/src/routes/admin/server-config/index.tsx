import { useQuery } from '@tanstack/react-query'
import { createFileRoute, useRouter } from '@tanstack/react-router'
import { useEffect } from 'react'
import { HISTORY_QUERY_KEY } from '../../../features/admin-server-config/api'
import { answers, SYNONYMS } from '../../../features/admin-server-config/copy'
import {
  attentionItems,
  HISTORY_HREF,
  historyEntries,
  legacyTarget,
  navFor,
  searchIndex,
  setupSteps,
  storedIssueAttention,
} from '../../../features/admin-server-config/model'
import { useServerConfig } from '../../../features/admin-server-config/useServerConfig'
import { LoadFailed } from '../../../patterns'
import { SettingsOverview } from '../../../patterns/SettingsOverview'
import { ServerConfigPending } from '../../../features/admin-server-config/ServerConfigPending'
import { useBrand } from '../../../brand'

export const Route = createFileRoute('/admin/server-config/')({
  pendingComponent: ServerConfigPending,
  component: ServerConfigOverviewRoute,
})

function ServerConfigOverviewRoute() {
  const brand = useBrand()
  const { api } = Route.useRouteContext()
  const { client, settings, overview, restart } = useServerConfig(api)
  const history = useQuery({
    queryKey: [...HISTORY_QUERY_KEY, 50],
    queryFn: () => client.history(),
  })
  const router = useRouter()
  useEffect(() => {
    const to = settings.data && legacyTarget(settings.data, window.location.hash)
    if (to) router.history.replace(to)
  }, [settings.data, router])

  return (
    <SettingsOverview
      query={settings}
      header={() => ({
        eyebrow: 'Admin',
        title: 'Instance settings',
        subtitle: `How this ${brand.full} instance is set up. Start with anything that needs attention.`,
      })}
      nav={(data) => navFor(data, overview.data, 'overview')}
      attention={(data) => {
        const issues = attentionItems(overview.isSuccess ? overview.data : undefined)
        const stored = storedIssueAttention(data)
        return stored ? [stored, ...issues] : issues
      }}
      setup={() => setupSteps(overview.isSuccess ? overview.data : undefined)}
      restart={restart}
      history={(data) => historyEntries(data, history.data)}
      loadState={{
        checks: overview.isPending ? 'loading' : overview.isError ? 'failed' : 'ready',
        history: history.isPending ? 'loading' : history.isError ? 'failed' : 'ready',
      }}
      historyHref={HISTORY_HREF}
      search={{ index: (d) => searchIndex(d, overview.data), synonyms: SYNONYMS, answers }}
      loading="Loading settings…"
      failed={<LoadFailed what="the settings" query={settings} />}
    />
  )
}
