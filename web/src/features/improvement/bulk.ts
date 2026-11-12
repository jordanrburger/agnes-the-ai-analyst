import { BULK_WARNING_PHRASES, decisionWarnings, type DecisionWarningCode } from './format'
import type { ProposalSummary } from './types'
import { pluralize } from '../../patterns/pluralize'

function count(n: number, noun: string): string {
  return pluralize(n, noun)
}

function sentence(parts: string[]): string {
  if (parts.length <= 1) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

function countBy(proposals: readonly ProposalSummary[], action: string): number {
  return proposals.filter((proposal) => proposal.action === action).length
}

export function changeSummary(proposals: readonly ProposalSummary[]): string {
  const adds = countBy(proposals, 'create')
  const updates = countBy(proposals, 'update')
  const retires = countBy(proposals, 'retire')
  const conflicts = countBy(proposals, 'resolve_conflict')
  const parts = [
    adds > 0 ? `adds ${count(adds, 'item')}` : '',
    updates > 0 ? `updates ${updates}` : '',
    retires > 0 ? `retires ${retires}` : '',
    conflicts > 0 ? `resolves ${count(conflicts, 'conflict')}, retiring the items that lose` : '',
  ].filter(Boolean)
  const text = `${sentence(parts)} in memory.`
  return text.charAt(0).toUpperCase() + text.slice(1)
}

const WARNING_ORDER: readonly DecisionWarningCode[] = [
  'check_failed',
  'check_incomplete',
  'check_pending',
  'directive',
  'admins_only',
]

export function warningSummary(proposals: readonly ProposalSummary[]): string | null {
  const codes = proposals.flatMap((proposal) => decisionWarnings(proposal).map((w) => w.code))
  const phrases = WARNING_ORDER.flatMap((code) => {
    const n = codes.filter((c) => c === code).length
    return n > 0 ? [BULK_WARNING_PHRASES[code](n)] : []
  })
  return phrases.length > 0 ? `${phrases.join(', ')}.` : null
}

export function hasSemanticTarget(proposals: readonly ProposalSummary[]): boolean {
  return proposals.some((proposal) => proposal.target_kind === 'semantic_model')
}

export function hasSkillTarget(proposals: readonly ProposalSummary[]): boolean {
  return proposals.some((proposal) => proposal.target_kind === 'skill')
}
