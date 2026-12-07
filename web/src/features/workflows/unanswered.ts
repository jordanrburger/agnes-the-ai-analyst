import { findBody } from './passes'
import { stepKind } from './present'
import type { Definition, RunStep } from './types'

const ASKS = new Set(['running', 'pending', 'queued', 'failed', 'cancelled'])

export function unansweredSteps(
  steps: readonly RunStep[],
  definition: Definition | null | undefined,
): string[] {
  const out = new Set<string>()
  for (const step of steps) {
    if (step.state === 'succeeded') continue
    if (step.waits_for != null) {
      out.add(step.step_path)
      continue
    }
    if (!definition || !ASKS.has(step.state)) continue
    const body = findBody(definition, step.step_path)
    if (body && (stepKind(body) === 'human' || body.approval !== undefined)) out.add(step.step_path)
  }
  return [...out]
}
