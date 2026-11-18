import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { workflowsApi } from '../../features/workflows/api'
import { useConsentRequest } from '../../features/workflows/ConsentRequest'
import { CONSENT_REQUEST_KEY } from '../../features/workflows/keys'
import type { WorkflowConsentRequest } from '../../features/workflows/types'
import { DetailPage, StateView } from '../../patterns'

export const Route = createFileRoute('/workflow-consents/$artifact_id')({
  component: WorkflowConsentRoute,
})

function WorkflowConsentRoute() {
  const { artifact_id: id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => workflowsApi(api), [api])
  const query = useQuery({
    queryKey: CONSENT_REQUEST_KEY(id),
    queryFn: () => client.consentRequest(id),
    retry: false,
  })
  const request = useConsentRequest(api, id)

  useEffect(() => {
    document.title = `Lend to a workflow — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<WorkflowConsentRequest>
      query={query}
      header={(shown) => ({
        eyebrow: 'Lend to a workflow',
        title: shown.workflow_title?.trim() || 'A workflow',
        facts: [
          {
            label: 'Owner',
            value: shown.owner_name?.trim() || shown.owner_email || 'Unknown person',
          },
        ],
      })}
      notes={request.notes}
      sections={request.sections}
      loading="Loading what the workflow asks…"
      notFound={
        <StateView
          state="not_found"
          message="This workflow does not exist or asks you for nothing."
        />
      }
    >
      {request.dialogs}
    </DetailPage>
  )
}
