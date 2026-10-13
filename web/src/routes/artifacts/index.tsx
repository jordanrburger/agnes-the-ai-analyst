import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { ArtifactsFiltersPage } from '../../features/artifacts-filters/ArtifactsFiltersPage'
import {
  nextSearch,
  onlySelectionChanged,
  type FiltersSearch,
  validateSearch,
} from '../../features/artifacts-filters/state'

export const Route = createFileRoute('/artifacts/')({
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
  const wantsNew = params.get('new') === '1'
  const [newRequest, setNewRequest] = useState(0)
  useEffect(() => {
    if (wantsNew) setNewRequest((n) => n + 1)
  }, [wantsNew])
  const rewrite = legacy ? JSON.stringify(nextSearch(search)) : null
  useEffect(() => {
    if (rewrite)
      navigate({ resetScroll: false, search: JSON.parse(rewrite) as FiltersSearch, replace: true })
  }, [rewrite, navigate])
  return (
    <ArtifactsFiltersPage
      client={api}
      search={search}
      currentUserId={bootstrap.user.id}
      isAdmin={bootstrap.user.is_admin}
      instanceName={bootstrap.instance.name}
      instanceSettings={bootstrap.artifacts}
      newArtifactRequest={newRequest}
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
