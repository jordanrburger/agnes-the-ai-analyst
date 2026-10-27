import { FINISHED_WORD, runStatus, STATUS_WORDS, type StatusTone } from '../../patterns'
import type { RunInvocation, RunStep, WorkflowRun } from './types'

const OPEN = new Set(['queued', 'running', 'waiting_for_approval', 'blocked', 'outcome_unknown'])
const SETTLED = new Set(['rejected', 'failed', 'cancelled', 'succeeded'])
const PREVIEW_LIMIT = 1200

export interface Mark {
  tone: StatusTone
  label: string
}

export function isOpen(run: Pick<WorkflowRun, 'state'>): boolean {
  return OPEN.has(run.state)
}

export function isSettled(run: Pick<WorkflowRun, 'state'>): boolean {
  return SETTLED.has(run.state)
}

export function canCancel(run: Pick<WorkflowRun, 'state' | 'cancel_requested_at'>): boolean {
  return isOpen(run) && !run.cancel_requested_at
}

export function runMark(run: Pick<WorkflowRun, 'state' | 'cancel_requested_at'>): Mark {
  if (isOpen(run) && run.cancel_requested_at) return { tone: 'running', label: 'Stopping' }
  switch (run.state) {
    case 'waiting_for_approval':
    case 'blocked':
    case 'outcome_unknown':
      return { tone: 'needs-you', label: STATUS_WORDS['needs-you'] }
    case 'rejected':
      return { tone: 'failed', label: STATUS_WORDS.failed }
    case 'succeeded':
      return { tone: 'stopped', label: FINISHED_WORD }
    default:
      return runStatus(run.state)
  }
}

export function stepMark(step: Pick<RunStep, 'state'>): Mark {
  switch (step.state) {
    case 'pending':
    case 'skipped':
      return { tone: 'stopped', label: STATUS_WORDS.stopped }
    case 'succeeded':
      return { tone: 'stopped', label: FINISHED_WORD }
    default:
      return runMark({ state: step.state, cancel_requested_at: null })
  }
}

export function runNote(run: Pick<WorkflowRun, 'state'>): string | null {
  switch (run.state) {
    case 'waiting_for_approval':
      return 'Waiting for someone to approve an action.'
    case 'blocked':
      return 'Stopped until something it needs is fixed.'
    case 'outcome_unknown':
      return 'Not sure the last action was sent. It is never sent again by itself.'
    case 'rejected':
      return 'An approval was refused or ran out.'
    default:
      return null
  }
}

export function modeLabel(run: Pick<WorkflowRun, 'mode'>): string {
  return run.mode === 'test' ? 'Test run' : 'Live run'
}

export function triggerLabel(kind: string): string {
  switch (kind) {
    case 'manual':
      return 'Started by hand'
    case 'schedule':
      return 'Schedule'
    case 'nested':
      return 'Started by another workflow'
    case 'rerun':
      return 'Run again from a step'
    default:
      return kind
  }
}

export function stepName(step: Pick<RunStep, 'step_path' | 'branch' | 'iteration'>): string {
  const parts = [step.step_path]
  if (step.branch) parts.push(`branch ${step.branch}`)
  if (step.iteration > 0) parts.push(`round ${step.iteration + 1}`)
  return parts.join(', ')
}

export function previewOf(value: unknown): string | null {
  if (value === null || value === undefined) return null
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  return text.length > PREVIEW_LIMIT ? `${text.slice(0, PREVIEW_LIMIT)}…` : text
}

export interface SimulatedReceipt {
  contract: string | null
  businessEventKey: string | null
}

export function simulatedReceipt(step: Pick<RunStep, 'decision'>): SimulatedReceipt | null {
  const receipt = step.decision?.receipt as Record<string, unknown> | undefined
  if (!receipt || receipt.label !== 'simulated') return null
  return {
    contract: typeof receipt.contract === 'string' ? receipt.contract : null,
    businessEventKey:
      typeof receipt.business_event_key === 'string' ? receipt.business_event_key : null,
  }
}

export function invocationsOf(invocations: RunInvocation[], step: Pick<RunStep, 'id'>) {
  return invocations.filter((invocation) => invocation.step_run_id === step.id)
}

const INVOCATION_WORDS: Record<string, string> = {
  planned: 'Planned',
  claimed: 'Claimed',
  sent: 'Sent',
  succeeded: 'Done',
  failed: 'Failed',
  outcome_unknown: 'Not sure it was sent',
  cancelled: 'Stopped',
}

const ATTEMPT_WORDS: Record<string, string> = {
  claimed: 'Claimed',
  sent: 'Sent',
  accepted: 'Accepted',
  rejected: 'Rejected',
  unknown: 'Not sure it was sent',
}

const RECEIPT_WORDS: Record<string, string> = {
  sent: 'Sent',
  accepted: 'Accepted',
  rejected: 'Rejected',
  unknown: 'Not sure it was sent',
  reconciled_accepted: 'Accepted after checking',
  reconciled_not_sent: 'Confirmed not sent',
}

export const invocationWord = (state: string) => INVOCATION_WORDS[state] ?? state
export const attemptWord = (state: string) => ATTEMPT_WORDS[state] ?? state
export const receiptWord = (state: string) => RECEIPT_WORDS[state] ?? state

export function listOrNone(names: string[]): string {
  return names.length > 0 ? names.join(', ') : 'None'
}
