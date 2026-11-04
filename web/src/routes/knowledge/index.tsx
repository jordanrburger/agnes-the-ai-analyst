import { createFileRoute } from '@tanstack/react-router'
import { KnowledgeHome } from '../../features/knowledge/KnowledgeHome'

export const Route = createFileRoute('/knowledge/')({
  component: KnowledgeIndexRoute,
})

function KnowledgeIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  return <KnowledgeHome api={api} bootstrap={bootstrap} />
}
