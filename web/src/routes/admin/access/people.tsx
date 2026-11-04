import { createFileRoute } from '@tanstack/react-router'
import { sectionTabsFor } from '../../../bootstrap'
import { SectionTabs } from '../../../patterns'
import { AccessByPerson } from '../../../features/admin-access/AccessByPerson'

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
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  return (
    <AccessByPerson
      api={api}
      selfId={bootstrap.user.id ?? ''}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/access/people')} />}
      open={search.person}
      term={search.q ?? ''}
      onSearch={(next, push) =>
        void navigate({
          search: (prev) => validateSearch({ ...prev, ...next }),
          replace: !push,
          resetScroll: false,
        })
      }
    />
  )
}
