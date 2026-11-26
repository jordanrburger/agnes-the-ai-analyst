import { autopilotOn } from './autopilot'
import { checkState, isPending, type CheckSubject } from './check-state'

type Subject = CheckSubject & { action?: string }

const spentBudget = (subject: Subject) => subject.evaluation?.reason === 'budget_exhausted'

export function approveHeldBack(subject: Subject): boolean {
  if (autopilotOn() || subject.target_kind !== 'memory' || subject.action === 'retire') return false
  const check = checkState(subject)
  return (
    check.failed || isPending(check) || (check.kind === 'could_not_check' && spentBudget(subject))
  )
}

export function heldBackSentence(subject: Subject): string {
  const check = checkState(subject)
  if (check.kind === 'no_gain')
    return `Its checks found no clear gain${check.reason ? `: ${check.reason}` : ''}.`
  if (check.kind === 'failed') return `Its checks failed${check.reason ? `: ${check.reason}` : ''}.`
  if (check.kind === 'checking') return 'Its checks are still running.'
  if (spentBudget(subject)) return 'Its checks have not run: the daily check budget was spent.'
  return 'Its checks have not run yet.'
}
