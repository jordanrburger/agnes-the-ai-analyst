import { createFileRoute, redirect } from '@tanstack/react-router'
import { BuilderShell, DetailPage } from '../../patterns'
import type { BuilderSearch } from '../../features/agent-builder/useAgentBuilder'
import { useAgentBuilderShell } from '../../features/agent-builder/useAgentBuilderShell'
import { useValidatedSearch } from '../../useValidatedSearch'
import { searchFlag } from '../../searchParams'

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim() ? value.trim() : undefined

function validateSearch(raw: Record<string, unknown>): BuilderSearch {
  return {
    open: text(raw.open),
    section: text(raw.section),
    focus: text(raw.focus),
    tool: text(raw.tool),
    schedule: text(raw.schedule),
    newSchedule: searchFlag(raw.new_schedule) ? true : undefined,
  }
}

export const Route = createFileRoute('/agents/settings')({
  validateSearch,
  beforeLoad: ({ search, context }) => {
    if (!context.bootstrap.switches?.agent_builder_retired) return
    throw redirect({
      to: '/agents',
      search: search.open
        ? { open: search.open, ...(search.schedule ? { schedule: search.schedule } : {}) }
        : {},
      replace: true,
    })
  },
  component: AgentSettingsPage,
})

function AgentSettingsPage() {
  const search = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const { shell, about } = useAgentBuilderShell(api, search, bootstrap.user.is_admin, 'settings')
  if (about) return <DetailPage {...about} />
  return <BuilderShell {...shell} />
}
