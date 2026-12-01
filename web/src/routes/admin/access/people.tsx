import { createFileRoute } from '@tanstack/react-router'
import { sectionTabsFor } from '../../../bootstrap'
import { ListPanePage, SectionTabs } from '../../../patterns'
import { useAccessByPerson } from '../../../features/admin-access/AccessByPerson'
import { ACCESS_HEADER } from '../../../features/admin-access/header'
import { useValidatedSearch } from '../../../useValidatedSearch'

type PeopleSearch = { q?: string; person?: string }

function validateSearch(raw: Record<string, unknown>): PeopleSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  return { q: text(raw.q), person: text(raw.person) }
}

export const Route = createFileRoute('/admin/access/people')({
  validateSearch,
  component: AccessPeopleRoute,
})

function AccessPeopleRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const view = useAccessByPerson({
    api,
    selfId: bootstrap.user.id ?? '',
    open: search.person,
    term: search.q ?? '',
    onSearch: (next, push) =>
      void navigate({
        search: (prev) => validateSearch({ ...prev, ...next }),
        replace: !push,
        resetScroll: false,
      }),
  })
  return (
    <ListPanePage
      header={ACCESS_HEADER}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/access/people')} />}
      list={view.list}
      pane={view.pane}
      empty={view.empty}
      paneKey={view.paneKey}
      recordOpen={view.recordOpen}
    />
  )
}
