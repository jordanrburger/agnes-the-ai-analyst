import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell } from '../../patterns'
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
  }
}

export const Route = createFileRoute('/agents/build')({
  validateSearch,
  remountDeps: ({ search }) => search.open ?? (search.template ? `t:${search.template}` : 'new'),
  component: AgentBuildPage,
})

function AgentBuildPage() {
  const search = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const shell = useAgentBuilderShell(api, search, bootstrap.user.is_admin)
  return <BuilderShell {...shell} />
}
