import type { NoteAction, NoteItem } from '../../patterns'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { stepLabel } from './present'
import { groupChecks, isDisclosureRow } from './readiness'
import type { RunFailure } from './runs'
import type { WorkflowCheck, WorkflowRun } from './types'

export interface FailedStreak {
  count: number
  runId: string
}

const FAILED = new Set(['failed', 'rejected'])

function startedAt(run: WorkflowRun): number {
  return new Date(run.started_at ?? run.created_at).getTime()
}

export function failedStreak(
  rows: readonly WorkflowRun[] | undefined,
  activationId?: string | null,
): FailedStreak | null {
  const live = [...(rows ?? [])]
    .filter(
      (run) =>
        run.mode !== 'test' && (activationId === undefined || run.activation_id === activationId),
    )
    .sort((a, b) => startedAt(b) - startedAt(a))
  const newest = live[0]
  if (!newest || !FAILED.has(newest.state)) return null
  const settled = live.findIndex((run) => !FAILED.has(run.state))
  return { count: settled === -1 ? live.length : settled, runId: newest.id }
}

export function failedStreakTitle(streak: FailedStreak): string {
  return streak.count === 1
    ? 'The last run failed'
    : `The last ${pluralize(streak.count, 'live run')} failed`
}

export function pausedAfterFailures(
  paused: { reason: string; deputy_name?: string | null } | null | undefined,
  streak: FailedStreak | null,
): string | null {
  if (!paused || paused.deputy_name || paused.reason !== 'failure_threshold' || !streak) return null
  return streak.count === 1
    ? 'Paused after the last run failed'
    : `Paused after the last ${pluralize(streak.count, 'live run')} failed`
}

function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`
}

export function failedRunAsk(streak: FailedStreak, failure: RunFailure | null): string {
  const runs =
    streak.count === 1
      ? `The last run failed (run ${streak.runId}).`
      : `The last ${pluralize(streak.count, 'live run')} failed in a row; the newest is run ${streak.runId}.`
  const where = failure?.step ? `Step '${failure.step}' failed` : 'It failed'
  const code = failure?.code ? ` with code ${failure.code}` : ''
  const why = failure?.reason ? `: ${failure.reason}` : ''
  return [
    runs,
    ...(failure && (failure.step || failure.code || failure.reason)
      ? [sentence(`${where}${code}${why}`)]
      : []),
    'Find the cause and propose a fix to the definition.',
  ].join(' ')
}

export const AGENT_CHANGED_TITLE = 'An agent was edited since this version was activated'

export function agentChangedDetail(
  changes: readonly { step: string; agent_name?: string | null; agent_gone?: boolean }[],
): string {
  const parts = changes.map((change) => {
    const label = stepLabel(change.step, {})
    return change.agent_gone
      ? `${label} lost its agent.`
      : `${label} uses agent ${change.agent_name ?? 'unnamed'}, which was edited.`
  })
  return `${parts.join(' ')} The active version stops there until it is activated again.`
}

export function waitingTitle(count: number): string {
  return `${pluralize(count, 'approval or task', 'approvals or tasks')} ${pluralWord(count, 'waits', 'wait')} for you`
}

export const SHOWN_CHECKS = 2

export function moreChecksTitle(count: number): string {
  return `${pluralize(count, 'more check')} ${pluralWord(count, 'needs', 'need')} attention`
}

export const PAUSED_CHECK = 'workflow_paused'

export function redChecks(
  checks: readonly WorkflowCheck[] | undefined,
  pauseShown = false,
): WorkflowCheck[] {
  return groupChecks(
    (checks ?? []).filter(
      (check) =>
        check.status === 'red' &&
        !isDisclosureRow(check) &&
        !(pauseShown && check.code === PAUSED_CHECK),
    ),
  )
}

function stepLabels(check: WorkflowCheck): string[] {
  return (check.steps ?? []).map((step) => step.label).filter((label) => label !== '')
}

export function redCheckTitle(check: WorkflowCheck): string {
  const labels = stepLabels(check)
  return labels.length > 0 ? `${labels.join(', ')}: ${check.message}` : check.message
}

export function redCheckKey(check: WorkflowCheck): string {
  return `readiness-${check.code}-${check.subject ?? ''}-${check.path}`
}

export function designerFixText(check: WorkflowCheck): string {
  const labels = stepLabels(check)
  return [
    `Readiness found a problem${labels.length > 0 ? ` in ${labels.join(', ')}` : ''}: ${check.message}`,
    check.fix_text ?? '',
    'Please fix it in the definition.',
  ]
    .filter((part) => part !== '')
    .join(' ')
}

export function noteRow({
  actions,
  ...row
}: Omit<NoteItem, 'action' | 'secondary' | 'more'> & {
  actions: readonly NoteAction[]
}): NoteItem {
  const [action, secondary, ...more] = actions
  return { ...row, action, secondary, ...(more.length > 0 ? { more } : {}) }
}
