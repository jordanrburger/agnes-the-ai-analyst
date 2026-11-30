import type { WorkflowRun } from './types'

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
