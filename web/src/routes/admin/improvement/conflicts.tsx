import { createFileRoute, redirect } from '@tanstack/react-router'
import { CONFLICT_FILTER } from '../../../features/improvement/paths'
import { listSearch, type ListSearch } from '../../../patterns/listState'

function validateSearch(raw: Record<string, unknown>): { view?: 'settled' } & ListSearch {
  return { ...listSearch(raw), ...(raw.view === 'settled' ? { view: 'settled' as const } : {}) }
}

export const Route = createFileRoute('/admin/improvement/conflicts')({
  validateSearch,
  beforeLoad: ({ search: routed }) => {
    const search = validateSearch(routed)
    throw redirect({
      to: '/admin/improvement',
      search: {
        ...(search.view === 'settled' ? { view: 'applied' as const } : {}),
        ...(search.q ? { q: search.q } : {}),
        f: { ...search.f, ...CONFLICT_FILTER },
      },
      replace: true,
    })
  },
})
