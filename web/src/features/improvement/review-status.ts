import type { StatusTone } from '../../patterns'
import { autopilotOn } from './autopilot'
import { checkState, checkText, isPending, skillChecked } from './check-state'
import { nextStep } from './format'
import { queueOrder } from './proposalList'
import type { Domain, ProposalSummary } from './types'
import { needsDeciderText } from './who-decides'

export type StatusGroup = 'ready' | 'input' | 'fix' | 'checks' | 'others'

export const STATUS_GROUPS: readonly StatusGroup[] = ['ready', 'input', 'fix', 'checks', 'others']

export const STATUS_GROUP_LABELS: Record<StatusGroup, string> = {
  ready: 'Ready to approve',
  input: 'Needs your input',
  fix: 'Needs a fix',
  checks: 'Waiting for checks',
  others: 'Someone else decides',
}

const GROUP_TONES: Record<StatusGroup, StatusTone> = {
  ready: 'ready',
  input: 'needs-you',
  fix: 'failed',
  checks: 'running',
  others: 'stopped',
}

export const SEMANTIC_CHECK_NOTE = 'No checks for semantic edits'

export const SKILL_CHECK_NOTE = 'No checks for skills yet'

export interface ReviewStatus {
  group: StatusGroup
  tone: StatusTone
  label: string
  note: string
  detail?: string
}

type StatusSubject = Parameters<typeof nextStep>[0] &
  Pick<ProposalSummary, 'can_decide' | 'who_decides'>

const needsReviewer = (proposal: StatusSubject): boolean =>
  (proposal.shared_with.kind === 'admins_only' &&
    proposal.shared_with.unshared_domains.length > 0) ||
  proposal.directive_findings.length > 0 ||
  (proposal.target_kind !== 'memory' && !skillChecked(proposal))

const deciderGroup = (proposal: StatusSubject): StatusGroup => {
  if (needsReviewer(proposal) || autopilotOn()) return 'input'
  const check = checkState(proposal)
  if (proposal.target_kind === 'skill' && check.kind === 'no_gain') return 'input'
  if (check.failed) return 'fix'
  if (check.kind === 'could_not_check' || proposal.retargeted_from) return 'input'
  return isPending(check) ? 'checks' : 'ready'
}

export const statusGroup = (proposal: StatusSubject): StatusGroup =>
  proposal.can_decide ? deciderGroup(proposal) : 'others'

const checkNote = (proposal: StatusSubject): { note: string; detail?: string } => {
  if (autopilotOn()) return { note: '' }
  if (proposal.target_kind === 'skill' && !skillChecked(proposal)) return { note: SKILL_CHECK_NOTE }
  if (proposal.target_kind !== 'memory' && proposal.target_kind !== 'skill')
    return { note: SEMANTIC_CHECK_NOTE }
  const check = checkState(proposal)
  return { note: checkText(check), detail: check.detail }
}

const joined = (...parts: (string | undefined)[]): string | undefined => {
  const unique = [...new Set(parts.filter((part): part is string => Boolean(part)))]
  return unique.length > 0 ? unique.join(' ') : undefined
}

export const reviewStatus = (
  proposal: StatusSubject,
  domains: readonly Domain[],
  canOpenAccess: boolean,
): ReviewStatus | null => {
  const step = nextStep(proposal, domains, canOpenAccess)
  if (!step) return null
  const group = statusGroup(proposal)
  const check = checkNote(proposal)
  if (group === 'others')
    return {
      group,
      tone: GROUP_TONES[group],
      label: proposal.who_decides
        ? needsDeciderText(proposal.who_decides, domains)
        : 'Needs an admin',
      note: check.note,
      detail: check.detail,
    }
  return {
    group,
    tone: GROUP_TONES[group],
    label: step.label,
    note: check.note,
    detail: joined(step.detail, check.detail),
  }
}

export const statusOrder = (a: ProposalSummary, b: ProposalSummary): number =>
  STATUS_GROUPS.indexOf(statusGroup(a)) - STATUS_GROUPS.indexOf(statusGroup(b)) || queueOrder(a, b)
