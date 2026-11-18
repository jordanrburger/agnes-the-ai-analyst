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

function ownerOf(shown: WorkflowConsentRequest): string {
  const name = shown.owner_name?.trim()
  if (name && shown.owner_email) return `${name} (${shown.owner_email})`
  return name || shown.owner_email || 'its owner'
}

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
        subtitle: `Asked by ${ownerOf(shown)}, who owns this workflow. You need no access to the workflow to lend or withdraw.`,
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
