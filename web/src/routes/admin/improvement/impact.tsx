import { createFileRoute, redirect } from '@tanstack/react-router'
import { windowSearch } from '../../../features/improvement/loop-columns'
import { HELPING_ANCHOR } from '../../../features/improvement/paths'

function validateSearch(raw: Record<string, unknown>): { days?: number; q?: string } {
  return {
    ...windowSearch(raw),
    ...(typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}),
  }
}

export const Route = createFileRoute('/admin/improvement/impact')({
  validateSearch,
  beforeLoad: ({ search: routed }) => {
    const search = validateSearch(routed)
    throw redirect({
      to: '/admin/improvement/health',
      search: {
        ...(search.days ? { days: search.days } : {}),
        ...(search.q ? { q: search.q } : {}),
      },
      hash: HELPING_ANCHOR,
      replace: true,
    })
  },
})
