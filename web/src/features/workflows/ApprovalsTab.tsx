import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CodeBlock,
  CollapsibleList,
  ConfirmAction,
  FactList,
  Note,
  StateView,
  Timestamp,
  type CollapsibleListItem,
  type Fact,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { APPROVALS_CAP, APPROVALS_KEY, RUNS_KEY } from './keys'
import type { WorkflowApproval, WorkflowShow } from './types'

type Choice = { approval: WorkflowApproval; decision: 'approve' | 'reject' }

function asText(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

function ApprovalDetail({
  approval,
  onDecide,
}: {
  approval: WorkflowApproval
  onDecide: (choice: Choice) => void
}) {
  const content = approval.content
  const facts: Fact[] = [
    { label: 'Action', value: approval.contract ?? '—' },
    { label: 'Waits since', value: <Timestamp value={approval.created_at} /> },
    { label: 'Expires', value: <Timestamp value={approval.expires_at} /> },
    ...(approval.owner_routed ? [{ label: 'Asked of', value: 'The owner' }] : []),
    ...(content
      ? [
          {
            label: 'Where it goes',
            value: <CodeBlock code={asText(content.destination)} label="Where it goes" />,
          },
          {
            label: 'Exactly what is sent',
            value: <CodeBlock code={asText(content.payload)} label="Exactly what is sent" />,
          },
        ]
      : []),
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList facts={facts} layout="properties" label="About this approval" />
      {!content && (
        <Note tone="warn" heading="The content cannot be shown">
          What would be sent could not be checked against this approval, so it cannot be approved
          here. You can still reject it.
        </Note>
      )}
      <div className="tw:flex tw:gap-2">
        {content && (
          <Button
            type="button"
            variant="primary"
            size="small"
            onClick={() => onDecide({ approval, decision: 'approve' })}
          >
            Approve
          </Button>
        )}
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() => onDecide({ approval, decision: 'reject' })}
        >
          Reject
        </Button>
      </div>
    </div>
  )
}

export function ApprovalsTab({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const [choice, setChoice] = useState<Choice | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const [reason, setReason] = useState('')
  const query = useQuery({
    queryKey: APPROVALS_KEY(id),
    queryFn: () => client.approvals(id),
    retry: false,
  })
  const decide = useMutation({
    mutationFn: (picked: Choice) =>
      client.decideApproval(
        picked.approval.id,
        picked.decision,
        picked.approval.payload_hash,
        picked.decision === 'reject' ? reason.trim() : undefined,
      ),
    onSuccess: async (_result, picked) => {
      setChoice(null)
      setProblem(undefined)
      setReason('')
      toast.success(picked.decision === 'approve' ? 'Approved' : 'Rejected')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: APPROVALS_KEY(id) }),
        queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) }),
      ])
    },
    onError: async (error: unknown) => {
      setProblem(workflowError(error))
      await queryClient.invalidateQueries({ queryKey: APPROVALS_KEY(id) })
    },
  })

  if (query.isPending) return <StateView state="loading" message="Loading approvals…" />
  if (query.isError) return <StateView state="failed" message={workflowError(query.error)} />

  const mine = query.data
  const items: CollapsibleListItem[] = mine.map((approval) => ({
    id: approval.id,
    summary: (
      <>
        {approval.step ?? approval.contract ?? 'An action'}
        {approval.contract && approval.step ? ` · ${approval.contract}` : ''}
      </>
    ),
    detail: <ApprovalDetail approval={approval} onDecide={setChoice} />,
    defaultOpen: true,
  }))
  const approving = choice?.decision === 'approve'
  const reasonRequired = !approving && choice?.approval.reason_required === true

  return (
    <SectionCard
      id="workflow-approvals"
      title="Actions to approve"
      description="Actions of this workflow that wait for your answer. Approving sends exactly what is shown."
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
      <ConfirmAction
        open={choice !== null}
        title={approving ? 'Approve this action?' : 'Reject this action?'}
        body={
          approving
            ? 'It will be sent exactly as shown. Nothing else is covered by this approval.'
            : reasonRequired
              ? 'It will not be sent. The workflow goes back to the start of its rework block and uses your reason.'
              : 'It will not be sent and the run stops.'
        }
        confirmLabel={approving ? 'Approve' : 'Reject'}
        busyLabel={approving ? 'Approving…' : 'Rejecting…'}
        tone={approving ? 'primary' : 'danger'}
        busy={decide.isPending}
        confirmDisabled={reasonRequired && reason.trim() === ''}
        error={problem}
        onCancel={() => {
          setChoice(null)
          setProblem(undefined)
          setReason('')
        }}
        onConfirm={() => choice && decide.mutate(choice)}
      >
        {!approving && (
          <FormGroup>
            <Label htmlFor="workflow-approval-reason">
              {reasonRequired ? 'Why? (required)' : 'Why? (optional)'}
            </Label>
            <Textarea
              id="workflow-approval-reason"
              value={reason}
              onValueChange={setReason}
              maxLength={2000}
              disabled={decide.isPending}
            />
          </FormGroup>
        )}
      </ConfirmAction>
    </SectionCard>
  )
}
