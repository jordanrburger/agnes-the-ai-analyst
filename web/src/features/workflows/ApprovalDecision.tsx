import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { ConfirmAction, FactList, Note, Timestamp, type Fact } from '../../patterns'
import { actionLabel } from './approvalModel'
import { approvalOriginFacts, DestinationView, SentView } from './ApprovalContent'
import { ORIGINS_LABEL, ORIGINS_UNAVAILABLE, type StepTitles } from './present'
import { SectionCard } from '../../patterns/SectionCard'
import type { Choice, useApprovalDecision } from './useApprovalDecision'
import type { WorkflowApproval } from './types'

export function ActionName({ contract }: { contract: string | null | undefined }) {
  if (!contract) return <>—</>
  const label = actionLabel(contract)
  return (
    <>
      {label}
      {label !== contract && (
        <>
          <br />
          <code>{contract}</code>
        </>
      )}
    </>
  )
}

export function ApprovalDetail({
  approval,
  onDecide,
  showAction = true,
  titles,
}: {
  approval: WorkflowApproval
  onDecide: (choice: Choice) => void
  showAction?: boolean
  titles?: StepTitles
}) {
  const content = approval.content
  const facts: Fact[] = [
    ...(showAction
      ? [{ label: 'Action', value: <ActionName contract={approval.contract} /> }]
      : []),
    { label: 'Waits since', value: <Timestamp value={approval.created_at} /> },
    { label: 'Expires', value: <Timestamp value={approval.expires_at} /> },
    ...(approval.owner_routed ? [{ label: 'Asked of', value: 'The owner' }] : []),
    ...(content
      ? [
          {
            label: 'Where it goes',
            value: <DestinationView destination={content.destination} />,
          },
          {
            label: 'Exactly what is sent',
            value: <SentView content={content} />,
          },
        ]
      : []),
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <FactList facts={facts} layout="properties" label="About this approval" />
      {content && approval.origins?.length !== 0 && (
        <SectionCard id={`approval-origins-${approval.id}`} title={ORIGINS_LABEL}>
          <FactList
            facts={
              approval.origins
                ? approvalOriginFacts(approval.origins, titles)
                : [{ label: 'All fields', value: ORIGINS_UNAVAILABLE }]
            }
            layout="properties"
            label={ORIGINS_LABEL}
          />
        </SectionCard>
      )}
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
