import { FINISHED_WORD, runStatus, STATUS_WORDS, type StatusTone } from '../../patterns'
import type {
  NextSchedule,
  RunActivity,
  RunBudget,
  RunConsole,
  RunInvocation,
  RunStep,
  WorkflowRun,
} from './types'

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

const MINUTE_MS = 60_000
const HOUR_MS = 60 * MINUTE_MS
const DAY_MS = 24 * HOUR_MS

export function spanText(ms: number): string {
  if (ms < MINUTE_MS) return 'under a minute'
  if (ms < HOUR_MS) return `${Math.floor(ms / MINUTE_MS)} min`
  if (ms < DAY_MS) {
    const minutes = Math.floor((ms % HOUR_MS) / MINUTE_MS)
    return minutes > 0
      ? `${Math.floor(ms / HOUR_MS)} h ${minutes} min`
      : `${Math.floor(ms / HOUR_MS)} h`
  }
  const hours = Math.floor((ms % DAY_MS) / HOUR_MS)
  return hours > 0 ? `${Math.floor(ms / DAY_MS)} d ${hours} h` : `${Math.floor(ms / DAY_MS)} d`
}

export function runElapsed(
  run: Pick<WorkflowRun, 'started_at' | 'finished_at'>,
  now: Date,
): string {
  if (!run.started_at) return 'not started'
  const start = new Date(run.started_at).getTime()
  if (run.finished_at) return `took ${spanText(new Date(run.finished_at).getTime() - start)}`
  return `running for ${spanText(Math.max(0, now.getTime() - start))}`
}

export function startedBy(
  run: Pick<WorkflowRun, 'trigger_kind' | 'initiator_name' | 'initiator_user_id'>,
): string {
  switch (run.trigger_kind) {
    case 'schedule':
      return 'Schedule'
    case 'nested':
      return 'Another workflow'
    case 'rerun':
      return 'Run again'
    default:
      return (
        run.initiator_name ?? (run.initiator_user_id ? 'A person' : triggerLabel(run.trigger_kind))
      )
  }
}

export function budgetText(budget: RunBudget | null | undefined): string | null {
  if (!budget) return null
  const money = (value: string) => `$${Number(value).toFixed(Number(value) < 1 ? 4 : 2)}`
  return budget.includes_reserved
    ? `Budget accounted ${money(budget.accounted_usd)}, of which ${money(budget.reserved_usd)} is reserved and not yet final`
    : `Budget accounted ${money(budget.accounted_usd)}`
}

export function scheduleNote(schedule: NextSchedule | null | undefined): string | null {
  switch (schedule?.status) {
    case 'paused':
      return 'Paused, so nothing starts until it is resumed'
    case 'inactive':
      return 'No version is active'
    case 'previous_open':
      return 'The previous scheduled run is still open, so the next one waits'
    default:
      return null
  }
}

export function progressText(progress: RunConsole['progress'], elapsed: string): string {
  const finished =
    progress.finished === 1 ? '1 step finished' : `${progress.finished} steps finished`
  const now =
    progress.current.length > 0
      ? `, now: ${progress.current.map((name) => name.replace(/_/g, ' ')).join(', ')}`
      : ''
  return `${finished}${now}, ${elapsed}`
}

const MILESTONES: Record<string, string> = {
  run_created: 'Run created',
  run_started: 'Run started',
  cancel_requested: 'Stop requested',
  step_started: 'Step started',
  approval_requested: 'Approval requested',
  task_opened: 'Task opened',
  task_answered: 'Task answered',
  action_sent: 'Action sent',
}

export function milestoneText(item: RunActivity): string {
  const where = item.step_path ? `: ${item.step_path}` : ''
  switch (item.kind) {
    case 'run_finished':
      return `Run ${item.state === 'succeeded' ? FINISHED_WORD.toLowerCase() : runMark({ state: item.state ?? '', cancel_requested_at: null }).label.toLowerCase()}`
    case 'step_finished':
      return `Step ${stepMark({ state: item.state ?? '' }).label.toLowerCase()}${where}${item.attempts && item.attempts > 1 ? ` after ${item.attempts} attempts` : ''}`
    case 'approval_decided':
      return `Approval ${item.state === 'approved' ? 'approved' : item.state === 'rejected' ? 'refused' : (item.state ?? 'decided')}${where}`
    case 'receipt_event':
      return `Receipt: ${receiptWord(item.state ?? '')}${where}`
    default:
      return `${MILESTONES[item.kind] ?? item.kind}${where}`
  }
}
