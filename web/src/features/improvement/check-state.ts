import { dayAndClock } from '../../patterns'
import type { ProposalSummary } from './types'

export type CheckKind =
  | 'queued'
  | 'checking'
  | 'verified'
  | 'no_gain'
  | 'failed'
  | 'could_not_check'
  | 'decided_without'
  | 'not_checked'

export const CHECK_WORDS: Record<Exclude<CheckKind, 'decided_without'>, string> = {
  queued: 'Queued',
  checking: 'Checking',
  verified: 'Verified',
  no_gain: 'No clear gain',
  failed: 'Failed',
  could_not_check: "Couldn't check",
  not_checked: 'Not checked',
}

export interface CheckState {
  kind: CheckKind
  label: string
  reason?: string
  detail?: string
  failed: boolean
  retriable: boolean
  passed: boolean
}

type CheckWait = NonNullable<ProposalSummary['check_wait']>

export type CheckSubject = Pick<ProposalSummary, 'status' | 'target_kind'> & {
  evaluation?: { status: string; reason?: string | null; worse_from?: string | null } | null
  check_wait?: CheckWait | null
  needs_person?: ProposalSummary['needs_person']
}

const NEEDS_PERSON: Record<NonNullable<ProposalSummary['needs_person']>, string> = {
  budget_too_small: 'it did not fit in the daily check budget for 7 days',
  checks_never_ran: 'its checks never ran',
  revise_statement: 'it proposes the current statement unchanged',
  recheck_failed: "this applied item's check stopped passing",
  checks_out_of_tries: 'its checks were tried three times without a result',
  group_unavailable: 'the group it is shared with was deleted or has no members',
}

const COULD_NOT_CHECK: Record<string, string> = {
  no_checks: 'no checks could be drafted',
  error: 'a run errored',
  budget_exhausted: 'the daily check budget was spent',
  incomplete: 'the run never finished',
  stale: 'the run never finished',
  abandoned: 'the run stopped',
  audience_not_checkable: 'it is shared with a group, and checks run only as everyone',
  audience_group_unavailable: 'the group it is shared with was deleted or has no members',
  domains_deleted: 'every memory domain it names was deleted',
  no_domain: 'it is in no memory domain',
  directive_flagged: 'it reads as an instruction',
}

const WORSE_ANY = 'a check got worse with it'

const WORSE_WORDS: Record<string, string> = {
  own: 'its own check got worse with it',
  neighbour: "a neighbouring item's check got worse with it",
}

const RETRIABLE_REASONS = new Set(['no_checks', 'error', 'stale', 'budget_exhausted'])

const DECIDED_WITHOUT: Record<string, string> = {
  applied: 'Applied without checks',
  rejected: 'Rejected without checks',
}

const NOT_DECIDED = { failed: false, retriable: false, passed: false }

export const checkWaitText = (wait: CheckWait): string => {
  const place = `this proposal is number ${wait.position} in the queue`
  if (wait.budget_too_small)
    return `The daily check budget is smaller than one check, so no check can run until an admin raises it; ${place}.`
  if (wait.runs_at && !wait.budget_spent)
    return `These checks need more than what is left of today's check budget. They run after it resets (${dayAndClock(wait.runs_at)}); ${place}.`
  if (wait.runs_at)
    return `Today's check budget is spent. The checks run after it resets (${dayAndClock(wait.runs_at)}); ${place}.`
  return `The checks run again on the next check run; ${place}.`
}

const plain = (kind: Exclude<CheckKind, 'decided_without'>, detail?: string): CheckState => ({
  kind,
  label: CHECK_WORDS[kind],
  detail,
  ...NOT_DECIDED,
})

const queuedDetail = (subject: CheckSubject): string | undefined => {
  if (subject.check_wait) return checkWaitText(subject.check_wait)
  return subject.status === 'drafted' ? 'Queued for the next check run' : undefined
}

const couldNotCheck = (subject: CheckSubject, reason: string): CheckState => ({
  kind: 'could_not_check',
  label: CHECK_WORDS.could_not_check,
  reason: COULD_NOT_CHECK[reason] ?? (reason || undefined),
  detail: subject.check_wait ? checkWaitText(subject.check_wait) : undefined,
  failed: false,
  retriable: RETRIABLE_REASONS.has(reason),
  passed: false,
})

export const skillChecked = (subject: CheckSubject): boolean =>
  subject.target_kind === 'skill' &&
  (subject.status === 'evaluating' || Boolean(subject.evaluation))

export const checkState = (subject: CheckSubject): CheckState => {
  const evaluation = subject.evaluation
  if (subject.target_kind !== 'memory' && !skillChecked(subject)) return plain('not_checked')
  if (subject.status === 'evaluating' || evaluation?.status === 'running')
    return plain('checking', subject.check_wait ? checkWaitText(subject.check_wait) : undefined)
  if (subject.needs_person === 'recheck_failed' && !DECIDED_WITHOUT[subject.status])
    return { ...plain('failed'), reason: NEEDS_PERSON.recheck_failed, failed: true }
  if (subject.needs_person && !DECIDED_WITHOUT[subject.status])
    return {
      kind: 'could_not_check',
      label: CHECK_WORDS.could_not_check,
      reason: NEEDS_PERSON[subject.needs_person],
      ...NOT_DECIDED,
    }
  const decidedWithout = DECIDED_WITHOUT[subject.status]
  if (decidedWithout && (!evaluation || evaluation.status === 'abandoned'))
    return {
      kind: 'decided_without',
      label: decidedWithout,
      detail: evaluation ? 'Decided while the checks were running' : undefined,
      ...NOT_DECIDED,
    }
  if (!evaluation || subject.status === 'drafted') return plain('queued', queuedDetail(subject))
  if (evaluation.status === 'verified') return { ...plain('verified'), passed: true }
  if (evaluation.status === 'abandoned') return couldNotCheck(subject, 'abandoned')
  const reason = evaluation.reason ?? ''
  if (reason === 'no_lift' || reason === 'checks_redrafted')
    return { ...plain('no_gain'), reason: 'not enough gain to pass', failed: true }
  if (reason === 'unproven')
    return { ...plain('no_gain'), reason: 'checks could not show this helps', failed: true }
  if (reason === 'regression')
    return {
      ...plain('failed'),
      reason: WORSE_WORDS[evaluation.worse_from ?? ''] ?? WORSE_ANY,
      failed: true,
    }
  return couldNotCheck(subject, reason)
}

export const checkText = (state: CheckState): string =>
  state.reason ? `${state.label}: ${state.reason}` : state.label

export const isPending = (state: CheckState): boolean =>
  state.kind === 'queued' || state.kind === 'checking'
