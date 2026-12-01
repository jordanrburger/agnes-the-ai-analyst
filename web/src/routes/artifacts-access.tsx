import { createFileRoute } from '@tanstack/react-router'
import { AccessRequestPage } from '../features/artifact-access/AccessRequestPage'
import { useValidatedSearch } from '../useValidatedSearch'

type AccessSearch = { share?: string }

function validateSearch(raw: Record<string, unknown>): AccessSearch {
  return typeof raw.share === 'string' && raw.share !== '' ? { share: raw.share } : {}
}

export const Route = createFileRoute('/artifacts-access')({
  validateSearch,
  component: ArtifactsAccessRoute,
})

function ArtifactsAccessRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { share } = useValidatedSearch(Route)
  return (
    <AccessRequestPage
      client={api}
      share={share ?? ''}
      email={bootstrap.user.email ?? ''}
      brand={bootstrap.instance.name}
    />
  )
}
