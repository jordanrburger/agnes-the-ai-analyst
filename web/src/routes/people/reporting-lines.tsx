import { createFileRoute, redirect } from '@tanstack/react-router'

export const Route = createFileRoute('/people/reporting-lines')({
  beforeLoad: ({ location }) => {
    const raw = location.search as Record<string, unknown>
    const from = typeof raw.from === 'string' && raw.from.trim() !== '' ? raw.from : undefined
    const focus = typeof raw.focus === 'string' && raw.focus.trim() !== '' ? raw.focus : undefined
    throw redirect({
      to: '/people',
      search: {
        ...(from ? { from } : {}),
        ...(focus ? { focus } : {}),
        ...(raw.show === 'agents' ? { show: 'agents' as const } : {}),
      },
      replace: true,
    })
  },
})
