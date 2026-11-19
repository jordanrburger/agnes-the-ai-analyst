import { createFileRoute, redirect } from '@tanstack/react-router'
import { peopleHref, parsePeopleSearch } from '../../features/people/peopleView'

export const Route = createFileRoute('/people/units')({
  beforeLoad: ({ location }) => {
    const raw = location.search as Record<string, unknown>
    const search = parsePeopleSearch({ ...raw, find: raw.find ?? raw.q, q: undefined })
    throw redirect({ href: peopleHref(search, 'units'), replace: true })
  },
})
