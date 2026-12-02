import { useQuery } from '@tanstack/react-query'
import { createFileRoute, useRouter } from '@tanstack/react-router'
import { HISTORY_QUERY_KEY } from '../../../features/admin-server-config/api'
import { HISTORY_HREF, historyEntries, navFor } from '../../../features/admin-server-config/model'
import { useServerConfig } from '../../../features/admin-server-config/useServerConfig'
import { LoadFailed } from '../../../patterns'
import { SettingsOverview } from '../../../patterns/SettingsOverview'
import { ServerConfigPending } from '../../../features/admin-server-config/ServerConfigPending'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/admin/server-config/history')({
  pendingComponent: ServerConfigPending,
  validateSearch: (search: Record<string, unknown>): { area?: string } =>
    typeof search.area === 'string' ? { area: search.area } : {},
  component: ServerConfigHistoryRoute,
})

function ServerConfigHistoryRoute() {
  const { api } = Route.useRouteContext()
  const { area } = useValidatedSearch(Route)
  const router = useRouter()
  const { client, settings, overview, restart } = useServerConfig(api)
  const history = useQuery({
    queryKey: [...HISTORY_QUERY_KEY, 200],
    queryFn: () => client.history(undefined, 200),
  })

  return (
    <SettingsOverview
      mode="history"
      query={settings}
      header={() => ({
        eyebrow: 'Instance settings',
        title: 'Change history',
        subtitle:
          'Every saved change, who made it and when. Filters look through the latest 200 changes.',
      })}
      nav={(data) => navFor(data, overview.data, 'history')}
      attention={() => []}
      restart={restart}
      history={(data) => historyEntries(data, history.data)}
      initialArea={area}
      onAreaChange={(next) =>
        void router.navigate({
          href: next === 'all' ? HISTORY_HREF : `${HISTORY_HREF}?area=${next}`,
          replace: true,
          resetScroll: false,
        })
      }
      loadState={{
        checks: overview.isPending ? 'loading' : overview.isError ? 'failed' : 'ready',
        history: history.isPending ? 'loading' : history.isError ? 'failed' : 'ready',
      }}
      loading="Loading history…"
      failed={<LoadFailed what="the settings" query={settings} />}
    />
  )
}
