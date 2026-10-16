import { createFileRoute } from '@tanstack/react-router'
import { useCallback } from 'react'
import { InboxPage } from '../features/notifications/InboxPage'
import { validateInboxSearch, type InboxSearch } from '../features/notifications/inboxSearch'

export const Route = createFileRoute('/inbox')({
  validateSearch: validateInboxSearch,
  component: InboxRoute,
})

function InboxRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const onSearch = useCallback(
    (next: InboxSearch, replace = false) =>
      void navigate({
        search: search.from ? { ...next, from: search.from } : next,
        replace,
        resetScroll: false,
      }),
    [navigate, search.from],
  )
  const onLeave = useCallback((href: string) => void navigate({ href }), [navigate])
  return (
    <InboxPage
      api={api}
      routes={bootstrap.routes}
      isAdmin={bootstrap.user.is_admin}
      search={search}
      onSearch={onSearch}
      onLeave={onLeave}
    />
  )
}
