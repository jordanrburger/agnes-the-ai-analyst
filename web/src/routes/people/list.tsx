import { createFileRoute, redirect } from '@tanstack/react-router'
import { peopleHref, parsePeopleSearch } from '../../features/people/peopleView'

export const Route = createFileRoute('/people/list')({
  beforeLoad: ({ location }) => {
    const search = parsePeopleSearch(location.search as Record<string, unknown>)
    throw redirect({ href: peopleHref(search, 'list'), replace: true })
  },
})
