import { createFileRoute, redirect } from '@tanstack/react-router'
import { peopleHref, parsePeopleSearch } from '../../features/people/peopleView'

export const Route = createFileRoute('/people/reporting-lines')({
  beforeLoad: ({ location }) => {
    const search = parsePeopleSearch(location.search as Record<string, unknown>)
    throw redirect({ href: peopleHref(search, 'chart'), replace: true })
  },
})
