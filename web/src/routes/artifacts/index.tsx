import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { ArtifactsFiltersPage } from '../../features/artifacts-filters/ArtifactsFiltersPage'
import {
  nextSearch,
  type FiltersSearch,
  validateSearch,
} from '../../features/artifacts-filters/state'

export const Route = createFileRoute('/artifacts/')({
  validateSearch,
  component: ArtifactsFiltersRoute,
})

function ArtifactsFiltersRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const routed = Route.useSearch()
  const isAdmin = bootstrap.user.is_admin
  const recentlyOpened = bootstrap.switches?.artifact_recently_opened === true
  const search = useMemo(() => {
    const valid = validateSearch(routed)
    if (valid.view === 'instance' && !isAdmin) return { ...valid, view: undefined }
    if (valid.view === 'recent' && !recentlyOpened) return { ...valid, view: undefined }
    return valid
  }, [routed, isAdmin, recentlyOpened])
  const navigate = Route.useNavigate()
  const { pathname, searchStr } = useLocation()
  const params = new URLSearchParams(searchStr)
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
      defaultEntry={pathname === '/artifacts' && !searchStr}
      isAdmin={bootstrap.user.is_admin}
      instanceName={bootstrap.instance.name}
      instanceSettings={bootstrap.artifacts}
      appTrash={bootstrap.switches?.data_app_trash === true}
      newArtifactRequest={newRequest}
      canChat={bootstrap.user.can_chat !== false}
      agentProfiles={bootstrap.flags?.guards.agent_profiles !== false}
      recentlyOpened={recentlyOpened}
      onSearch={(next, options) =>
        navigate({
          search: nextSearch(next),
          replace: options?.replace ?? false,
          resetScroll: false,
        })
      }
    />
  )
}
