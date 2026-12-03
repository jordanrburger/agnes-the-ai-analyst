import { createFileRoute } from '@tanstack/react-router'
import { useCallback } from 'react'
import { InboxPage } from '../features/notifications/InboxPage'
import { validateInboxSearch, type InboxSearch } from '../features/notifications/inboxSearch'
import { handoff } from './__root'
import { clearWhenChanged } from '../patterns/listState'
import { useValidatedSearch } from '../useValidatedSearch'

export const Route = createFileRoute('/inbox')({
  validateSearch: validateInboxSearch,
  search: { middlewares: [clearWhenChanged('item', ['people_q'])] },
  component: InboxRoute,
})

const leave = (href: string) => handoff.go(href)

function InboxRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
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
  return (
    <InboxPage
      api={api}
      routes={bootstrap.routes}
      isAdmin={bootstrap.user.is_admin}
      agentProfiles={bootstrap.flags?.guards.agent_profiles !== false}
      search={search}
      onSearch={onSearch}
      onLeave={leave}
    />
  )
}
