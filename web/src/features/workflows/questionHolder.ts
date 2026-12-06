import type { FlowLane } from '../../patterns/flowLayout'
import type { RunStep } from './types'

export function heldBy(
  lane: FlowLane | undefined,
  step: RunStep | null | undefined,
): FlowLane | undefined {
  const wait = step?.waits_for
  if (!lane || wait?.kind !== 'question' || !wait.name) return lane
  return { ...lane, label: wait.name }
}
