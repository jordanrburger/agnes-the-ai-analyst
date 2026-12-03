import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { workflowsApi } from '../../features/workflows/api'
import {
  ActionName,
  ApprovalConfirm,
  ApprovalDetail,
} from '../../features/workflows/ApprovalDecision'
import { APPROVAL_KEY } from '../../features/workflows/keys'
import { humanize } from '../../features/workflows/present'
import type { WorkflowApprovalDetail } from '../../features/workflows/types'
import { useApprovalDecision } from '../../features/workflows/useApprovalDecision'
import { AppLink, DetailPage, LoadFailed, Note, StateView } from '../../patterns'

export const Route = createFileRoute('/workflow-approvals/$approval_id')({
  component: WorkflowApprovalRoute,
})

function Closed({ approval }: { approval: WorkflowApprovalDetail }) {
  if (approval.state === 'approved') {
    return (
      <Note tone="neutral" heading="Approved">
        The workflow sends it when its run continues.
      </Note>
    )
  }
  if (approval.state === 'consumed') {
    return (
      <Note tone="neutral" heading="Approved">
        The workflow used your approval.
      </Note>
    )
  }
  if (approval.state === 'denied' || approval.state === 'rejected') {
    return (
      <Note tone="neutral" heading="Rejected">
        {approval.decision_reason
          ? `${approval.decision_reason.trim()}${/[.!?…]$/.test(approval.decision_reason.trim()) ? '' : '.'} It was not sent.`
          : 'It was not sent.'}
      </Note>
    )
  }
  if (approval.state === 'escalated') {
    return (
      <Note tone="neutral" heading="Handed to a person">
        A person decides instead of the approving agent. Nothing is sent until they approve.
      </Note>
    )
  }
  if (approval.state === 'expired') {
    return (
      <Note tone="warn" heading="This approval expired">
        Nobody answered in time, so the action was not sent. Ask the workflow's owner to run it
        again if it is still needed.
      </Note>
    )
  }
  return (
    <Note tone="warn" heading="This approval was cancelled">
      The run was cancelled or the workflow was handed to a new owner before it was answered.
      Nothing more is needed from you.
    </Note>
  )
}

function WorkflowApprovalRoute() {
  const { approval_id: id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => workflowsApi(api), [api])
  const query = useQuery({
    queryKey: APPROVAL_KEY(id),
    queryFn: () => client.approval(id),
    retry: false,
  })
  const decision = useApprovalDecision(api, [APPROVAL_KEY(id)])
  const { cancel } = decision

  useEffect(() => cancel(), [id, cancel])

  useEffect(() => {
    document.title = `Workflow approval — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<WorkflowApprovalDetail>
      query={query}
      header={(approval) => ({
        eyebrow: 'Workflow approval',
        title: approval.step_title
          ? `Approve ${approval.step_title}`
          : approval.workflow_title?.trim() || 'Workflow approval',
        subtitle: approval.step_title ? approval.workflow_title?.trim() || undefined : undefined,
        facts: [
          {
            label: 'Step',
            value: approval.step ? (
              <span title={approval.step}>{approval.step_title ?? humanize(approval.step)}</span>
            ) : (
              '—'
            ),
          },
          { label: 'Action', value: <ActionName contract={approval.contract} /> },
        ],
      })}
      sections={(approval) => [
        {
          id: 'decision',
          title: 'Your decision',
          body:
            approval.state === 'pending' ? (
              <>
                <ApprovalDetail approval={approval} onDecide={decision.choose} showAction={false} />
                <ApprovalConfirm
                  decision={decision}
                  open={
                    approval.state === 'pending' && decision.choice?.approval.id === approval.id
                  }
                />
              </>
            ) : (
              <Closed approval={approval} />
            ),
          footer: approval.workflow_url ? (
            <AppLink href={approval.workflow_url}>
              {approval.workflow_url.includes('tab=runs') ? 'Open the run' : 'Open the workflow'}
            </AppLink>
          ) : undefined,
        },
      ]}
      loading="Loading approval…"
      failed={<LoadFailed what="this approval" query={query} />}
      notFound={
        <StateView
          state="not_found"
          message="This approval does not exist or was not asked of you."
        />
      }
    />
  )
}
