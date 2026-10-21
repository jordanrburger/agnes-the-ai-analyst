import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import { AppLink, dayAndClock, InfoTip } from '../../patterns'
import { useCanOpenAccess } from './access'
import type { Domain, ProposalSummary } from './types'

type BadgeColor = ComponentProps<typeof Badge>['color']

export const WAITING_STATUSES: readonly string[] = [
  'drafted',
  'evaluating',
  'unverified',
  'verified',
]

export const STATUS_LABELS: Record<string, string> = {
  drafted: 'Checks queued',
  evaluating: 'Checking',
  unverified: 'Waiting',
  verified: 'Waiting, verified',
  applied: 'Applied',
  rejected: 'Rejected',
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
  signal: 'Noted',
  reviewer: 'Added by a reviewer',
  legacy_item: 'Carried over',
  recheck: 'Re-checked',
}

const REVIEWER_KIND = 'reviewer'

export function statusColor(status: string): BadgeColor {
  if (status === 'applied') return 'green-inverse'
  if (status === 'rejected') return 'gray-inverse'
  if (status === 'verified') return 'blue-inverse'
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

export const whyText = (
  proposal: EvidenceCounts & Pick<ProposalSummary, 'signal_kinds' | 'evidence_added_by' | 'skill'>,
): string => {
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

export interface CheckState {
  label: string
  reason?: string
  color: BadgeColor
  detail?: string
  failed: boolean
  retriable: boolean
  passed: boolean
}

export const ITEM_VERIFICATION_LABELS: Record<string, string> = {
  verified: 'Verified',
  unverified: 'Not verified',
  failing: 'Failing',
}

const COULD_NOT_CHECK: Record<string, string> = {
  no_checks: 'no checks could be drafted',
  error: 'a run errored',
  budget_exhausted: 'the daily check budget was spent',
  incomplete: 'the run never finished',
  stale: 'the run never finished',
  audience_not_checkable: 'checks cannot run as a group',
  directive_flagged: 'it reads as an instruction',
}

const RETRIABLE_REASONS = new Set(['no_checks', 'error', 'stale', 'budget_exhausted'])

function ratesText(evaluation: {
  baseline_rate?: number | null
  candidate_rate?: number | null
}): string | undefined {
  if (evaluation.candidate_rate === null || evaluation.candidate_rate === undefined)
    return undefined
  return `Right ${percent(evaluation.candidate_rate)} of the time with it, ${percent(evaluation.baseline_rate)} without`
}

type CheckWait = NonNullable<ProposalSummary['check_wait']>

export function checkWaitText(wait: CheckWait): string {
  const place = `this proposal is number ${wait.position} in the queue`
  if (wait.budget_too_small)
    return `The daily check budget is smaller than one check, so no check can run until an admin raises it; ${place}.`
  if (wait.runs_at)
    return `Today's check budget is spent. The checks run after it resets (${dayAndClock(wait.runs_at)}); ${place}.`
  return `The checks run again on the next check run; ${place}.`
}

export function checkState(
  proposal: Pick<ProposalSummary, 'status'> & {
    evaluation?: {
      status: string
      reason?: string | null
      baseline_rate?: number | null
      candidate_rate?: number | null
    } | null
    check_wait?: CheckWait | null
  },
): CheckState {
  const evaluation = proposal.evaluation
  const idle = { failed: false, retriable: false, passed: false }
  if (proposal.status === 'evaluating' || evaluation?.status === 'running')
    return { label: 'Checking', color: 'blue-inverse', ...idle }
  if (!evaluation || proposal.status === 'drafted')
    return {
      label: 'Not checked yet',
      color: 'gray-inverse',
      detail: proposal.check_wait
        ? checkWaitText(proposal.check_wait)
        : proposal.status === 'drafted'
          ? 'Queued for the next check run'
          : undefined,
      ...idle,
    }
  if (evaluation.status === 'verified')
    return {
      label: 'Passed',
      color: 'green-inverse',
      detail: ratesText(evaluation),
      ...idle,
      passed: true,
    }
  if (evaluation.status === 'abandoned')
    return {
      label: 'Stopped',
      color: 'gray-inverse',
      detail: 'Decided while the checks were running',
      ...idle,
    }
  const reason = evaluation.reason ?? ''
  if (reason === 'no_lift')
    return {
      label: 'Failed',
      reason: 'no better with it',
      color: 'red',
      detail: ratesText(evaluation),
      failed: true,
      retriable: false,
      passed: false,
    }
  if (reason === 'regression')
    return {
      label: 'Failed',
      reason: 'made a neighbouring item worse',
      color: 'red',
      detail: ratesText(evaluation),
      failed: true,
      retriable: false,
      passed: false,
    }
  return {
    label: "Couldn't check",
    reason: COULD_NOT_CHECK[reason] ?? (reason || undefined),
    color: 'orange-inverse',
    detail: proposal.check_wait ? checkWaitText(proposal.check_wait) : undefined,
    failed: false,
    retriable: RETRIABLE_REASONS.has(reason),
    passed: false,
  }
}

export function checkText(state: CheckState): string {
  return state.reason ? `${state.label}: ${state.reason}` : state.label
}

export function CheckBadge({
  proposal,
}: {
  proposal: Pick<ProposalSummary, 'status' | 'evaluation' | 'check_wait'>
}) {
  const state = checkState(proposal)
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      <span className="tw:inline-flex tw:items-center tw:gap-1">
        <Badge variant="pill" color={state.color}>
          {state.label}
        </Badge>
        {state.detail && <InfoTip label={`${state.label} check details`}>{state.detail}</InfoTip>}
      </span>
      {state.reason && <span className="tw:text-xs tw:opacity-70">{state.reason}</span>}
    </span>
  )
}

export type NextStepAction =
  | { kind: 'link'; label: string; href: string }
  | { kind: 'requeue' | 'reject' | 'approve' | 'edit'; label: string }

const EDIT_STATEMENT: NextStepAction = { kind: 'edit', label: 'Edit statement' }

export interface NextStep {
  label: string
  detail: string
  href?: string
  action?: NextStepAction
  secondaryAction?: NextStepAction
}

export const SKILL_NOT_APPLIED =
  'A skill proposal cannot be approved yet: checking and applying skills comes in a later release. Reject a draft that would not help; keep one that would.'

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
  >,
  domains: readonly Domain[],
  canOpenAccess = true,
): NextStep | null {
  if (!WAITING_STATUSES.includes(proposal.status)) return null
  if (proposal.target_kind === 'skill')
    return {
      label: 'Read the draft',
      detail: SKILL_NOT_APPLIED,
      action: { kind: 'reject', label: 'Reject' },
    }
  const shared = proposal.shared_with
  if (shared.kind === 'admins_only' && shared.unshared_domains.length > 0) {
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
  const check = checkState(proposal)
  if (check.failed)
    return {
      label: 'Reject, or edit and re-check',
      detail:
        'The checks say it does not help: reject it, or edit the statement and run the checks again.',
      action: { kind: 'reject', label: 'Reject' },
      secondaryAction: EDIT_STATEMENT,
    }
  if (check.label === "Couldn't check") {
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
  if (check.label === 'Checking' || check.label === 'Not checked yet')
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
  }
}

export type DecisionWarningCode =
  'check_failed' | 'check_incomplete' | 'check_pending' | 'directive' | 'admins_only'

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
  if (proposal.target_kind === 'memory') warnings.push(...checkWarnings(proposal))
  if (proposal.directive_findings.length > 0)
    warnings.push({ code: 'directive', text: 'It reads as an instruction to an agent.' })
  const shared = proposal.shared_with
  if (
    proposal.target_kind === 'memory' &&
    shared.kind === 'admins_only' &&
    shared.unshared_domains.length > 0
  )
    warnings.push({ code: 'admins_only', text: 'Only admins will receive it.' })
  return warnings
}

