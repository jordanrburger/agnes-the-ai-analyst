import type { StatusTone } from '../../patterns/statusWords'
import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import {
  checkState,
  checkText,
  checkWaitText,
  isPending,
  skillChecked,
  type CheckSubject,
} from './check-state'
import { autopilotOn, HELD_FOR_PEOPLE } from './autopilot'
import { itemPath } from './paths'
import type { Domain, ProposalSummary } from './types'
import { pluralize } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

type BadgeColor = ComponentProps<typeof Badge>['color']

export const WAITING_STATUSES: readonly string[] = [
  'drafted',
  'evaluating',
  'unverified',
  'verified',
]

export const STATUS_LABELS: Record<string, string> = {
  drafted: 'Waiting',
  evaluating: 'Waiting',
  unverified: 'Waiting',
  verified: 'Waiting',
  applied: 'Applied',
  rejected: 'Rejected',
  merged: 'Merged',
}

export const ACTION_LABELS: Record<string, string> = {
  create: 'Add',
  update: 'Update',
  retire: 'Retire',
  resolve_conflict: 'Resolve conflict',
}

export const TARGET_LABELS: Record<string, string> = {
  memory: 'Memory',
  semantic_model: 'Semantic layer',
  source_gap: 'Source gap',
  skill: 'Skill',
}

export const GAP_KIND_LABELS: Record<string, string> = {
  fix: 'Fix to make',
  knowledge: 'Knowledge',
}

export function gapDestination(
  route: { to: string; owner_name?: string | null } | null | undefined,
): string {
  if (!route) return ''
  if (route.to === 'metric_owner') return `Metric owner · ${route.owner_name || 'unnamed'}`
  return 'Admins'
}

export const SIGNAL_LABELS: Record<string, string> = {
  user_taught: 'Taught',
  user_corrected: 'Corrected',
  source_gap: 'Source gap',
  knowledge_missing: 'Missing knowledge',
  explicit_capture: 'Suggested',
  promotion: 'Suggested for everyone',
  reviewer: 'Reviewer',
  legacy_item: 'Carried over',
  recheck: 'Re-check',
  signal: 'Signal',
}

const EVIDENCE_VERBS: Record<string, string> = {
  user_taught: 'Taught',
  user_corrected: 'Corrected',
  source_gap: 'Source gap found',
  knowledge_missing: 'Knowledge missing',
  explicit_capture: 'Suggested',
  promotion: 'Suggested for everyone',
  signal: 'Noted',
  reviewer: 'Added by a reviewer',
  legacy_item: 'Carried over',
  recheck: 'Re-checked',
}

const REVIEWER_KIND = 'reviewer'

const BRIEF_HEADINGS: ReadonlySet<string> = new Set([
  'What is wrong or missing',
  'What it should look like',
  'Who ran into it',
])

export function statementExcerpt(statement: string | null | undefined): string {
  const first = (statement ?? '')
    .split('\n')
    .map((line) => line.trim())
    .find((line) => line && !BRIEF_HEADINGS.has(line))
  return first ? first.replace(/^- /, '') : ''
}

export function statusTone(status: string): StatusTone {
  if (status === 'applied' || status === 'verified') return 'ready'
  if (status === 'rejected' || status === 'merged') return 'stopped'
  if (status === 'drafted' || status === 'evaluating') return 'running'
  return 'needs-you'
}

export function statusColor(status: string): BadgeColor {
  if (status === 'applied') return 'green-inverse'
  if (status === 'rejected' || status === 'merged') return 'gray-inverse'
  return 'orange-inverse'
}

export function label(map: Record<string, string>, value: string | null | undefined): string {
  if (!value) return ''
  return map[value] ?? value
}

export function percent(rate: number | null | undefined): string {
  return rate === null || rate === undefined ? '–' : `${Math.round(rate * 100)}%`
}

const countOf = (count: number, singular: string, pluralForm = `${singular}s`): string =>
  `${count} ${count === 1 ? singular : pluralForm}`

