import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell } from '../../patterns'
import { isEntityType, type EntityType } from '../../features/store-upload/model'
import { useStoreUpload } from '../../features/store-upload/useStoreUpload'

function validateSearch(raw: Record<string, unknown>): { type?: EntityType } {
  return isEntityType(raw.type) ? { type: raw.type } : {}
}

export const Route = createFileRoute('/store/new')({
  validateSearch,
  component: StoreNewRoute,
})

function StoreNewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const { shell, primaryAction } = useStoreUpload(api, bootstrap.user.is_admin, search.type)
  return (
    <BuilderShell
      {...shell}
      header={{
        title: 'Upload to Store',
        back: { href: '/marketplace?tab=flea', label: 'Marketplace' },
        primaryAction,
      }}
    />
  )
}