function checkWarnings(proposal: Parameters<typeof checkState>[0]): DecisionWarning[] {
  const check = checkState(proposal)
  if (check.failed)
    return [
      {
        code: 'check_failed',
        text: `The checks say it does not help${check.reason ? `: ${check.reason}` : ''}.`,
      },
    ]
  if (check.label === "Couldn't check")
    return [{ code: 'check_incomplete', text: `${checkText(check)}.` }]
  if (check.label === 'Checking' || check.label === 'Not checked yet')
    return [{ code: 'check_pending', text: 'The checks have not finished yet.' }]
  return []
}

export const BULK_WARNING_PHRASES: Record<DecisionWarningCode, (count: number) => string> = {
  check_failed: (n) => `${n} failed their checks`,
  check_incomplete: (n) => `${n} could not be checked`,
  check_pending: (n) => `${n} have not finished checking`,
  directive: (n) => `${n} ${n === 1 ? 'reads' : 'read'} as an instruction to an agent`,
  admins_only: (n) => `${n} will reach only admins`,
}

export function NextStepCell({
  proposal,
  domains,
}: {
  proposal: Parameters<typeof nextStep>[0]
  domains: readonly Domain[]
}) {
  const step = nextStep(proposal, domains, useCanOpenAccess())
  if (!step) return null
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      {step.href ? <AppLink href={step.href}>{step.label}</AppLink> : <span>{step.label}</span>}
      <InfoTip label={`About: ${step.label}`}>{step.detail}</InfoTip>
    </span>
  )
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
