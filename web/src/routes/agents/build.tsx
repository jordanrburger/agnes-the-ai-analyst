import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell, DetailPage } from '../../patterns'
import type { BuilderSearch } from '../../features/agent-builder/useAgentBuilder'
import { useAgentBuilderShell } from '../../features/agent-builder/useAgentBuilderShell'

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim() ? value.trim() : undefined

function validateSearch(raw: Record<string, unknown>): BuilderSearch {
  return {
    open: text(raw.open),
    new: raw.new === true || raw.new === '1' || raw.new === 1 ? true : undefined,
    template: text(raw.template),
    section: text(raw.section),
    focus: text(raw.focus),
    tool: text(raw.tool),
    schedule: text(raw.schedule),
    newSchedule:
      raw.new_schedule === true || raw.new_schedule === '1' || raw.new_schedule === 1
        ? true
        : undefined,
    tab: raw.tab === 'preview' ? 'preview' : undefined,
  }
}

export const Route = createFileRoute('/agents/build')({
  validateSearch,
  component: AgentBuildPage,
})

function AgentBuildPage() {
  const search = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const { shell, about } = useAgentBuilderShell(api, search, bootstrap.user.is_admin)
  if (about) return <DetailPage {...about} />
  return <BuilderShell {...shell} />
}
