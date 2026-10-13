import { CircleCheck, CircleX } from '@keboola/design/icons'
import type { ApprovalDecision } from './events'

const PREFIX: Record<ApprovalDecision, string> = {
  allow: 'You allowed',
  deny: 'You declined',
  timeout: 'No answer in time',
  cancelled: 'Not answered',
  unattended: 'Nobody could answer',
}

export function ApprovalRecord({
  question,
  decision,
}: {
  question: string
  decision: ApprovalDecision
}) {
  const allowed = decision === 'allow'
  const Icon = allowed ? CircleCheck : CircleX
  return (
    <p className={`approval-record${allowed ? ' approval-record--allowed' : ''}`}>
      <Icon className="approval-record__icon" aria-hidden />
      <span>
        {PREFIX[decision]}: {question.replace(/\?$/, '')}
      </span>
    </p>
  )
}
