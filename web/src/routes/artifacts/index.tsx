import { createFileRoute, useLocation } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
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
  withoutStatusFilter,
} from '../../features/artifacts-filters/state'
import { artifactStatusOn } from '../../features/artifact-detail/settings'
import { termParams } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

const routeSearch = (raw: Record<string, unknown>): FiltersSearch & { copies_q?: string } => ({
  ...validateSearch(raw),
  ...termParams(raw, ['copies_q']),
})

export const Route = createFileRoute('/artifacts/')({
  validateSearch: routeSearch,
  component: ArtifactsFiltersRoute,
})

function ArtifactsFiltersRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const routed = useValidatedSearch(Route)
  const isAdmin = bootstrap.user.is_admin
  const recentlyOpened = bootstrap.switches?.artifact_recently_opened === true
  const statusOn = artifactStatusOn(bootstrap.artifacts)
  const me = bootstrap.user.id ? String(bootstrap.user.id) : null
  const { pathname, searchStr, state } = useLocation()
  const bareEntry = pathname === '/artifacts' && !searchStr
  const settled = (state as { artifactsPlace?: string } | undefined)?.artifactsPlace === 'all'
  const entry = bareEntry && !settled
  const back = useMemo(
    () => (entry ? returnPlace(readRememberedPlace(me), { isAdmin, recentlyOpened }) : null),
    [entry, me, isAdmin, recentlyOpened],
  )
  const [restoring, setRestoring] = useState<typeof back>(null)
  const routedBare = Object.keys(routed).length === 0
  const allLink =
    pathname === '/artifacts' && new URLSearchParams(searchStr).toString() === 'view=all'
  const target = back ?? restoring
  const returning = target !== null && routedBare
  const search = useMemo(() => {
    const parsed = validateSearch(returning && target ? placeSearch(target) : routed)
    const valid = statusOn ? parsed : withoutStatusFilter(parsed)
    if (valid.view === 'instance' && !isAdmin) return { ...valid, view: undefined }
    if (valid.view === 'recent' && !recentlyOpened) return { ...valid, view: undefined }
    return valid
  }, [routed, isAdmin, recentlyOpened, returning, target, statusOn])
  const navigate = Route.useNavigate()
  const params = new URLSearchParams(searchStr)
  const legacy =
    params.has('tag') ||
    params.has('live') ||
    params.has('keyword') ||
    params.has('new') ||
    params.has('knowledge_import') ||
    params.get('status') === 'final' ||
    params.get('status') === 'draft'
  const wantsNew = params.get('new') === '1'
  const [newRequest, setNewRequest] = useState(0)
  const [importOutcome] = useState(() => params.get('knowledge_import'))
  useEffect(() => {
    if (wantsNew) setNewRequest((n) => n + 1)
  }, [wantsNew])
  useEffect(() => {
    if (returning && back) {
      setRestoring(back)
      void navigate({ resetScroll: false, search: placeSearch(back), replace: true })
    } else if (entry && !back)
      void navigate({
        resetScroll: false,
        search: {},
        replace: true,
        state: (prev) => ({ ...prev, artifactsPlace: 'all' }),
      })
    else if (restoring && !routedBare) setRestoring(null)
  }, [returning, back, entry, restoring, routedBare, navigate])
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
      defaultEntry={(bareEntry || allLink) && !returning}
      isAdmin={bootstrap.user.is_admin}
      instanceName={bootstrap.instance.name}
      instanceSettings={bootstrap.artifacts}
      appTrash={bootstrap.switches?.data_app_trash === true}
      newArtifactRequest={newRequest}
      importOutcome={importOutcome}
      canChat={bootstrap.user.can_chat !== false}
      agentProfiles={bootstrap.flags?.guards.agent_profiles !== false}
      recentlyOpened={recentlyOpened}
      appsInAgnes={bootstrap.switches?.data_app_viewer === true}
      onSearch={(next, options) => {
        const chosen = nextSearch(next)
        const toAll = !options?.replace && Object.keys(chosen).length === 0
        if (toAll) setRestoring(null)
        void navigate({
          search: routed.copies_q ? { ...chosen, copies_q: routed.copies_q } : chosen,
          replace: options?.replace ?? false,
          resetScroll: false,
          ...(toAll ? { state: (prev) => ({ ...prev, artifactsPlace: 'all' }) } : {}),
        })
      }}
    />
  )
}
