import { createFileRoute, redirect } from '@tanstack/react-router'
import { useEffect } from 'react'
import { IndexPage, ListPanePage } from '../../patterns'
import { usePeopleChartPage } from '../../features/people/usePeopleChartPage'
import { usePeopleListPage } from '../../features/people/usePeopleListPage'
import { usePeopleUnitsPage } from '../../features/people/usePeopleUnitsPage'
import {
  isLegacyPeopleSearch,
  parsePeopleSearch,
  peopleCanonicalHref,
  readStoredView,
  resolvePeopleView,
  writeStoredView,
} from '../../features/people/peopleView'

export const Route = createFileRoute('/people/')({
  validateSearch: parsePeopleSearch,
  beforeLoad: ({ location }) => {
    const raw = location.search as Record<string, unknown>
    if (!isLegacyPeopleSearch(raw)) return
    throw redirect({ href: peopleCanonicalHref(raw, readStoredView()), replace: true })
  },
  component: PeopleRoute,
})

function PeopleRoute() {
  const { bootstrap, api } = Route.useRouteContext()
  const search = Route.useSearch()
  const view = resolvePeopleView(search, undefined)
  useEffect(() => writeStoredView(view), [view])
  const email = bootstrap.user.email
  const isAdmin = Boolean(bootstrap.user.is_admin)
  const chart = usePeopleChartPage({ search, email, isAdmin })
  const list = usePeopleListPage({ search, email, isAdmin, enabled: view === 'list' })
  const units = usePeopleUnitsPage({ api, search, enabled: view === 'units' })
  if (view === 'units') return <ListPanePage {...units} />
  if (view === 'chart') return <IndexPage {...chart} sections={chart.sections} />
  return <IndexPage {...list} search={list.search} />
}
