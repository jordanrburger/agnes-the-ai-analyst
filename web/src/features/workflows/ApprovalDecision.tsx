import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { CodeBlock, ConfirmAction, FactList, Note, Timestamp, type Fact } from '../../patterns'
import { OriginLines, ORIGINS_LABEL } from './OriginLines'
import type { Choice, useApprovalDecision } from './useApprovalDecision'
import type { WorkflowApproval } from './types'

function asText(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

export function ApprovalDetail({
  approval,
  onDecide,
  showAction = true,
}: {
  approval: WorkflowApproval
  onDecide: (choice: Choice) => void
  showAction?: boolean
}) {
  const content = approval.content
  const facts: Fact[] = [
    ...(showAction ? [{ label: 'Action', value: approval.contract ?? '—' }] : []),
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
          ...(approval.origins?.length === 0
            ? []
            : [
                {
                  label: ORIGINS_LABEL,
                  value: approval.origins ? (
                    <OriginLines origins={approval.origins} />
                  ) : (
                    'could not be determined'
                  ),
                },
              ]),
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

export function ApprovalConfirm({
  decision,
  open,
}: {
  decision: ReturnType<typeof useApprovalDecision>
  open: boolean
}) {
  const { choice } = decision
  const approving = choice?.decision === 'approve'
  const reasonRequired = !approving && choice?.approval.reason_required === true
  return (
    <ConfirmAction
      open={open && choice !== null}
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
      busy={decision.busy}
      confirmDisabled={reasonRequired && decision.reason.trim() === ''}
      error={decision.problem}
      onCancel={decision.cancel}
      onConfirm={decision.confirm}
    >
      {!approving && (
        <FormGroup>
          <Label htmlFor="workflow-approval-reason">
            {reasonRequired ? 'Why? (required)' : 'Why? (optional)'}
          </Label>
          <Textarea
            id="workflow-approval-reason"
            value={decision.reason}
            onValueChange={decision.setReason}
            maxLength={2000}
            disabled={decision.busy}
          />
        </FormGroup>
      )}
    </ConfirmAction>
  )
}
