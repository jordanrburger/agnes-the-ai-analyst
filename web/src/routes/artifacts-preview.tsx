import { createFileRoute } from '@tanstack/react-router'
import { ArtifactsPreviewPage } from '../features/artifacts-preview/ArtifactsPreviewPage'
import { validateSearch } from '../features/artifacts-preview/state'

export const Route = createFileRoute('/artifacts-preview')({
  validateSearch,
  component: ArtifactsPreviewRoute,
})

function ArtifactsPreviewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  return (
    <ArtifactsPreviewPage
      client={api}
      search={search}
      currentUserId={bootstrap.user.id}
      isAdmin={bootstrap.user.is_admin}
      onSearch={(next) => navigate({ search: validateSearch({ ...next }), replace: true })}
    />
  )
}
