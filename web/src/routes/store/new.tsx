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
  const search = Route.useSearch()
  return <StoreNewPage key={search.type ?? ''} type={search.type} />
}

function StoreNewPage({ type }: { type?: EntityType }) {
  const { api, bootstrap } = Route.useRouteContext()
  const { shell, primaryAction } = useStoreUpload(api, bootstrap.user.is_admin, type)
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
