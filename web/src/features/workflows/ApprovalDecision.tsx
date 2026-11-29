import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { ConfirmAction, FactList, Note, Timestamp, type Fact } from '../../patterns'
import {
  actionLabel,
  artifactLead,
  destinationNames,
  UNAVAILABLE_HEADING,
  UNAVAILABLE_NEXT,
  unavailableSentence,
} from './approvalModel'
import { approvalOriginFacts, ArtifactLeadLine, DestinationView, SentView } from './ApprovalContent'
import { ORIGINS_LABEL, ORIGINS_UNAVAILABLE, type StepTitles } from './present'
import { SectionCard } from '../../patterns/SectionCard'
import type { Choice, useApprovalDecision } from './useApprovalDecision'
import type { ApprovalAnswer, WorkflowApproval } from './types'

export function ActionName({ contract }: { contract: string | null | undefined }) {
  return <>{contract ? actionLabel(contract) : '—'}</>
}

function AskedLine({ approval, exact }: { approval: WorkflowApproval; exact: boolean }) {
  return (
    <span className="tw:text-muted-foreground tw:text-xs">
      Asked <Timestamp value={approval.created_at} /> · expires{' '}
      <Timestamp value={approval.expires_at} />
      {exact ? ' · sent exactly as shown' : ''}
    </span>
  )
}

export function ApprovalDetail({
  approval,
  onDecide,
  showAction = true,
  showButtons = true,
  buttonsFirst = false,
  titles,
}: {
  approval: WorkflowApproval
  onDecide: (choice: Choice) => void
  showAction?: boolean
  showButtons?: boolean
  buttonsFirst?: boolean
  titles?: StepTitles
}) {
  const content = approval.content
  const lead = artifactLead(approval.contract, content, approval.destination_titles)
  const facts: Fact[] = [
    ...(showAction && !lead
      ? [{ label: 'Action', value: <ActionName contract={approval.contract} /> }]
      : []),
    ...(approval.owner_routed ? [{ label: 'Asked of', value: 'The owner' }] : []),
    ...(content && !lead
      ? [
          {
            label: 'Where it goes',
            value: <DestinationView destination={content.destination} />,
          },
        ]
      : []),
  ]
  const stuck = approval.approver_unavailable ?? null
  const buttons = !stuck && showButtons && (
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
  )
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {buttonsFirst && buttons}
      {stuck && (
        <Note
          tone="warn"
          heading={UNAVAILABLE_HEADING}
          details={stuck.reason ? { summary: 'Technical details', body: stuck.reason } : undefined}
          actions={[
            { label: 'Try again', onClick: () => onDecide({ approval, decision: 'retry' }) },
            {
              label: 'Hand to a person',
              onClick: () => onDecide({ approval, decision: 'hand_to_person' }),
            },
          ]}
        >
          {`${unavailableSentence(stuck.agent_name)} ${UNAVAILABLE_NEXT}`}
        </Note>
      )}
      {lead && <ArtifactLeadLine lead={lead} />}
      {facts.length > 0 && (
        <FactList facts={facts} layout="properties" label="About this approval" />
      )}
      {content && (
        <FactList
          facts={[
            {
              label: 'What is sent',
              value: (
                <SentView
                  content={content}
                  markdownFields={approval.markdown_fields}
                  names={destinationNames(content, approval.destination_titles)}
                />
              ),
            },
          ]}
          layout="stacked"
          label="What is sent"
        />
      )}
      {content && approval.origins?.length !== 0 && (
        <SectionCard
          id={`approval-origins-${approval.id}`}
          title={ORIGINS_LABEL}
          collapsible="closed"
        >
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
      {!content && !stuck && (
        <Note tone="warn" heading="The content cannot be shown">
          What would be sent could not be checked against this approval, so it cannot be approved
          here. You can still reject it.
        </Note>
      )}
      {!buttonsFirst && buttons}
      <AskedLine approval={approval} exact={Boolean(content) && !stuck} />
    </div>
  )
}

const CONFIRM: Record<
  ApprovalAnswer,
  { title: string; body: string; confirm: string; busy: string }
> = {
  approve: {
    title: 'Approve this action?',
    body: 'It will be sent exactly as shown. Nothing else is covered by this approval.',
    confirm: 'Approve',
    busy: 'Approving…',
  },
  reject: {
    title: 'Reject this action?',
    body: 'It will not be sent and the run stops.',
    confirm: 'Reject',
    busy: 'Rejecting…',
  },
  retry: {
    title: 'Ask the approving agent again?',
    body: 'It checks the same action again. Nothing is sent unless it allows it.',
    confirm: 'Try again',
    busy: 'Asking…',
  },
  hand_to_person: {
    title: 'Hand this approval to a person?',
    body: 'A person decides instead of the approving agent: the next approval stage when it is a person’s, otherwise the workflow’s owner. Nothing is sent until that person approves.',
    confirm: 'Hand to a person',
    busy: 'Handing over…',
  },
}

export function ApprovalConfirm({
  decision,
  open,
}: {
  decision: ReturnType<typeof useApprovalDecision>
  open: boolean
}) {
  const { choice } = decision
  const answer = choice?.decision ?? 'reject'
  const rejecting = answer === 'reject'
  const reasonRequired = rejecting && choice?.approval.reason_required === true
  const copy = CONFIRM[answer]
  return (
    <ConfirmAction
      open={open && choice !== null}
      title={copy.title}
      body={
        rejecting && reasonRequired
          ? 'It will not be sent. The workflow goes back to the start of its rework block and uses your reason.'
          : copy.body
      }
      confirmLabel={copy.confirm}
      busyLabel={copy.busy}
      tone={rejecting ? 'danger' : 'primary'}
      busy={decision.busy}
      confirmDisabled={reasonRequired && decision.reason.trim() === ''}
      error={decision.problem}
      onCancel={decision.cancel}
      onConfirm={decision.confirm}
    >
      {rejecting && (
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
