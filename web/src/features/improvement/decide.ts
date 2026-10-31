import type { QueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import type { ImprovementApi } from './api'
import type { DecisionBody, ProposalSummary } from './types'

export const PROPOSAL_NOT_OPEN = 'proposal_not_open'
export const PROPOSAL_NOT_REEVALUABLE = 'proposal_not_reevaluable'
export const PROPOSAL_EVALUATING = 'proposal_evaluating'
export const STATEMENT_CHANGED = 'statement_changed'
export const TARGET_NOT_ACTIVE = 'target_not_active'

const MAX_IN_FLIGHT = 3

const SKILL_APPLY_MESSAGES: Record<string, string> = {
  skill_apply_unavailable:
    'Publishing skills is turned off on this instance. An admin can turn it on in settings.',
  skill_checks_running: 'Its checks are still running. Approve it when they finish.',
  skill_check_failed: 'A check got worse with this skill, so it can only be rejected.',
  skill_store_blocked:
    'The Store’s safety review refused this skill. Reject it, or edit the skill and draft it again.',
  skill_store_refused:
    'The Store refused this skill. Its details are in the Store review; reject it or try again later.',
  skill_target_pending:
    'The Store skill it updates already has a version under review. Try again once that review finishes.',
  skill_groups_required: 'Choose at least one group to install the skill for.',
  skill_target_missing: 'The Store skill it updates no longer exists. Reject this proposal.',
  skill_not_checked: 'It has not been checked yet. Re-run its checks, then approve it.',
  skill_check_incomplete: 'Its checks did not finish. Re-run them, then approve it.',
}

export function skillApplyMessage(code: string): string | null {
  return SKILL_APPLY_MESSAGES[code] ?? null
}

export function errorCode(error: Error): string {
  if (error instanceof ApiError && typeof error.detail === 'object' && error.detail !== null) {
    if ('error' in error.detail && typeof error.detail.error === 'string') return error.detail.error
  }
  return error.message
}

export interface DecisionOutcome {
  proposal: ProposalSummary
  error: string | null
}

export function succeeded(outcomes: readonly DecisionOutcome[]): DecisionOutcome[] {
  return outcomes.filter((outcome) => outcome.error === null)
}

export function failed(outcomes: readonly DecisionOutcome[]): DecisionOutcome[] {
  return outcomes.filter((outcome) => outcome.error !== null)
}

async function decideOne(
  decide: ImprovementApi['decide'],
  proposal: ProposalSummary,
  body: DecisionBody,
): Promise<DecisionOutcome> {
  try {
    await decide(proposal.id, body)
    return { proposal, error: null }
  } catch (error) {
    return { proposal, error: error instanceof Error ? errorCode(error) : 'unknown_error' }
  }
}

export async function decideMany(
  decide: ImprovementApi['decide'],
  proposals: readonly ProposalSummary[],
  body: DecisionBody,
  onProgress: (done: number) => void = () => undefined,
): Promise<DecisionOutcome[]> {
  const outcomes: DecisionOutcome[] = []
  let next = 0
  let done = 0
  const worker = async () => {
    while (next < proposals.length) {
      const index = next++
      const proposal = proposals[index]
      if (!proposal) return
      outcomes[index] = await decideOne(decide, proposal, body)
      onProgress(++done)
    }
  }
  await Promise.all(Array.from({ length: Math.min(MAX_IN_FLIGHT, proposals.length) }, worker))
  return outcomes
}

export function refreshAfterDecision(queryClient: QueryClient): Promise<unknown> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['improvement'] }),
    queryClient.invalidateQueries({ queryKey: ['metrics', 'waiting'] }),
  ])
}
