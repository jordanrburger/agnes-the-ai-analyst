import { createFileRoute } from '@tanstack/react-router'
import { KnowledgeDigestsPage } from '../../features/knowledge-digests/KnowledgeDigestsPage'

export const Route = createFileRoute('/admin/knowledge-digests')({
  component: KnowledgeDigestsRoute,
})

function KnowledgeDigestsRoute() {
  const { api } = Route.useRouteContext()
  return <KnowledgeDigestsPage api={api} />
}
