import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell } from '../../patterns'
import { useLinkedApps } from '../../features/linked-apps/useLinkedApps'

function validateSearch(raw: Record<string, unknown>): { source?: string } {
  return typeof raw.source === 'string' && raw.source !== '' ? { source: raw.source } : {}
}

export const Route = createFileRoute('/admin/linked-apps')({
  validateSearch,
  component: LinkedAppsRoute,
})

function LinkedAppsRoute() {
  const { api } = Route.useRouteContext()
  const search = Route.useSearch()
  const { shell, primaryAction } = useLinkedApps(api, search.source)
  return (
    <BuilderShell
      {...shell}
      header={{
        title: 'Publish apps',
        back: { href: '/library', label: 'Library' },
        primaryAction,
      }}
    />
  )
}
