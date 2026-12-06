import { ApiError } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import { isBlocking } from './readiness'
import type { WorkflowCheck } from './types'

const KNOWN: Record<string, string> = {
  feature_disabled: 'Workflows are not turned on here.',
  not_found: 'This workflow is not available to you.',
  not_a_workflow: 'This is not a workflow.',
  version_not_found: 'That version does not exist.',
  epoch_mismatch: 'Something changed while you were working. Reload the page and try again.',
  activation_conflict: 'Another change to this workflow happened at the same time. Try again.',
  workflow_paused: 'This workflow is paused.',
  active_changed: 'The active version changed since you reviewed it. Review the changes again.',
}

function detailOf(error: unknown): { error?: string; message?: string } | null {
  if (!(error instanceof ApiError)) return null
  const detail = error.detail
  return typeof detail === 'object' && detail !== null && !Array.isArray(detail)
    ? (detail as { error?: string; message?: string })
    : null
}

function notReadyReason(error: unknown): string | null {
  const detail = detailOf(error) as { error?: string; readiness?: { checks?: unknown } } | null
  if (detail?.error !== 'not_ready' || !Array.isArray(detail.readiness?.checks)) return null
  const first = (detail.readiness.checks as { status?: string; message?: string }[]).find(
    (c) => (c.status === 'red' || c.status === 'unknown') && c.message,
  )
  return first?.message ?? null
}

export function notReadyBlockers(error: unknown): WorkflowCheck[] {
  const detail = detailOf(error) as { error?: string; readiness?: { checks?: unknown } } | null
  if (detail?.error !== 'not_ready' || !Array.isArray(detail.readiness?.checks)) return []
  return (detail.readiness.checks as WorkflowCheck[]).filter(isBlocking)
}

export function workflowError(error: unknown): string {
  const reason = notReadyReason(error)
  if (reason) return `Not ready to activate: ${reason}`
  const detail = detailOf(error)
  if (detail?.message) return detail.message.charAt(0).toUpperCase() + detail.message.slice(1)
  if (detail?.error && KNOWN[detail.error]) return KNOWN[detail.error]!
  return humanError(error)
}

export function isForbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403
}

export function isRefused(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 403 || error.status === 404)
}

export function isNothingToSettle(error: unknown): boolean {
  return detailOf(error)?.error === 'nothing_to_settle'
}

export function isNotReady(error: unknown): boolean {
  return detailOf(error)?.error === 'not_ready'
}

export function isActiveChanged(error: unknown): boolean {
  return detailOf(error)?.error === 'active_changed'
}
