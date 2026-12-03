import { useEffect } from 'react'
import {
  ToolCallApproval,
  type ToolCallApprovalAction,
  type ToolCallApprovalNoticeItem,
} from '@keboola/design'
import { Hand, LayoutDashboard } from '@keboola/design/icons'
import { ChatCardEyebrow, CodeBlock, FactList } from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import {
  ApprovalPreviewDetails,
  ApprovalPreviewSummary,
  previewHasDetails,
  previewHasSummary,
} from './ApprovalPreviewBody'
import { AnswerMarkdown } from './AnswerMarkdown'
import { APPROVAL_RECORD, approvalView, type ApprovalView } from './approvalView'
import { DetailsToggle } from './DetailsToggle'
import { humanize } from '../workflows/present'
import { PLAN_COPY } from './planCopy'
import type { ApprovalCard, ApprovalChoice, ApprovalDecision } from './model'
import { QuickApprovalFrame } from './QuickApprovalFrame'
import { QuickPlanCard } from './QuickPlanCard'
import { useStopAsking } from './useChatApprovalLevel'
import { APPROVAL_LEVEL_NAMES } from '../me-profile/approvalLevelOptions'

type Status = Parameters<typeof ToolCallApproval>[0]['status']

const STATUS: Readonly<Record<ApprovalDecision, Status>> = {
  allow: 'approved',
  allow_session: 'approved',
  deny: 'rejected',
  timeout: 'cancelled',
  cancelled: 'cancelled',
  unattended: 'unattended',
  superseded: 'cancelled',
}

const SESSION_LABEL = 'Allow for this chat'
const STOP_ASKING_LABEL = `Allow and switch to ${APPROVAL_LEVEL_NAMES.except_critical}`

const QUICK_PLAN_RECORD: Partial<Record<ApprovalDecision, string>> = {
  allow: `You chose ${PLAN_COPY.approveLabel}`,
  deny: "You didn't start this plan",
}

const choiceRecord = (decision: ApprovalDecision, view: ApprovalView, quick: boolean) =>
  quick && view.plan && QUICK_PLAN_RECORD[decision]
    ? QUICK_PLAN_RECORD[decision]
    : decision === 'allow'
      ? `You chose ${view.allowLabel}`
      : decision === 'allow_session'
        ? `You chose ${SESSION_LABEL}`
        : decision === 'deny'
          ? `You chose ${view.denyLabel}`
          : APPROVAL_RECORD[decision]

const PENDING: Readonly<Record<ApprovalChoice, ToolCallApprovalAction>> = {
  allow: 'approve',
  allow_session: 'extra',
  deny: 'reject',
}

const MUTED = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

const notices = (
  warnings: readonly string[],
  refusal: string | undefined,
): ToolCallApprovalNoticeItem[] => [
  ...(refusal
    ? [{ tone: 'destructive', content: refusal } satisfies ToolCallApprovalNoticeItem]
    : []),
  ...warnings.map((content): ToolCallApprovalNoticeItem => ({ tone: 'warning', content })),
]

const shownCode = (view: ApprovalView) =>
  (view.danger || view.codeOpen || view.cut) && Boolean(view.code)

const hasDetails = (view: ApprovalView) =>
  Boolean(view.message) ||
  view.texts.length > 0 ||
  view.facts.length > 0 ||
  (Boolean(view.code) && !shownCode(view)) ||
  (view.preview !== null && previewHasDetails(view.preview))

const hasSummary = (view: ApprovalView) => view.preview !== null && previewHasSummary(view.preview)

const hasBody = (view: ApprovalView) =>
  Boolean(view.consequence) ||
  Boolean(view.plan) ||
  hasSummary(view) ||
  shownCode(view) ||
  hasDetails(view)

