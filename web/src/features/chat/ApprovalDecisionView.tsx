import {
  ToolCallApproval,
  type ToolCallApprovalAction,
  type ToolCallApprovalNoticeItem,
} from '@keboola/design'
import { Hand } from '@keboola/design/icons'
import { ChatCardEyebrow, CodeBlock, FactList } from '../../patterns'
import { ApprovalPreviewBody } from './ApprovalPreviewBody'
import { AnswerMarkdown } from './AnswerMarkdown'
import { APPROVAL_RECORD, approvalView } from './approvalView'
import { DetailsToggle } from './DetailsToggle'
import type { ApprovalCard, ApprovalChoice, ApprovalDecision } from './model'
import { QuickApprovalFrame } from './QuickApprovalFrame'
import { QuickPlanCard } from './QuickPlanCard'

type Status = Parameters<typeof ToolCallApproval>[0]['status']

const STATUS: Readonly<Record<ApprovalDecision, Status>> = {
  allow: 'approved',
  allow_session: 'approved',
  deny: 'rejected',
  timeout: 'cancelled',
  cancelled: 'cancelled',
  unattended: 'unattended',
}

const SESSION_LABEL = 'Allow for this chat'

const PENDING: Readonly<Record<ApprovalChoice, ToolCallApprovalAction>> = {
  allow: 'approve',
  allow_session: 'extra',
  deny: 'reject',
}

const notices = (
  warnings: readonly string[],
  refusal: string | undefined,
  meaning?: { text: string; caution: boolean },
): ToolCallApprovalNoticeItem[] => [
  ...(refusal
    ? [{ tone: 'destructive', content: refusal } satisfies ToolCallApprovalNoticeItem]
    : []),
  ...(meaning
    ? [
        {
          tone: meaning.caution ? 'warning' : 'info',
          content: meaning.text,
        } satisfies ToolCallApprovalNoticeItem,
      ]
    : []),
  ...warnings.map((content): ToolCallApprovalNoticeItem => ({ tone: 'warning', content })),
]

export const ApprovalDecisionView = ({
  card,
  brand,
  quick = false,
  onDecide,
}: {
  card: ApprovalCard
  brand: string
  quick?: boolean
  onDecide: (decision: ApprovalChoice, change?: string) => void
}) => {
  const view = approvalView(card, brand)
  if (card.decision) {
    return (
      <ToolCallApproval
        status={STATUS[card.decision]}
        statusLabel={APPROVAL_RECORD[card.decision]}
        density="record"
        title={view.question.replace(/\?$/, '')}
      />
    )
  }
  if (quick && view.plan) {
    return (
      <QuickPlanCard
        title={view.question}
        plan={view.plan}
        sending={card.sending}
        onDecide={onDecide}
      />
    )
  }
  const sessionOffered = quick && card.sessionAllowed === true && !view.danger
  const sessionLabel = sessionOffered ? SESSION_LABEL : undefined
  const pending = (
    <ToolCallApproval
      status="pending"
      eyebrow={
        <ChatCardEyebrow icon={<Hand aria-hidden />}>{`${brand} needs your OK`}</ChatCardEyebrow>
      }
      title={view.question}
      notices={notices(view.warnings, view.refusal, view.meaning)}
      approveLabel={view.allowLabel}
      rejectLabel={view.denyLabel}
      approveVariant={view.danger ? 'danger' : 'primary'}
      pendingAction={card.sending ? PENDING[card.submitted ?? 'allow'] : null}
      extraAction={
        sessionOffered
          ? { label: SESSION_LABEL, onClick: () => onDecide('allow_session') }
          : undefined
      }
      onApprove={() => onDecide('allow')}
      onReject={() => onDecide('deny')}
    >
      {view.plan && <AnswerMarkdown text={view.plan} streaming={false} />}
      {view.preview && <ApprovalPreviewBody preview={view.preview} />}
      {view.facts.length > 0 && <FactList label="Arguments" facts={view.facts} />}
      {view.code && <CodeBlock label="Command" code={view.code} wrap />}
      {view.details && (
        <DetailsToggle label="Details">
          <CodeBlock label="Command" code={view.details} wrap />
        </DetailsToggle>
      )}
    </ToolCallApproval>
  )
  return quick ? (
    <QuickApprovalFrame
      allowLabel={view.allowLabel}
      sessionLabel={sessionLabel}
      denyLabel={view.denyLabel}
      sending={card.sending}
      onDecide={onDecide}
      onChangeRequest={(change) => onDecide('deny', change)}
    >
      {pending}
    </QuickApprovalFrame>
  ) : (
    pending
  )
}
