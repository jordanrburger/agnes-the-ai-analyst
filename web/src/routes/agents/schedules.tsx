import { createFileRoute, redirect } from '@tanstack/react-router'

export const Route = createFileRoute('/agents/schedules')({
  beforeLoad: ({ location }) => {
    const raw = location.search as Record<string, unknown>
    const text = (key: string) =>
      typeof raw[key] === 'string' && raw[key] ? (raw[key] as string) : undefined
    const schedule = location.hash.startsWith('schedule-')
      ? decodeURIComponent(location.hash.slice(9))
      : undefined
    const attention = (text('show') ?? '')
      .split(',')
      .some((v) => v === 'attention' || v === 'failed')
    throw redirect({
      to: '/agents',
      search: {
        view: attention && !schedule ? 'needs_you' : 'scheduled',
        ...(schedule ? { schedule } : {}),
        ...(text('agent') ? { open: text('agent') } : {}),
        ...(text('q') ? { q: text('q') } : {}),
      },
      replace: true,
    })
  },
})
