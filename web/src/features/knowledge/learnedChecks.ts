import { routeEntryFor, type Bootstrap } from '../../bootstrap'
import { featureGate } from '../../routeGate'
import { autopilotOn } from '../improvement/autopilot'
import { checkState } from '../improvement/check-state'
import { proposalPath } from '../improvement/paths'
import type { ProposalSummary } from '../improvement/types'

export const learnedChecksOn = (
  bootstrap: Pick<Bootstrap, 'switches' | 'nav'> | undefined,
): boolean => bootstrap?.switches?.learned_check_results === true && !autopilotOn(bootstrap)

export function canOpenReview(bootstrap: Bootstrap | undefined): boolean {
  if (!bootstrap) return false
  const path = proposalPath('proposal')
  const entry = routeEntryFor(bootstrap, path)
  return entry !== undefined && featureGate(bootstrap, entry, path).state === 'open'
}

export const approvableHere = (proposal: ProposalSummary): boolean =>
  proposal.action === 'retire' || checkState(proposal).passed
