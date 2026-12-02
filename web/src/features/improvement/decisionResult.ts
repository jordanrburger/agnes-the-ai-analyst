import {
  failed,
  PROPOSAL_NOT_OPEN,
  STATEMENT_CHANGED,
  succeeded,
  type DecisionOutcome,
} from './decide'
import { approvedText } from './effects'
import type { DecisionBody } from './types'
import { pluralWord } from '../../patterns/pluralize'

export type Verdict = DecisionBody['decision']

const WIDENING_NEEDS_ADMIN = 'widening_needs_admin'

const FAILURE_REASONS: Record<string, string> = {
  proposal_not_open: 'already decided by someone else',
  target_not_active: 'its item no longer exists',
  statement_changed: 'its statement was edited meanwhile',
  not_a_curator: 'outside your domains',
  persona_not_viewable:
    "you are not allowed to view this person's answers, so it can't be applied to them alone",
  content_hidden: 'found answering as a person you may not view as',
  widening_needs_admin: 'only an admin can widen an item beyond its group',
}

const PAST: Record<Verdict, string> = { approve: 'approved', reject: 'rejected' }

function plural(count: number): string {
  return pluralWord(count, 'proposal')
}

export function failureReason(code: string): string {
  return FAILURE_REASONS[code] ?? `failed: ${code}`
}

function reasonCounts(outcomes: readonly DecisionOutcome[]): string {
  const counts = new Map<string, number>()
  for (const outcome of failed(outcomes)) {
    const reason = failureReason(outcome.error ?? '')
    counts.set(reason, (counts.get(reason) ?? 0) + 1)
  }
  return [...counts].map(([reason, count]) => `${count} ${reason}`).join(', ')
}

export interface DecisionMessage {
  tone: 'success' | 'error'
  text: string
}

function singleMessage(body: DecisionBody, outcome: DecisionOutcome): DecisionMessage {
  if (outcome.error === null)
    return {
      tone: 'success',
      text: body.decision === 'approve' ? approvedText(outcome.proposal, body) : 'Rejected.',
    }
  if (outcome.error === PROPOSAL_NOT_OPEN)
    return {
      tone: 'error',
      text: 'Someone decided this proposal already. Showing its current state.',
    }
  if (outcome.error === WIDENING_NEEDS_ADMIN)
    return {
      tone: 'error',
      text: 'Only an admin can widen this item beyond its group. Keep its scope to approve it.',
    }
  if (outcome.error === STATEMENT_CHANGED)
    return {
      tone: 'error',
      text: 'Someone edited this statement meanwhile. Compare the wording and approve again.',
    }
  return { tone: 'error', text: `Could not save the decision: ${outcome.error}` }
}

export function decisionMessage(
  body: DecisionBody,
  outcomes: readonly DecisionOutcome[],
): DecisionMessage {
  const verdict = body.decision
  const [only] = outcomes
  if (outcomes.length === 1 && only) return singleMessage(body, only)
  const total = outcomes.length
  const done = succeeded(outcomes).length
  if (done === total)
    return {
      tone: 'success',
      text: `${verdict === 'approve' ? 'Approved and applied' : 'Rejected'} ${total} ${plural(total)}.`,
    }
  const lead =
    done === 0
      ? `None of the ${total} proposals could be ${PAST[verdict]}.`
      : `${done} of ${total} ${PAST[verdict]}.`
  return { tone: 'error', text: `${lead} ${reasonCounts(outcomes)}.` }
}

export function hasDetailedFailures(outcomes: readonly DecisionOutcome[]): boolean {
  return outcomes.length > 1 && failed(outcomes).length > 0
}
