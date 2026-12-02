import { createFileRoute, redirect } from '@tanstack/react-router'
import { useEffect } from 'react'
import { IndexPage } from '../../patterns'
import { PHONE_QUERY, useNarrow } from '../../patterns/useNarrow'
import { usePeopleGroupsLayer } from '../../features/people/useGroupsLayer'
import { usePeopleChartPage } from '../../features/people/usePeopleChartPage'
import { usePeopleListPage } from '../../features/people/usePeopleListPage'
import {
  isLegacyPeopleSearch,
  parsePeopleSearch,
  peopleCanonicalHref,
  readStoredView,
  resolvePeopleView,
  writeStoredView,
} from '../../features/people/peopleView'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/people/')({
  validateSearch: parsePeopleSearch,
  beforeLoad: ({ location }) => {
    const raw = location.search as Record<string, unknown>
    if (!isLegacyPeopleSearch(raw)) return
    const narrow =
      typeof window !== 'undefined' && window.matchMedia?.(PHONE_QUERY).matches === true
    throw redirect({ href: peopleCanonicalHref(raw, readStoredView(), narrow), replace: true })
  },
  component: PeopleRoute,
})

function PeopleRoute() {
  const { bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const narrow = useNarrow(PHONE_QUERY)
  const view = resolvePeopleView(search, undefined, narrow)
  useEffect(() => writeStoredView(view), [view])
  const email = bootstrap.user.email
  const isAdmin = Boolean(bootstrap.user.is_admin)
  const layer = usePeopleGroupsLayer({ search, email, isAdmin, view })
  const chart = usePeopleChartPage({ search, email, isAdmin, layer, enabled: view === 'chart' })
  const list = usePeopleListPage({ search, email, isAdmin, layer, enabled: view === 'list' })
  if (view === 'chart') return <IndexPage {...chart} sections={chart.sections} />
  return <IndexPage {...list} search={list.search} />
}
