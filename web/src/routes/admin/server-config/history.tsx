import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { HISTORY_QUERY_KEY } from '../../../features/admin-server-config/api'
import { historyEntries, navFor } from '../../../features/admin-server-config/model'
import { useServerConfig } from '../../../features/admin-server-config/useServerConfig'
import { StateView } from '../../../patterns'
import { SettingsOverview } from '../../../patterns/SettingsOverview'

export const Route = createFileRoute('/admin/server-config/history')({
  validateSearch: (search: Record<string, unknown>): { area?: string } =>
    typeof search.area === 'string' ? { area: search.area } : {},
  component: ServerConfigHistoryRoute,
})

function ServerConfigHistoryRoute() {
  const { api } = Route.useRouteContext()
  const { area } = Route.useSearch()
  const { client, settings, overview, restart } = useServerConfig(api)
  const history = useQuery({
    queryKey: HISTORY_QUERY_KEY,
    queryFn: () => client.history(undefined, 200),
  })

  return (
    <SettingsOverview
      mode="history"
      query={settings}
      header={() => ({
        eyebrow: 'Server config',
        title: 'Change history',
        subtitle:
          'Every saved change, who made it and when. Filters look through the latest 200 changes.',
      })}
      nav={(data) => navFor(data, overview.data, 'history')}
      attention={() => []}
      restart={restart}
      history={(data) => historyEntries(data, history.data)}
      initialArea={area}
      loadState={{
        checks: overview.isPending ? 'loading' : overview.isError ? 'failed' : 'ready',
        history: history.isPending ? 'loading' : history.isError ? 'failed' : 'ready',
      }}
      loading={<StateView state="loading" message="Loading history…" />}
      failed={<StateView state="failed" message="Failed to load settings" />}
    />
  )
}
