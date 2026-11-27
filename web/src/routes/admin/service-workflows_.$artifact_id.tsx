import { createFileRoute } from '@tanstack/react-router'
import { useWorkflowPage } from '../../features/workflows/useWorkflowPage'
import type { WorkflowShow } from '../../features/workflows/types'
import { DetailPage } from '../../patterns'

export const Route = createFileRoute('/admin/service-workflows_/$artifact_id')({
  component: ServiceWorkflowRoute,
})

function ServiceWorkflowRoute() {
  const { artifact_id: id } = Route.useParams()
  const page = useWorkflowPage(id, true)
  return <DetailPage<WorkflowShow> {...page.props}>{page.body}</DetailPage>
}
