import type { WorkflowRun } from './types'

const remembered = new Map<string, string>()

export function rememberRun(workflowId: string, runId: string): void {
  remembered.set(workflowId, runId)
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

export function hrefWithRun(pathname: string, searchStr: string, runId: string | null): string {
  const params = new URLSearchParams(searchStr)
  if (runId === null) params.delete('run')
  else params.set('run', runId)
  const rest = params.toString()
  return rest ? `${pathname}?${rest}` : pathname
}
