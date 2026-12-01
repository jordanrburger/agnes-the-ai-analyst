import { createFileRoute, redirect } from '@tanstack/react-router'
import { builderRetiredIn } from '../../features/agents-list/retired'

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim() ? value.trim() : undefined

export const Route = createFileRoute('/agents/settings')({
  beforeLoad: ({ location, context }) => {
    if (!builderRetiredIn(context.bootstrap.switches)) {
      throw redirect({ href: `/agents/build${location.searchStr}`, replace: true })
    }
    const raw = location.search as Record<string, unknown>
    const open = text(raw.open)
    const schedule = text(raw.schedule)
    throw redirect({
      to: '/agents',
      search: open ? { open, ...(schedule ? { schedule } : {}) } : {},
      replace: true,
    })
  },
})
