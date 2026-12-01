import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell, DetailPage } from '../../patterns'
import type { BuilderSearch } from '../../features/agent-builder/useAgentBuilder'
import { useAgentBuilderShell } from '../../features/agent-builder/useAgentBuilderShell'
import { useRailHold } from '../../features/agents-list/useRailHold'
import { searchFlag } from '../../searchParams'
import { useValidatedSearch } from '../../useValidatedSearch'

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim() ? value.trim() : undefined

const flag = (value: unknown): true | undefined => (searchFlag(value) ? true : undefined)

function validateSearch(raw: Record<string, unknown>): BuilderSearch {
  return {
    open: text(raw.open),
    new: flag(raw.new),
    template: text(raw.template),
    section: text(raw.section),
    focus: text(raw.focus),
    tool: text(raw.tool),
    schedule: text(raw.schedule),
    newSchedule: flag(raw.new_schedule),
    tab: raw.tab === 'preview' ? 'preview' : undefined,
    share: flag(raw.share),
    fromTemplate: flag(raw.from_template),
  }
}

export const Route = createFileRoute('/agents/build')({
  validateSearch,
  component: AgentBuildPage,
})

function AgentBuildPage() {
  const search = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const { shell, about } = useAgentBuilderShell(api, search, bootstrap.user.is_admin)
  useRailHold(true)
  if (about) return <DetailPage {...about} />
  return <BuilderShell {...shell} />
}
