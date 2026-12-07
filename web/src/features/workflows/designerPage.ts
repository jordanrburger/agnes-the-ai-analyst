import type { DesignerAbout } from './DesignerBubble'
import { runName } from './RunStrip'
import { runMark } from './runs'
import type { RunInvocation, RunStep, WorkflowRun, WorkflowRunDetail } from './types'

export const PAGE_TABS = [
  'diagram',
  'readiness',
  'runs',
  'approvals',
  'definition',
  'settings',
] as const

export type PageTab = (typeof PAGE_TABS)[number]

export interface PageContext {
  tab: PageTab
  run_id?: string
  version?: number
  summary?: string
}

export interface PageAbout {
  about: DesignerAbout
  context: PageContext
}

export const SUMMARY_MAX = 8000
const RECENT_RUNS = 10

export function pageTab(raw: unknown): PageTab {
  return PAGE_TABS.find((tab) => tab === raw) ?? 'diagram'
}

function clipped(lines: readonly string[]): string {
  const text = lines.join('\n')
  return text.length > SUMMARY_MAX ? `${text.slice(0, SUMMARY_MAX - 1)}…` : text
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function stepLine(step: RunStep): string {
  const decision = step.decision ?? {}
  const error = text(decision.error)
  const code = text(decision.error_code)
  const marks = [
    decision.rejected === true ? 'rejected' : '',
    decision.cancelled === true ? 'stopped by the run' : '',
  ].filter(Boolean)
  const why = error ? `: ${error}${code ? ` (${code})` : ''}` : ''
  return `- step ${step.step_path}: ${step.state}${marks.length > 0 ? ` (${marks.join(', ')})` : ''}${why}`
}

function approvalLines(invocations: readonly RunInvocation[], steps: readonly RunStep[]): string[] {
  const paths = new Map(steps.map((step) => [step.id, step.step_path]))
  return invocations.flatMap((invocation) =>
    (invocation.approvals ?? []).map((approval) => {
      const step = (invocation.step_run_id && paths.get(invocation.step_run_id)) || 'a step'
      const via = approval.decided_via ? ` via ${approval.decided_via}` : ''
      const reason = approval.decision_reason ? `: ${approval.decision_reason}` : ''
      const code = approval.decision_code ? ` (${approval.decision_code})` : ''
      return `- approval of ${step}, stage ${approval.stage} (${approval.policy}): ${approval.state}${via}${reason}${code}`
    }),
  )
}

export function runSummary(detail: WorkflowRunDetail): string {
  const run = detail.run
  const steps = detail.steps as unknown as RunStep[]
  const invocations = detail.invocations as unknown as RunInvocation[]
  const lines = [
    `Run ${run.id} (${run.mode}): ${run.state}${run.error ? `, ${run.error}` : ''}`,
    ...(run.started_at
      ? [`Started ${run.started_at}${run.finished_at ? `, finished ${run.finished_at}` : ''}`]
      : []),
    ...(steps.length > 0 ? ['Steps:', ...steps.map(stepLine)] : []),
  ]
  const approvals = approvalLines(invocations, steps)
  return clipped(approvals.length > 0 ? [...lines, 'Approvals:', ...approvals] : lines)
}

export function runsSummary(runs: readonly WorkflowRun[]): string {
  if (runs.length === 0) return 'No runs yet.'
  return clipped([
    `The ${Math.min(runs.length, RECENT_RUNS)} newest runs:`,
    ...runs
      .slice(0, RECENT_RUNS)
      .map(
        (run) =>
          `- ${run.id} (${run.mode}): ${run.state}, started ${run.started_at ?? run.created_at}${run.error ? `, ${run.error}` : ''}`,
      ),
  ])
}

const lower = (text: string): string => text.charAt(0).toLowerCase() + text.slice(1)

export function pageAbout({
  tab,
  runId,
  run,
  runs,
  version,
  head,
  shownVersion = null,
  now = new Date(),
}: {
  tab: PageTab
  runId: string | null
  run: WorkflowRunDetail | undefined
  runs: readonly WorkflowRun[] | undefined
  version: number | null
  head: number | null
  shownVersion?: number | null
  now?: Date
}): PageAbout | null {
  switch (tab) {
    case 'diagram':
      return { about: { name: 'design', title: 'the design' }, context: { tab } }
    case 'runs': {
      if (runId) {
        const waits = run
          ? (run.steps as unknown as RunStep[]).flatMap((step) =>
              step.waits_for ? [step.waits_for] : [],
            )
          : []
        const held = waits.find((wait) => wait.you) ?? waits[0]
        const word = held
          ? `waiting for ${held.you ? 'you' : (held.name ?? 'someone')}`
          : run
            ? runMark(run.run).label.toLowerCase()
            : ''
        const title = run ? `${lower(runName(run.run, now))} (${word})` : 'this run'
        return {
          about: { name: `run:${runId}`, title },
          context: { tab, run_id: runId, ...(run ? { summary: runSummary(run) } : {}) },
        }
      }
      return {
        about: { name: 'runs', title: 'runs' },
        context: { tab, ...(runs ? { summary: runsSummary(runs) } : {}) },
      }
    }
    case 'readiness':
      return {
        about: {
          name: `readiness:${version ?? ''}`,
          title: version ? `readiness of version ${version}` : 'readiness',
        },
        context: { tab, ...(version ? { version } : {}) },
      }
    case 'definition': {
      const shown = shownVersion ?? head
      const older = shown !== null && head !== null && shown < head
      return {
        about: {
          name: `definition:${shown ?? ''}`,
          title: shown ? `version ${shown}${older ? ' (not the newest)' : ''}` : 'definition',
        },
        context: { tab, ...(shown ? { version: shown } : {}) },
      }
    }
    case 'approvals':
      return {
        about: { name: 'approvals', title: 'what waits for you' },
        context: { tab },
      }
    case 'settings':
      return { about: { name: 'settings', title: 'settings' }, context: { tab } }
  }
}
