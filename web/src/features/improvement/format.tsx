import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import { AppLink, InfoTip } from '../../patterns'
import type { Domain, Item, ProposalSummary } from './types'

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
}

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

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}

export function proposalChange(
  proposal: Pick<ProposalSummary, 'action' | 'target_kind'>,
  showTarget: boolean,
): string {
  const action =
    proposal.target_kind === 'semantic_model' ? 'Edit' : label(ACTION_LABELS, proposal.action)
  return showTarget ? `${label(TARGET_LABELS, proposal.target_kind)} · ${action}` : action
}

export function whyText(
  proposal: Pick<ProposalSummary, 'support_distinct_users' | 'evidence_count' | 'signal_kinds'>,
): string {
  const kinds = Object.entries(proposal.signal_kinds ?? {}).sort(
    (a, b) => b[1] - a[1] || a[0].localeCompare(b[0]),
  )
  const people = proposal.support_distinct_users
  const conversations = proposal.evidence_count ?? 0
  const by = people > 0 ? `by ${people === 1 ? '1 person' : `${people} people`}` : ''
  if (kinds.length === 0) return [by ? `Supported ${by}` : 'No evidence yet'].join('')
  if (kinds.length === 1) {
    const verb = EVIDENCE_VERBS[kinds[0]![0]] ?? kinds[0]![0]
    const where = conversations > 0 ? `in ${plural(conversations, 'conversation')}` : ''
    return [verb, by, where].filter(Boolean).join(' ')
  }
  const parts = kinds.map(([kind, count]) => {
    const verb = EVIDENCE_VERBS[kind] ?? kind
    return `${verb.charAt(0).toLowerCase()}${verb.slice(1)} in ${plural(count, 'conversation')}`
  })
  const first = parts[0]!
  const rest = parts.slice(1)
  const sentence = `${first.charAt(0).toUpperCase()}${first.slice(1)}${rest.length ? `, ${rest.join(', ')}` : ''}`
  return by ? `${sentence} · ${by}` : sentence
}

export type SharedWith = ProposalSummary['shared_with']

export function domainName(domains: readonly Domain[], id: string): string {
  return domains.find((d) => d.id === id)?.name ?? id
}

export function sharedWithText(shared: SharedWith, domains: readonly Domain[]): string {
  if (shared.kind === 'everyone') return 'Everyone'
  if (shared.kind === 'admins_only') return 'Admins only'
  const groups = shared.groups.join(', ')
  if (shared.narrowed_by.length === 0) return groups
  return `${groups} who also have ${shared.narrowed_by.map((id) => domainName(domains, id)).join(', ')}`
}

export function sharedWithHint(shared: SharedWith, domains: readonly Domain[]): string | null {
  if (shared.unshared_domains.length === 0) return null
  const names = shared.unshared_domains.map((id) => domainName(domains, id)).join(', ')
  return shared.kind === 'admins_only'
    ? `${names} is not shared with any group, so only admins receive this`
    : `${names} is not shared with any group`
}

export function accessPath(domainId: string): string {
  return `/admin/access?resource=${encodeURIComponent(`memory_domain:${domainId}`)}`
}

export function SharedWithCell({
  shared,
  domainIds,
  domains,
  retired = false,
}: {
  shared: SharedWith
  domainIds: readonly string[]
  domains: readonly Domain[]
  retired?: boolean
}) {
  const hint = retired ? 'A retired item reaches no one' : sharedWithHint(shared, domains)
  return (
    <span className="tw:flex tw:flex-col tw:gap-1" title={hint ?? undefined}>
      <span>{retired ? 'No one (retired)' : sharedWithText(shared, domains)}</span>
      {domainIds.length > 0 && (
        <span className="tw:flex tw:flex-wrap tw:gap-1">
          {domainIds.map((id) => (
            <Badge
              key={id}
              variant="pill"
              color={shared.unshared_domains.includes(id) ? 'orange-inverse' : 'gray-inverse'}
            >
              {domainName(domains, id)}
            </Badge>
          ))}
        </span>
      )}
    </span>
  )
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

export function checkState(
  proposal: Pick<ProposalSummary, 'status'> & {
    evaluation?: {
      status: string
      reason?: string | null
      baseline_rate?: number | null
      candidate_rate?: number | null
    } | null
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
      detail: proposal.status === 'drafted' ? 'Queued for the next check run' : undefined,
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
  proposal: Pick<ProposalSummary, 'status' | 'evaluation'>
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

export interface NextStep {
  label: string
  detail: string
  href?: string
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
  >,
  domains: readonly Domain[],
): NextStep | null {
  if (!WAITING_STATUSES.includes(proposal.status)) return null
  const shared = proposal.shared_with
  if (shared.kind === 'admins_only' && shared.unshared_domains.length > 0) {
    const first = shared.unshared_domains[0]!
    const names = shared.unshared_domains.map((id) => domainName(domains, id)).join(', ')
    return {
      label: `Share ${domainName(domains, first)} first`,
      detail: `Share ${names} with a group on Access, or only admins receive this.`,
      href: accessPath(first),
    }
  }
  if (proposal.directive_findings.length > 0)
    return {
      label: 'Rewrite it as a statement',
      detail:
        'It reads as an instruction to an agent. Edit it into a statement of knowledge before approving, or reject it.',
    }
  if (proposal.target_kind !== 'memory')
    return { label: 'Read the edit and decide', detail: 'Semantic-layer edits are not checked.' }
  const check = checkState(proposal)
  if (check.failed)
    return {
      label: 'Reject, or edit and re-check',
      detail:
        'The checks say it does not help: reject it, or edit the statement and run the checks again.',
    }
  if (check.label === "Couldn't check") {
    if (proposal.evaluation?.reason === 'budget_exhausted')
      return {
        label: 'Decide without checks, or wait',
        detail: "Today's check budget is spent. Decide without checks, or wait for tomorrow's run.",
      }
    if (check.retriable)
      return {
        label: 'Run the checks again',
        detail: `${checkText(check)}. Run the checks again from the proposal page, or decide without them.`,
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
    }
  if (check.label === 'Checking' || check.label === 'Not checked yet')
    return { label: 'Wait for the checks', detail: 'The checks have not finished yet.' }
  return {
    label: 'Ready to approve',
    detail: 'The checks passed. Read the statement and approve it.',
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
  const step = nextStep(proposal, domains)
  if (!step) return null
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      {step.href ? <AppLink href={step.href}>{step.label}</AppLink> : <span>{step.label}</span>}
      <InfoTip label={`About: ${step.label}`}>{step.detail}</InfoTip>
    </span>
  )
}

export function itemSharedWith(item: Pick<Item, 'shared_with'>): SharedWith {
  return item.shared_with
}
