import {
  FINISHED_WORD,
  runStatus,
  STATUS_WORDS,
  type StatusTone,
  type StripFact,
} from '../../patterns'
import { durationText } from '../../patterns/moment'
import { humanize } from './present'
import type {
  NextSchedule,
  RunActivity,
  RunBudget,
  RunConsole,
  RunInvocation,
  RunsSummary,
  RunStep,
  WorkflowRun,
} from './types'
import { pluralize } from '../../patterns/pluralize'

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

type StepLike = Pick<RunStep, 'state'> & { decision?: RunStep['decision'] }

export function stepState(step: StepLike): string {
  return step.state === 'failed' && step.decision?.cancelled === true ? 'cancelled' : step.state
}

export function stepMark(step: StepLike): Mark {
  switch (stepState(step)) {
    case 'pending':
    case 'skipped':
      return { tone: 'stopped', label: STATUS_WORDS.stopped }
    case 'succeeded':
      return { tone: 'stopped', label: FINISHED_WORD }
    default:
      return runMark({ state: stepState(step), cancel_requested_at: null })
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

export function runRowNote(run: Pick<WorkflowRun, 'state'>): string | null {
  if (run.state === 'failed') return 'Open the run to see why.'
  return runNote(run)
}

export function modeLabel(run: Pick<WorkflowRun, 'mode'>): string {
  return run.mode === 'test' ? 'Test run' : 'Live run'
}

export function triggerLabel(kind: string): string {
  switch (kind) {
    case 'manual':
      return 'By hand'
    case 'schedule':
      return 'Schedule'
    case 'webhook':
      return 'Webhook'
    case 'nested':
      return 'Another workflow'
    case 'rerun':
      return 'Run again from a step'
    case 'form':
      return 'Form'
    case 'replay':
      return 'Replay'
    default:
      return kind
  }
}

const BRANCH_SEGMENT = /([^/[~]+)(?:~(\d+)|\[(\d+)\])\//g

function repeatWords(branch: string): string[] {
  const words: string[] = []
  let rest = branch
  for (const match of branch.matchAll(BRANCH_SEGMENT)) {
    if (match[2] !== undefined) words.push(`round ${Number(match[2]) + 1}`)
    else words.push(`item ${Number(match[3]) + 1}`)
    rest = rest.replace(match[0], '')
  }
  const named = rest.replace(/\/+$/, '')
  if (named) words.push(`branch ${named}`)
  return words
}

export function stepPathText(step: Pick<RunStep, 'step_path' | 'branch'>): string {
  return `${step.branch}${step.step_path}`
}

export function stepName(step: Pick<RunStep, 'step_path' | 'branch' | 'iteration'>): string {
  const words = step.branch
    ? repeatWords(step.branch)
    : step.iteration > 0
      ? [`round ${step.iteration + 1}`]
      : []
  return [humanize(step.step_path), ...words].join(' · ')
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

export type PlannedTestAction =
  | { kind: 'action'; content: Record<string, unknown> }
  | { kind: 'too_large'; bytes: number | null; hash: string | null }

export function plannedAction(step: Pick<RunStep, 'decision'>): PlannedTestAction | null {
  const raw: unknown = step.decision?.planned
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) return null
  const planned = raw as Record<string, unknown>
  if (planned.too_large === true) {
    return {
      kind: 'too_large',
      bytes: typeof planned.bytes === 'number' ? planned.bytes : null,
      hash: typeof planned.payload_hash === 'string' ? planned.payload_hash : null,
    }
  }
  if (!('payload' in planned)) return null
  return { kind: 'action', content: planned }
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

export function runElapsed(
  run: Pick<WorkflowRun, 'started_at' | 'finished_at'>,
  now: Date,
): string {
  if (!run.started_at) return 'not started'
  const start = new Date(run.started_at).getTime()
  if (run.finished_at) return `took ${durationText(new Date(run.finished_at).getTime() - start)}`
  return `running for ${durationText(Math.max(0, now.getTime() - start))}`
}

export function startedBy(
  run: Pick<WorkflowRun, 'trigger_kind' | 'initiator_name' | 'initiator_user_id'>,
): string {
  const who = run.initiator_name ?? (run.initiator_user_id ? 'A person' : null)
  switch (run.trigger_kind) {
    case 'schedule':
    case 'webhook':
    case 'nested':
      return triggerLabel(run.trigger_kind)
    case 'rerun':
      return who ? `${who}, run again` : 'Run again'
    case 'replay':
      return who ? `${who}, replay` : 'Replay'
    case 'manual':
      return who ? `${who}, by hand` : triggerLabel('manual')
    case 'form':
      return who ? `${who}, from the form` : 'Form'
    default:
      return who ?? triggerLabel(run.trigger_kind)
  }
}

export function money(value: string): string {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return `$${value}`
  if (amount <= 0 || amount >= 1) return `$${amount.toFixed(2)}`
  const precise = amount.toFixed(4).replace(/0+$/, '')
  const decimals = precise.split('.')[1] ?? ''
  return `$${decimals.length < 2 ? amount.toFixed(2) : precise}`
}

const RESERVED_NOTE = 'includes money set aside'

export function summaryFacts(summary: RunsSummary): StripFact[] {
  return [
    { label: 'Runs', value: String(summary.runs) },
    { label: 'Steps run', value: String(summary.steps_executed) },
    {
      label: 'Total cost',
      value: summary.includes_reserved
        ? `${money(summary.total_usd)} · ${RESERVED_NOTE}`
        : money(summary.total_usd),
      hint: summary.includes_reserved
        ? 'The cost of the runs started in this period. Includes money set aside for steps that are still running or whose outcome is not known yet.'
        : 'The cost of the runs started in this period.',
    },
    {
      label: 'Average per run',
      value:
        summary.average_usd == null
          ? '—'
          : summary.includes_reserved
            ? `${money(summary.average_usd)} · ${RESERVED_NOTE}`
            : money(summary.average_usd),
    },
  ]
}

export function budgetText(budget: RunBudget | null | undefined): string | null {
  if (!budget) return null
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
    case 'due':
      return 'Due now, starts at the next check'
    default:
      return null
  }
}

export function progressText(progress: RunConsole['progress'], elapsed: string): string {
  const finished = pluralize(progress.finished, 'step finished', 'steps finished')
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
  const where = item.step_path
    ? `: ${stepName({ step_path: item.step_path, branch: item.branch ?? '', iteration: 0 })}`
    : ''
  switch (item.kind) {
    case 'run_finished':
      return `Run ${item.state === 'succeeded' ? FINISHED_WORD.toLowerCase() : runMark({ state: item.state ?? '', cancel_requested_at: null }).label.toLowerCase()}`
    case 'step_finished':
      return `Step ${stepMark({ state: item.state ?? '' }).label.toLowerCase()}${where}${item.attempts && item.attempts > 1 ? ` after ${item.attempts} attempts` : ''}`
    case 'approval_decided':
      return `Approval ${item.state === 'rejected' ? 'refused' : 'approved'}${where}`
    case 'approval_escalated':
      return `Approval handed to a person${where}`
    case 'receipt_event':
      return `Receipt: ${receiptWord(item.state ?? '')}${where}`
    default:
      return `${MILESTONES[item.kind] ?? item.kind}${where}`
  }
}
