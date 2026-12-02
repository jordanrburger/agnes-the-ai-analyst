import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell } from '../../patterns'
import { usePluginsDestination } from '../../features/library-classic/switch'
import { useLinkedApps } from '../../features/linked-apps/useLinkedApps'
import { termParams } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

function validateSearch(raw: Record<string, unknown>): { source?: string; servers_q?: string } {
  return termParams(raw, ['source', 'servers_q'])
}

export const Route = createFileRoute('/admin/linked-apps')({
  validateSearch,
  component: LinkedAppsRoute,
})

function LinkedAppsRoute() {
  const { api } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const { shell, primaryAction } = useLinkedApps(api, search.source)
  const appsPage = usePluginsDestination()
  return (
    <BuilderShell
      {...shell}
      header={{
        title: 'Publish apps',
        back: appsPage ? { href: '/apps', label: 'Apps' } : { href: '/library', label: 'Library' },
        primaryAction,
      }}
    />
  )
}
