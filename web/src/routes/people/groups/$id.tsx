import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { IndexPage } from '../../../patterns'
import { useGroupPage } from '../../../features/people/useGroupPage'
import { groupHref } from '../../../features/people/model'
import { useValidatedSearch } from '../../../useValidatedSearch'

type GroupSearch = { q?: string }

export const Route = createFileRoute('/people/groups/$id')({
  validateSearch: (raw: Record<string, unknown>): GroupSearch =>
    typeof raw.q === 'string' && raw.q.trim() !== '' ? { q: raw.q } : {},
  component: GroupRoute,
})

function GroupRoute() {
  const { id } = Route.useParams()
  const { q } = useValidatedSearch(Route)
  const navigate = useNavigate()
  const page = useGroupPage({
    id,
    q: q ?? '',
    onSearch: (next) =>
      void navigate({
        href: next ? `${groupHref(id)}?q=${encodeURIComponent(next)}` : groupHref(id),
        replace: true,
        resetScroll: false,
      }),
  })
  return <IndexPage {...page} search={page.search} />
}
