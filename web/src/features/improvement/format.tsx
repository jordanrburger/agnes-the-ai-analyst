import { Badge } from '@keboola/design'
import type { ComponentProps } from 'react'
import type { ProposalSummary } from './types'

type BadgeColor = ComponentProps<typeof Badge>['color']

const LOCALE = 'en-GB'

function parse(iso: string | null | undefined): Date | null {
  if (!iso) return null
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(iso)
  const date = new Date(hasZone || !iso.includes('T') ? iso : `${iso}Z`)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatDay(iso: string | null | undefined): string {
  const date = parse(iso)
  return date
    ? date.toLocaleDateString(LOCALE, { day: 'numeric', month: 'short', year: 'numeric' })
    : ''
}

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
  create: 'New item',
  update: 'Update',
  retire: 'Retire',
  resolve_conflict: 'Resolve conflict',
}

export const TARGET_LABELS: Record<string, string> = {
  memory: 'Memory',
  semantic_model: 'Semantic layer',
}

export const SIGNAL_LABELS: Record<string, string> = {
  user_taught: 'Taught',
  user_corrected: 'Corrected',
  source_gap: 'Source gap',
  knowledge_missing: 'Missing knowledge',
  explicit_capture: 'Suggested',
}

export const CHECK_LABELS: Record<string, string> = {
  verified: 'Checks pass',
  unverified: 'Checks inconclusive',
  running: 'Checking',
  abandoned: 'Checks stopped',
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

export function narrowAudienceHint(
  proposal: Pick<ProposalSummary, 'audience_hint'>,
): string | null {
  const hint = proposal.audience_hint
  return hint && hint !== 'org-wide' ? hint : null
}

export function percent(rate: number | null | undefined): string {
  return rate === null || rate === undefined ? '–' : `${Math.round(rate * 100)}%`
}

export function CheckBadge({ proposal }: { proposal: Pick<ProposalSummary, 'evaluation'> }) {
  const evaluation = proposal.evaluation
  if (!evaluation) return null
  const color: BadgeColor =
    evaluation.status === 'verified'
      ? 'green-inverse'
      : evaluation.status === 'running'
        ? 'blue-inverse'
        : 'gray-inverse'
  return (
    <Badge variant="pill" color={color} title={evaluation.reason ?? undefined}>
      {label(CHECK_LABELS, evaluation.status)}
    </Badge>
  )
}
