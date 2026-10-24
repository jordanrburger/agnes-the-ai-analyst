import { StatusMark } from '../../patterns/StatusMark'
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
  return (
    <p className="approval-record">
      <StatusMark tone={decision === 'allow' ? 'ready' : 'stopped'} label={PREFIX[decision]} />
      <span>{question.replace(/\?$/, '')}</span>
    </p>
  )
}
