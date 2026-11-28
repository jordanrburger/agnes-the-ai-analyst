import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CollapsibleList,
  LoadFailed,
  Note,
  StateView,
  type CollapsibleListItem,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { workflowsApi } from './api'
import { ApprovalConfirm, ApprovalDetail } from './ApprovalDecision'
import { approvalTitle } from './approvalModel'
import { APPROVALS_CAP, APPROVALS_KEY, RUNS_KEY } from './keys'
import { stepTitles } from './present'
import type { Definition, WorkflowShow } from './types'
import { useApprovalDecision } from './useApprovalDecision'
import { workflowError } from './errors'

export function ApprovalsTab({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const id = show.artifact_id
  const decision = useApprovalDecision(api, [APPROVALS_KEY(id), RUNS_KEY(id)])
  const query = useQuery({
    queryKey: APPROVALS_KEY(id),
    queryFn: () => client.approvals(id),
    retry: false,
  })

  if (query.isPending) return <StateView state="loading" message="Loading approvals…" />
  if (query.isError)
    return <LoadFailed what="the approvals" query={query} reason={workflowError(query.error)} />

  const mine = query.data
  const titles = stepTitles(show.version?.definition as Definition | null | undefined)
  const items: CollapsibleListItem[] = mine.map((approval, index) => ({
    id: approval.id,
    summary: approvalTitle(approval.step, approval.contract, titles),
    detail: <ApprovalDetail approval={approval} onDecide={decision.choose} titles={titles} />,
    defaultOpen: index === 0,
  }))

  return (
    <SectionCard
      id="workflow-approvals"
      title="Actions to approve"
      description="Actions of this workflow that wait for your answer."
    >
      {items.length >= APPROVALS_CAP && (
        <Note tone="neutral" heading={`Showing the first ${APPROVALS_CAP}`}>
          More actions wait than fit here. Answer these and the rest appear.
        </Note>
      )}
      {items.length === 0 ? (
        <StateView state="empty" message="Nothing of this workflow waits for you." />
      ) : (
        <CollapsibleList label="Approvals waiting" items={items} initialCount={50} />
      )}
      <ApprovalConfirm decision={decision} open />
    </SectionCard>
  )
}
