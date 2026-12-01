import { isOpen } from './runs'
import type { WorkflowRun } from './types'

const remembered = new Map<string, string>()

export function rememberRun(workflowId: string, runId: string): void {
  remembered.set(workflowId, runId)
}

export function forgetRun(workflowId: string, runId: string): void {
  if (remembered.get(workflowId) === runId) remembered.delete(workflowId)
}

export function rememberedRun(workflowId: string): string | undefined {
  return remembered.get(workflowId)
}

function newest(runs: readonly WorkflowRun[]): WorkflowRun | undefined {
  return runs.reduce<WorkflowRun | undefined>(
    (best, run) =>
      best === undefined ||
      (run.started_at ?? run.created_at) > (best.started_at ?? best.created_at)
        ? run
        : best,
    undefined,
  )
}

export function newestRun(runs: readonly WorkflowRun[] | undefined): WorkflowRun | undefined {
  if (!runs) return undefined
  return newest(runs.filter((run) => run.mode !== 'test')) ?? newest(runs)
}

export function openRun(runs: readonly WorkflowRun[] | undefined): WorkflowRun | undefined {
  if (!runs) return undefined
  const open = runs.filter((run) => isOpen(run))
  return newest(open.filter((run) => run.mode !== 'test')) ?? newest(open)
}

export function runToShow(
  workflowId: string,
  runs: readonly WorkflowRun[] | undefined,
): string | undefined {
  return rememberedRun(workflowId) ?? openRun(runs)?.id ?? newestRun(runs)?.id
}
