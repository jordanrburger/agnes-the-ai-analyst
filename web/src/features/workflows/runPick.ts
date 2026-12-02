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

type Pickable = Pick<WorkflowRun, 'id' | 'mode' | 'created_at' | 'started_at'>

export function orderWaiting(
  runIds: readonly string[],
  runs: readonly Pickable[] | undefined,
): string[] {
  const byId = new Map((runs ?? []).map((run) => [run.id, run]))
  const stamp = (id: string) => {
    const run = byId.get(id)
    return run ? (run.started_at ?? run.created_at) : ''
  }
  const live = (id: string) => (byId.get(id)?.mode === 'test' ? 1 : 0)
  return [...runIds].sort((a, b) => live(a) - live(b) || (stamp(a) < stamp(b) ? 1 : -1))
}

export function runToShow(
  workflowId: string,
  runs: readonly WorkflowRun[] | undefined,
  waitingRunId?: string,
): string | undefined {
  return rememberedRun(workflowId) ?? waitingRunId ?? openRun(runs)?.id ?? newestRun(runs)?.id
}
