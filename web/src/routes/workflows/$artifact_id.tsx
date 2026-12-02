import { createFileRoute } from '@tanstack/react-router'
import { useWorkflowPage } from '../../features/workflows/useWorkflowPage'
import type { WorkflowShow } from '../../features/workflows/types'
import { DetailPage } from '../../patterns'

export const Route = createFileRoute('/workflows/$artifact_id')({
  component: WorkflowRoute,
})

function WorkflowRoute() {
  const { artifact_id: id } = Route.useParams()
  const page = useWorkflowPage(id, false)
  return <DetailPage<WorkflowShow> {...page.props}>{page.body}</DetailPage>
}
