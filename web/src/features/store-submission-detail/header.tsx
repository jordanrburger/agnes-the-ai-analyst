import { Button } from '@keboola/design'
import type { DetailHeader } from '../../patterns'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import type { PageHeaderStatus } from '../../patterns/PageHeader'
import { fmtSize, storeDisplayName } from '../store-submissions/columns'
import { fmtUtc, relativeTime } from './format'
import type { StoreSubmissionAdminItem, StoreSubmissionDetailResponse } from './types'

export type ConfirmTarget = 'rescan' | 'retry' | 'delete'

export interface HeaderHandlers {
  openOverride: () => void
  confirm: (target: ConfirmTarget) => void
}

function isHeld(d: StoreSubmissionDetailResponse): boolean {
  return d.sub.status === 'pending_llm' && d.review_state === 'held'
}
export function canOverride(d: StoreSubmissionDetailResponse): boolean {
  return (
    (['blocked_inline', 'blocked_llm', 'review_error'].includes(d.sub.status) || isHeld(d)) &&
    Boolean(d.sub.entity_id)
  )
}
export function canRescan(sub: StoreSubmissionAdminItem): boolean {
  return Boolean(sub.entity_id)
}
export function canRetry(d: StoreSubmissionDetailResponse): boolean {
  return (
    (['review_error', 'blocked_llm', 'unpublished'].includes(d.sub.status) || isHeld(d)) &&
    Boolean(d.sub.entity_id)
  )
}
function canDownloadBundle(sub: StoreSubmissionAdminItem): boolean {
  return Boolean(sub.entity_id) && !sub.bundle_purged_at
}

function truncate(text: string, max: number): string {
  return text.length <= max ? text : `${text.slice(0, max - 1).trimEnd()}…`
}

const VERDICT_LABELS: Record<string, string> = {
  approved: 'Approved',
  overridden: 'Published by override',
  blocked_inline: 'Blocked by checks',
  blocked_llm: 'Blocked by review',
  review_error: 'Review failed',
  pending_inline: 'Checking',
  pending_llm: 'In review',
  unpublished: 'Unpublished',
  deleted: 'Deleted',
}

function verdictStatus(d: StoreSubmissionDetailResponse): PageHeaderStatus {
  const status = d.sub.status
  const label = isHeld(d) ? 'Waiting for admin' : (VERDICT_LABELS[status] ?? status)
  if (status === 'approved') return { label, color: 'green-inverse' }
  if (status === 'overridden') return { label, color: 'blue-inverse' }
  if (['blocked_inline', 'blocked_llm', 'review_error'].includes(status))
    return { label, color: 'red' }
  if (status === 'pending_inline' || status === 'pending_llm')
    return { label, color: 'orange-inverse' }
  return { label, color: 'gray-inverse' }
}

const CHECK_NAMES: [string, string][] = [
  ['manifest', 'manifest check'],
  ['static_security', 'static security scan'],
  ['quality', 'quality check'],
]

function failedChecks(sub: StoreSubmissionAdminItem): string[] {
  const checks = (sub.inline_checks ?? {}) as Record<string, { status?: string } | undefined>
  return CHECK_NAMES.filter(([key]) => checks[key]?.status === 'fail').map(([, name]) => name)
}

function verdictSubtitle(d: StoreSubmissionDetailResponse): string | undefined {
  const sub = d.sub
  const llm = (sub.llm_findings ?? {}) as { summary?: string; error?: string }
  switch (sub.status) {
    case 'approved':
      return 'Passed every check.'
    case 'overridden': {
      const who = d.override_email || sub.override_by || 'an admin'
      return sub.override_reason
        ? `Published by ${who} despite the checks: ${truncate(sub.override_reason, 160)}`
        : `Published by ${who} despite the checks.`
    }
    case 'blocked_inline': {
      const failed = failedChecks(sub)
      return failed.length > 0 ? `The ${failed.join(' and ')} failed.` : 'An upload check failed.'
    }
    case 'blocked_llm':
      return llm.summary
        ? `The LLM security review blocked it: ${truncate(llm.summary, 160)}`
        : 'The LLM security review blocked it.'
    case 'review_error':
      return llm.error
        ? `The LLM review did not finish: ${truncate(llm.error, 160)}`
        : 'The LLM review did not finish.'
    case 'unpublished':
      return 'This version is not live.'
    default:
      return undefined
  }
}

