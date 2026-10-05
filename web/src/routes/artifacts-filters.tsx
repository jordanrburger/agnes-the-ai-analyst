import { createFileRoute } from '@tanstack/react-router'
import { ArtifactsFiltersPage } from '../features/artifacts-filters/ArtifactsFiltersPage'
import {
  nextSearch,
  onlySelectionChanged,
  validateSearch,
} from '../features/artifacts-filters/state'

export const Route = createFileRoute('/artifacts-filters')({
  validateSearch,
  component: ArtifactsFiltersRoute,
})

function ArtifactsFiltersRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const raw = Route.useSearch()
  const search =
    raw.view === 'instance' && !bootstrap.user.is_admin ? { ...raw, view: undefined } : raw
  const navigate = Route.useNavigate()
  return (
    <ArtifactsFiltersPage
      client={api}
      search={search}
      currentUserId={bootstrap.user.id}
      isAdmin={bootstrap.user.is_admin}
      onSearch={(next, options) =>
        navigate({
          search: nextSearch(next),
          replace: options?.replace ?? false,
          resetScroll: !onlySelectionChanged(search, next),
        })
      }
    />
  )
}
