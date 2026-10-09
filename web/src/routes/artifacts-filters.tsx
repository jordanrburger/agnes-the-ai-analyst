import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import { ArtifactsFiltersPage } from '../features/artifacts-filters/ArtifactsFiltersPage'
import {
  nextSearch,
  onlySelectionChanged,
  type FiltersSearch,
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
  const params = new URLSearchParams(useLocation().searchStr)
  const legacy =
    params.has('tag') ||
    params.has('live') ||
    params.has('keyword') ||
    params.has('new') ||
    params.get('status') === 'final' ||
    params.get('status') === 'draft'
  const openNew = useRef(params.get('new') === '1').current
  const rewrite = legacy ? JSON.stringify(nextSearch(search)) : null
  useEffect(() => {
    if (rewrite) navigate({ search: JSON.parse(rewrite) as FiltersSearch, replace: true })
  }, [rewrite, navigate])
  return (
    <ArtifactsFiltersPage
      client={api}
      search={search}
      currentUserId={bootstrap.user.id}
      isAdmin={bootstrap.user.is_admin}
      instanceSettings={bootstrap.artifacts}
      openNewArtifact={openNew}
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
