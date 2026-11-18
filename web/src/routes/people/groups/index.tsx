import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { IndexPage } from '../../../patterns'
import { useGroupsPage } from '../../../features/people/useGroupsPage'
import { GROUPS_PATH } from '../../../features/people/model'

type GroupsSearch = { q?: string }

export const Route = createFileRoute('/people/groups/')({
  validateSearch: (raw: Record<string, unknown>): GroupsSearch =>
    typeof raw.q === 'string' && raw.q.trim() !== '' ? { q: raw.q } : {},
  component: GroupsRoute,
})

function GroupsRoute() {
  const { q } = Route.useSearch()
  const navigate = useNavigate()
  const page = useGroupsPage({
    q: q ?? '',
    onSearch: (next) =>
      void navigate({
        to: GROUPS_PATH,
        search: next ? { q: next } : {},
        replace: true,
        resetScroll: false,
      }),
  })
  return <IndexPage {...page} search={page.search} />
}
