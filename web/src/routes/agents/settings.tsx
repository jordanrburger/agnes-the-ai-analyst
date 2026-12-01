import { createFileRoute, redirect } from '@tanstack/react-router'
import { PANEL_SECTIONS } from '../../features/agent-builder/sectionLink'
import { BuilderShell, DetailPage } from '../../patterns'
import type { BuilderSearch } from '../../features/agent-builder/useAgentBuilder'
import { useAgentBuilderShell } from '../../features/agent-builder/useAgentBuilderShell'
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
  beforeLoad: ({ search }) => {
    if (search.open && search.section && PANEL_SECTIONS.includes(search.section))
      throw redirect({
        to: '/agents',
        search: { open: search.open, ...(search.schedule ? { schedule: search.schedule } : {}) },
        replace: true,
      })
  },
  component: AgentSettingsPage,
})

function AgentSettingsPage() {
  const search = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const { shell, about } = useAgentBuilderShell(api, search, bootstrap.user.is_admin, 'settings')
  if (about) return <DetailPage {...about} />
  return <BuilderShell {...shell} />
}
