import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ArtifactsFiltersPage } from '../../features/artifacts-filters/ArtifactsFiltersPage'
import {
  isHomePlace,
  readRememberedPlace,
  rememberPlace,
  returnPlace,
} from '../../features/artifacts-filters/rememberedPlace'
import {
  nextSearch,
  placeOf,
  placeSearch,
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
  const me = bootstrap.user.id ? String(bootstrap.user.id) : null
  const { pathname, searchStr, state } = useLocation()
  const bareEntry = pathname === '/artifacts' && !searchStr
  const locationKey = (state as { key?: string } | undefined)?.key ?? ''
  const ownNavigation = useRef(false)
  const chosenEntry = useRef<string | null>(null)
  if (ownNavigation.current && bareEntry) {
    chosenEntry.current = locationKey
    ownNavigation.current = false
  }
  const entry = bareEntry && chosenEntry.current !== locationKey ? locationKey : null
  const back = useMemo(
    () =>
      entry === null ? null : returnPlace(readRememberedPlace(me), { isAdmin, recentlyOpened }),
    [entry, me, isAdmin, recentlyOpened],
  )
  const [restoring, setRestoring] = useState<typeof back>(null)
  const routedBare = Object.keys(routed).length === 0
  const target = back ?? restoring
  const returning = target !== null && routedBare
  const search = useMemo(() => {
    const valid = validateSearch(returning && target ? placeSearch(target) : routed)
    if (valid.view === 'instance' && !isAdmin) return { ...valid, view: undefined }
    if (valid.view === 'recent' && !recentlyOpened) return { ...valid, view: undefined }
    return valid
  }, [routed, isAdmin, recentlyOpened, returning, target])
  const navigate = Route.useNavigate()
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
  useEffect(() => {
    if (returning && back) {
      setRestoring(back)
      void navigate({ resetScroll: false, search: placeSearch(back), replace: true })
    } else if (restoring && !routedBare) setRestoring(null)
  }, [returning, back, restoring, routedBare, navigate])
  const place = placeOf(search)
  useEffect(() => {
    if (!returning && !legacy && isHomePlace(place)) rememberPlace(me, place)
  }, [place, me, returning, legacy])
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
      defaultEntry={bareEntry && !returning}
      isAdmin={bootstrap.user.is_admin}
      instanceName={bootstrap.instance.name}
      instanceSettings={bootstrap.artifacts}
      appTrash={bootstrap.switches?.data_app_trash === true}
      newArtifactRequest={newRequest}
      canChat={bootstrap.user.can_chat !== false}
      agentProfiles={bootstrap.flags?.guards.agent_profiles !== false}
      recentlyOpened={recentlyOpened}
      onSearch={(next, options) => {
        const chosen = nextSearch(next)
        if (!options?.replace && Object.keys(chosen).length === 0) {
          ownNavigation.current = true
          setRestoring(null)
        }
        void navigate({
          search: chosen,
          replace: options?.replace ?? false,
          resetScroll: false,
        })
      }}
    />
  )
}