function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function headerFacts(d: StoreSubmissionDetailResponse): DetailHeader['facts'] {
  const sub = d.sub
  const facts: NonNullable<DetailHeader['facts']> = []
  if (d.submission_version_no)
    facts.push({
      label: 'Version',
      value: `v${d.submission_version_no}`,
      hint: !d.entity_version_no
        ? undefined
        : d.entity_version_no === d.submission_version_no
          ? 'The current version'
          : `Superseded — the current version is v${d.entity_version_no}`,
    })
  facts.push({
    label: 'Submitter',
    value: (
      <a href={`/admin/store/submissions?submitter=${encodeURIComponent(sub.submitter_id)}`}>
        {sub.submitter_email || sub.submitter_id}
      </a>
    ),
  })
  if (sub.updated_at) {
    facts.push({
      label: 'Last update',
      value: relativeTime(sub.updated_at, Date.now()),
      hint: fmtUtc(sub.updated_at),
    })
  }
  if (sub.file_size) facts.push({ label: 'Bundle size', value: fmtSize(sub.file_size) })
  const reviewedBy = sub.reviewed_by_model
    ? sub.reviewed_by_model
    : sub.status === 'pending_llm' || sub.status === 'pending_inline'
      ? 'In progress'
      : sub.status === 'blocked_inline'
        ? 'Skipped, checks failed first'
        : sub.status === 'approved'
          ? 'No model review'
          : undefined
  if (reviewedBy) facts.push({ label: 'Reviewed by', value: reviewedBy })
  return facts
}

export function submissionHeader(
  d: StoreSubmissionDetailResponse,
  { openOverride, confirm }: HeaderHandlers,
): DetailHeader {
  const sub = d.sub
  const retry = canRetry(d)
  const rescan = canRescan(sub)
  const menu: OverflowMenuItem[] = []
  if (retry && rescan) menu.push({ label: 'Rescan', onSelect: () => confirm('rescan') })
  if (canDownloadBundle(sub)) {
    menu.push({
      label: 'Download bundle',
      href: `/api/admin/store/submissions/${encodeURIComponent(sub.id)}/bundle.zip`,
    })
  }
  if (d.submission_delete_scope === 'elsewhere' && d.entity_manage_url) {
    menu.push({ label: 'Manage this item', href: d.entity_manage_url })
  }
  if (d.submission_delete_scope === 'item' || d.submission_delete_scope === 'record') {
    menu.push({
      label:
        d.submission_delete_scope === 'item'
          ? 'Delete this upload and its item'
          : 'Delete submission record',
      danger: true,
      onSelect: () => confirm('delete'),
    })
  }
  return {
    eyebrow: `${capitalize(sub.type || 'item')} submission`,
    title: `${storeDisplayName(sub.name)}${d.submission_version_no ? ` v${d.submission_version_no}` : ''}`,
    subtitle: verdictSubtitle(d),
    back: { href: '/admin/store/submissions', label: 'All submissions' },
    status: verdictStatus(d),
    facts: headerFacts(d),
    primaryAction: canOverride(d) ? (
      <Button title="Approve this submission despite its blocked verdict" onClick={openOverride}>
        Override & approve
      </Button>
    ) : undefined,
    secondaryAction: retry ? (
      <Button
        variant="secondary"
        title="Retry the automated LLM review"
        onClick={() => confirm('retry')}
      >
        Retry review
      </Button>
    ) : rescan ? (
      <Button
        variant="secondary"
        title="Re-run review checks against current rules"
        onClick={() => confirm('rescan')}
      >
        Rescan
      </Button>
    ) : undefined,
    menu,
  }
}
