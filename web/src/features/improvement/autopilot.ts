import { readBootstrap, type Bootstrap } from '../../bootstrap'
import type { ProposalSummary } from './types'
import { currentBrand } from '../../brand'

export const AGNES_AUTOPILOT = 'agnes-autopilot'
export const HELD_FOR_PEOPLE = 'Held for people'

export function autopilotOn(bootstrap?: Pick<Bootstrap, 'nav'>): boolean {
  try {
    return (bootstrap ?? readBootstrap()).nav?.can.brain_autopilot === true
  } catch {
    return false
  }
}

type Decided = Pick<ProposalSummary, 'decided_by' | 'decision_note' | 'status'>

export interface AgnesDecision {
  label: string
  tone: 'ready' | 'stopped'
  reason: string | null
}

export function agnesDecision(proposal: Decided): AgnesDecision | null {
  if (proposal.decided_by !== AGNES_AUTOPILOT) return null
  const reason = proposal.decision_note?.trim() || null
  if (proposal.status === 'applied')
    return { label: `Approved by ${currentBrand().full}`, tone: 'ready', reason }
  if (proposal.status === 'rejected')
    return { label: `Rejected by ${currentBrand().full}`, tone: 'stopped', reason }
  return null
}