const listInWords = (parts: readonly string[]): string =>
  parts.length < 2 ? (parts[0] ?? '') : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`

const lowerFirst = (text: string): string => `${text.charAt(0).toLowerCase()}${text.slice(1)}`

export function proposalChange(
  proposal: Pick<ProposalSummary, 'action' | 'target_kind'>,
  showTarget: boolean,
): string {
  const action =
    proposal.target_kind === 'semantic_model' ? 'Edit' : label(ACTION_LABELS, proposal.action)
  return showTarget ? `${label(TARGET_LABELS, proposal.target_kind)} · ${action}` : action
}

type EvidenceCounts = Pick<ProposalSummary, 'evidence_people' | 'evidence_conversations'>

export const evidenceCountsText = ({
  evidence_people: people = 0,
  evidence_conversations: conversations = 0,
}: EvidenceCounts): string =>
  [
    people > 0 ? countOf(people, 'person', 'people') : '',
    conversations > 0 ? countOf(conversations, 'conversation') : '',
  ]
    .filter(Boolean)
    .join(' · ')

const evidencePhrase = (kind: string, addedBy: readonly string[]): string =>
  kind === REVIEWER_KIND && addedBy.length > 0
    ? `Added by ${listInWords(addedBy)}`
    : (EVIDENCE_VERBS[kind] ?? kind)

export const EVIDENCE_WITHDRAWN = 'Its only evidence was withdrawn'

export const whyText = (
  proposal: EvidenceCounts &
    Pick<ProposalSummary, 'signal_kinds' | 'evidence_added_by' | 'skill'> &
    Partial<Pick<ProposalSummary, 'evidence_withdrawn_at'>>,
): string => {
  if (proposal.evidence_withdrawn_at) return EVIDENCE_WITHDRAWN
  if (proposal.skill)
    return `Work keeps failing in ${proposal.skill.topic_name || 'a Conversation Topic'}`
  const kinds = Object.entries(proposal.signal_kinds ?? {})
    .sort(
      (a, b) =>
        Number(a[0] === REVIEWER_KIND) - Number(b[0] === REVIEWER_KIND) ||
        b[1] - a[1] ||
        a[0].localeCompare(b[0]),
    )
    .map(([kind]) => kind)
  if (kinds.length === 0) return 'No evidence yet'
  const phrases = kinds.map((kind) => evidencePhrase(kind, proposal.evidence_added_by ?? []))
  const what = listInWords([phrases[0] ?? '', ...phrases.slice(1).map(lowerFirst)])
  if (kinds.every((kind) => kind === REVIEWER_KIND)) return what
  return [what, evidenceCountsText(proposal)].filter(Boolean).join(' · ')
}

export type SharedWith = ProposalSummary['shared_with']

const DOMAIN_CATALOG_LIMIT = 200

export function isUnknownDomain(domains: readonly Domain[], id: string): boolean {
  const complete = domains.length > 0 && domains.length < DOMAIN_CATALOG_LIMIT
  return complete && !domains.some((domain) => domain.id === id)
}

export function domainLabel(domains: readonly Domain[], id: string): string {
  const known = domains.find((d) => d.id === id)
  if (known) return known.name
  return isUnknownDomain(domains, id) ? 'Unknown domain' : 'Domain'
}

export function accessPath(domainId: string): string {
  return `/admin/access?resource=${encodeURIComponent(`memory_domain:${domainId}`)}`
}

export const ITEM_VERIFICATION_LABELS: Record<string, string> = {
  verified: 'Verified',
  unverified: 'Not verified',
  failing: 'Failing',
}

export type NextStepAction =
  | { kind: 'link'; label: string; href: string }
  | { kind: 'requeue' | 'reject' | 'approve' | 'edit'; label: string }

const EDIT_STATEMENT: NextStepAction = { kind: 'edit', label: 'Edit statement' }

export interface NextStep {
  label: string
  detail?: string
  href?: string
  action?: NextStepAction
  secondaryAction?: NextStepAction
  obvious?: boolean
}

export const SKILL_NOT_APPLIED =
  'A skill proposal cannot be approved yet: checking and applying skills comes in a later release. Reject a draft that would not help; keep one that would.'

const skillStep = (proposal: CheckSubject): NextStep => {
  if (!skillChecked(proposal))
    return {
      label: 'Read the draft',
      detail: SKILL_NOT_APPLIED,
      action: { kind: 'reject', label: 'Reject' },
    }
  const check = checkState(proposal)
  if (isPending(check))
    return {
      label: 'Wait for the checks',
      detail: proposal.check_wait
        ? checkWaitText(proposal.check_wait)
        : 'The checks have not finished yet.',
    }
  if (check.kind === 'failed')
    return {
      label: 'Reject it',
      detail: 'A check got worse with this skill, so it cannot be published.',
      action: { kind: 'reject', label: 'Reject' },
    }
  if (check.kind === 'could_not_check')
    return {
      label: 'Run the checks again',
      detail: `${checkText(check)}. A skill is published only after its checks finish.`,
      action: { kind: 'requeue', label: 'Re-run checks' },
    }
  if (check.kind === 'no_gain')
    return {
      label: 'Decide: publish or reject',
      detail:
        'The checks showed no clear gain. Read the draft, then approve it to publish it to the Store or reject it.',
    }
  return {
    label: 'Ready to approve',
    detail: 'The checks passed. Read the draft and approve it to publish it to the Store.',
  }
}

const recheckStep = (
  proposal: Partial<Pick<ProposalSummary, 'failing_check' | 'target_id'>>,
): NextStep => {
  const failing = proposal.failing_check
  const named = failing
    ? `Its check “${failing.question}” stopped passing${failing.result ? ` (${failing.result})` : ''}. `
    : 'Its check stopped passing. '
  return {
    label: 'Revise the statement or retire the item',
    detail: `${named}Edit the statement and approve it, or open the item to retire it. Rejecting this keeps the item as it is until its next re-check.`,
    action: proposal.target_id
      ? { kind: 'link', label: 'Open the item', href: itemPath(proposal.target_id) }
      : { kind: 'reject', label: 'Reject' },
    secondaryAction: EDIT_STATEMENT,
  }
}

export function nextStep(
  proposal: Pick<
    ProposalSummary,
    | 'status'
    | 'evaluation'
    | 'shared_with'
    | 'directive_findings'
    | 'retargeted_from'
    | 'target_kind'
    | 'check_wait'
  > &
    Partial<
      Pick<ProposalSummary, 'effects' | 'action' | 'needs_person' | 'failing_check' | 'target_id'>
    >,
  domains: readonly Domain[],
  canOpenAccess = true,
): NextStep | null {
  if (!WAITING_STATUSES.includes(proposal.status)) return null
  if (proposal.target_kind === 'skill') return skillStep(proposal)
  const shared = proposal.shared_with
  if (!autopilotOn() && shared.kind === 'admins_only' && shared.unshared_domains.length > 0) {
    const known = shared.unshared_domains.filter((id) => !isUnknownDomain(domains, id))
    const first = known[0]
    if (first === undefined)
      return {
        label: 'Pick an existing domain',
        detail:
          'A domain on this proposal no longer exists. Choose another domain when you approve it, or only admins receive this.',
      }
    const names = known.map((id) => domainLabel(domains, id)).join(', ')
    if (!canOpenAccess)
      return {
        label: `Ask an admin to share ${domainLabel(domains, first)}`,
        detail: `Ask an admin to share ${names} with a group on Access, or only admins receive this.`,
      }
    return {
      label: `Share ${domainLabel(domains, first)} first`,
      detail: `Share ${names} with a group on Access, or only admins receive this.`,
      href: accessPath(first),
      action: {
        kind: 'link',
        label: `Share ${domainLabel(domains, first)}`,
        href: accessPath(first),
      },
    }
  }
  if (proposal.directive_findings.length > 0)
    return {
      label: 'Rewrite it as a statement',
      detail:
        'It reads as an instruction to an agent. Edit it into a statement of knowledge before approving, or reject it.',
      action: { kind: 'approve', label: 'Edit and approve' },
      secondaryAction: EDIT_STATEMENT,
    }
  if (proposal.target_kind !== 'memory')
    return { label: 'Read the edit and decide', detail: 'Semantic-layer edits are not checked.' }
  if (proposal.effects && proposal.action === 'retire')
    return {
      label: 'Decide: retire or keep',
      detail:
        'Retire proposals are not checked. Read why it was proposed, then retire it or keep it.',
      action: { kind: 'approve', label: 'Retire' },
    }
  if (autopilotOn())
    return {
      label: HELD_FOR_PEOPLE,
      detail: `${currentBrand().full} did not decide this one. Read the statement and approve or reject it.`,
      action: { kind: 'approve', label: 'Approve' },
      obvious: true,
    }
  const check = checkState(proposal)
  if (proposal.needs_person === 'recheck_failed') return recheckStep(proposal)
  if (check.failed)
    return {
      label: 'Reject, or edit and re-check',
      detail:
        'The checks say it does not help: reject it, or edit the statement and run the checks again.',
      action: { kind: 'reject', label: 'Reject' },
      secondaryAction: EDIT_STATEMENT,
    }
  if (check.kind === 'could_not_check') {
    if (proposal.needs_person === 'revise_statement')
      return {
        label: 'Edit the statement, or reject',
        detail: `${checkText(check)}. Write what the item should say now and approve it, or reject it to keep the item as it is.`,
        action: { kind: 'reject', label: 'Reject' },
        secondaryAction: EDIT_STATEMENT,
      }
    if (proposal.evaluation?.reason === 'budget_exhausted' && proposal.check_wait)
      return {
        label: 'Wait for the checks, or decide now',
        detail: `${checkWaitText(proposal.check_wait)} You can also decide without them.`,
      }
    if (check.retriable)
      return {
        label: 'Run the checks again',
        detail: `${checkText(check)}. Run the checks again from the proposal page, or decide without them.`,
        action: { kind: 'requeue', label: 'Re-run checks' },
      }
    return {
      label: 'Decide without checks',
      detail: `${checkText(check)}. The checks cannot answer this one; read the evidence and decide.`,
    }
  }
  if (proposal.retargeted_from)
    return {
      label: 'Confirm it belongs in memory',
      detail:
        'Moved here from the semantic layer. Confirm the statement is organisational knowledge, not a semantic-layer edit.',
      action: { kind: 'approve', label: 'Approve' },
    }
  if (isPending(check))
    return {
      label: 'Wait for the checks',
      detail: proposal.check_wait
        ? checkWaitText(proposal.check_wait)
        : 'The checks have not finished yet.',
    }
  return {
    label: 'Ready to approve',
    detail: 'The checks passed. Read the statement and approve it.',
    action: { kind: 'approve', label: 'Approve' },
    obvious: true,
  }
}

export type DecisionWarningCode =
  | 'check_failed'
  | 'check_incomplete'
  | 'check_pending'
  | 'directive'
  | 'admins_only'

export interface DecisionWarning {
  code: DecisionWarningCode
  text: string
}

export function decisionWarnings(
  proposal: Pick<
    ProposalSummary,
    'status' | 'evaluation' | 'shared_with' | 'directive_findings' | 'target_kind'
  >,
): DecisionWarning[] {
  const warnings: DecisionWarning[] = []
  if (proposal.target_kind === 'memory' && !autopilotOn()) warnings.push(...checkWarnings(proposal))
  if (proposal.directive_findings.length > 0)
    warnings.push({ code: 'directive', text: 'It reads as an instruction to an agent.' })
  const shared = proposal.shared_with
  if (
    !autopilotOn() &&
    proposal.target_kind === 'memory' &&
    shared.kind === 'admins_only' &&
    shared.unshared_domains.length > 0
  )
    warnings.push({ code: 'admins_only', text: 'Only admins will receive it.' })
  return warnings
}

function checkWarnings(proposal: CheckSubject): DecisionWarning[] {
  const check = checkState(proposal)
  if (check.failed)
    return [
      {
        code: 'check_failed',
        text: `The checks say it does not help${check.reason ? `: ${check.reason}` : ''}.`,
      },
    ]
  if (check.kind === 'could_not_check')
    return [{ code: 'check_incomplete', text: `${checkText(check)}.` }]
  if (isPending(check))
    return [
      {
        code: 'check_pending',
        text:
          check.kind === 'queued'
            ? 'The checks are queued and have not run.'
            : 'The checks are still running.',
      },
    ]
  return []
}

export const BULK_WARNING_PHRASES: Record<DecisionWarningCode, (count: number) => string> = {
  check_failed: (n) => `${n} failed their checks`,
  check_incomplete: (n) => `${n} could not be checked`,
  check_pending: (n) => `${n} have not finished checking`,
  directive: (n) => `${pluralize(n, 'reads', 'read')} as an instruction to an agent`,
  admins_only: (n) => `${n} will reach only admins`,
}

export const JOB_LABELS: Record<string, string> = {
  'session-facets': 'Conversation analysis',
  'corporate-memory-improve': 'Improvement agent',
  'corporate-memory-check': 'Memory checks',
  'corporate-memory-recheck': 'Memory re-checks',
}

export const COST_PURPOSE_LABELS: Record<string, string> = {
  memory_signal: 'Finding signals in conversations',
  memory_improvement: 'Improvement agent writing proposals',
  memory_check_draft: 'Writing memory checks',
  memory_check_run: 'Running memory checks',
  memory_check_grade: 'Grading memory check answers',
  personal_signal_pass: 'Finding personal notes',
  personal_capture_gate: 'Deciding which personal notes to keep',
  personal_capture_covered: 'Checking notes a conversation already saved',
}

export const OTHER_MEMORY_WORK = 'Other memory work'

function spaced(id: string): string {
  return id.replace(/[_-]+/g, ' ')
}

export function jobLabel(kind: string): string {
  return JOB_LABELS[kind] ?? spaced(kind)
}

export function purposeLabel(purpose: string | null | undefined): string {
  if (!purpose) return OTHER_MEMORY_WORK
  return COST_PURPOSE_LABELS[purpose] ?? spaced(purpose)
}
