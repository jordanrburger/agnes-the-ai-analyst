import type { FlowProblem } from '../../../patterns/flowLayout'
import { pluralize } from '../../../patterns/pluralize'
import type { DiagramModel } from '../diagram'
import type { WorkflowCheck } from '../types'

const STEP_PATH = /^do\.([A-Za-z0-9_]+)(?:\.|$)/

export function readinessByStep(
  checks: readonly WorkflowCheck[] | undefined,
): Map<string, WorkflowCheck[]> {
  const out = new Map<string, WorkflowCheck[]>()
  for (const check of checks ?? []) {
    if (check.status !== 'red') continue
    const named = (check.steps ?? []).map((step) => step.id)
    const fromPath = STEP_PATH.exec(check.path ?? '')?.[1]
    for (const id of named.length > 0 ? named : fromPath ? [fromPath] : [])
      out.set(id, [...(out.get(id) ?? []), check])
  }
  return out
}

export function withReadinessMarks(
  model: DiagramModel,
  marks: Record<string, FlowProblem>,
  byStep: ReadonlyMap<string, readonly WorkflowCheck[]>,
): Record<string, FlowProblem> {
  if (byStep.size === 0) return marks
  const counts = new Map<string, number>()
  for (const [step, checks] of byStep) {
    for (const [node, meta] of model.info) {
      if (meta.stepKey !== step || meta.gate) continue
      counts.set(node, (counts.get(node) ?? 0) + checks.length)
      break
    }
  }
  const out = { ...marks }
  for (const [node, extra] of counts) {
    const count = (out[node]?.count ?? 0) + extra
    out[node] = { count, label: pluralize(count, 'problem') }
  }
  return out
}
