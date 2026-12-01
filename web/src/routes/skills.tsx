import { createFileRoute } from '@tanstack/react-router'
import { BuilderShell } from '../patterns'
import { isBuilderType, type BuilderType } from '../features/skill-builder/types'
import { useSkillBuilderPage } from '../features/skill-builder/useSkillBuilderPage'
import { useValidatedSearch } from '../useValidatedSearch'

export interface SkillsSearch {
  type?: BuilderType
  edit?: string
}

function validateSearch(raw: Record<string, unknown>): SkillsSearch {
  const edit = typeof raw.edit === 'string' && raw.edit.trim() ? raw.edit.trim() : undefined
  return { ...(isBuilderType(raw.type) ? { type: raw.type } : {}), ...(edit ? { edit } : {}) }
}

export const Route = createFileRoute('/skills')({
  validateSearch,
  remountDeps: ({ search }) => `${search.type ?? ''}|${search.edit ?? ''}`,
  component: SkillsPage,
})

function SkillsPage() {
  const search = useValidatedSearch(Route)
  const { api, bootstrap } = Route.useRouteContext()
  const shell = useSkillBuilderPage(api, bootstrap, search)
  return <BuilderShell {...shell} />
}
