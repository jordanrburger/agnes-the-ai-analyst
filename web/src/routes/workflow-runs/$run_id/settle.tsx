import { createFileRoute } from '@tanstack/react-router'
import { useSettleRun } from '../../../features/workflows/SettleRun'
import { DetailPage, StateView } from '../../../patterns'

export const Route = createFileRoute('/workflow-runs/$run_id/settle')({
  component: SettleRoute,
})

function SettleRoute() {
  const { run_id: runId } = Route.useParams()
  const { api } = Route.useRouteContext()
  const settle = useSettleRun(api, runId)
  return (
    <DetailPage
      query={settle.query}
      header={settle.header}
      notes={settle.notes}
      sections={settle.sections}
      loading="Loading…"
      failed={settle.failed}
      notFound={
        <StateView state="not_found" message="This run does not exist or is not shared with you." />
      }
    >
      {settle.dialog}
    </DetailPage>
  )
}