const ApprovalBody = ({ view }: { view: ApprovalView }) => {
  const summary = hasSummary(view)
  const details = hasDetails(view)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {view.consequence && <p className={MUTED}>{view.consequence}</p>}
      {view.plan && <AnswerMarkdown text={view.plan} streaming={false} />}
      {summary && view.preview && <ApprovalPreviewSummary preview={view.preview} />}
      {shownCode(view) && <CodeBlock label="Command" code={view.code} wrap />}
      {details && (
        <DetailsToggle label={view.detailsLabel}>
          {view.message && (
            <p
              className="tw:m-0 tw:whitespace-pre-wrap tw:break-words tw:rounded-md tw:bg-muted tw:p-3 tw:text-sm"
              style={{ maxHeight: 160, overflowY: 'auto' }}
            >
              {view.message}
            </p>
          )}
          {view.preview && <ApprovalPreviewDetails preview={view.preview} />}
          {view.texts.map(([name, text]) => (
            <div key={name} className="tw:flex tw:flex-col tw:gap-1">
              <span className="tw:text-sm tw:font-medium">{humanize(name)}</span>
              <div className="tw:max-h-64 tw:overflow-y-auto tw:rounded-md tw:bg-muted tw:p-3 tw:text-sm">
                <ProseInline source={text} fill />
              </div>
            </div>
          ))}
          {view.facts.length > 0 && <FactList label="Details" facts={view.facts} />}
          {view.code && !shownCode(view) && <CodeBlock label="Command" code={view.code} wrap />}
          {view.exact && (
            <DetailsToggle label="Show the exact call">
              <CodeBlock label="Exact call" code={view.exact} wrap />
            </DetailsToggle>
          )}
        </DetailsToggle>
      )}
    </div>
  )
}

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
  const stopAsking = useStopAsking()
  const { settle } = stopAsking
  useEffect(() => {
    if (card.decision) settle(card.requestId, card.decision)
  }, [card.decision, card.requestId, settle])
  if (card.decision) {
    const record = (
      <ToolCallApproval
        status={STATUS[card.decision]}
        statusLabel={choiceRecord(card.decision, view, quick)}
        density="record"
        title={view.question.replace(/\?$/, '')}
      />
    )
    if (!view.plan) return record
    return (
      <div className="tw:flex tw:flex-col tw:gap-1">
        {record}
        <DetailsToggle label="Show the plan">
          <AnswerMarkdown text={view.plan} streaming={false} />
        </DetailsToggle>
      </div>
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
  const sessionOffered = quick && card.sessionAllowed === true && !view.danger && !view.cut
  const sessionLabel = sessionOffered ? SESSION_LABEL : undefined
  const stopOffered =
    !sessionOffered && stopAsking.offered && !card.alwaysAsks && !view.plan && !view.cut
  const pending = (
    <ToolCallApproval
      status="pending"
      eyebrow={
        view.preview?.appLabel ? (
          <ChatCardEyebrow icon={<LayoutDashboard aria-hidden />}>
            {`${brand} · runs in ${view.preview.appLabel} as you`}
          </ChatCardEyebrow>
        ) : (
          <ChatCardEyebrow icon={<Hand aria-hidden />}>{`${brand} needs your OK`}</ChatCardEyebrow>
        )
      }
      title={view.question}
      notices={notices(view.warnings, view.refusal)}
      approveLabel={view.allowLabel}
      rejectLabel={view.denyLabel}
      approveVariant={view.danger ? 'danger' : 'primary'}
      pendingAction={card.sending ? PENDING[card.submitted ?? 'allow'] : null}
      extraAction={
        sessionOffered
          ? { label: SESSION_LABEL, onClick: () => onDecide('allow_session') }
          : stopOffered
            ? {
                label: STOP_ASKING_LABEL,
                onClick: () => {
                  stopAsking.request(card.requestId)
                  onDecide('allow')
                },
              }
            : undefined
      }
      onApprove={() => onDecide('allow')}
      onReject={() => onDecide('deny')}
    >
      {hasBody(view) ? <ApprovalBody view={view} /> : null}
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
