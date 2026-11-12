import type { StackCandidate } from './addCommand'
import { pluralize } from '../../patterns/pluralize'

export const GAP_INTRO =
  "I can't answer that yet — your Stack is empty. But I know what I'd need. Here's what I'd add so I can help with this and questions like it:"

export const gapCandidates = (items: readonly StackCandidate[]): StackCandidate[] => {
  if (items.some((item) => item.in_stack)) return []
  return items.filter((item) => !item.in_stack).slice(0, 4)
}

export const gapReason = (item: StackCandidate) =>
  item.resource_type === 'memory_domain'
    ? 'domain rules and definitions to ground my answers'
    : "the data I'd query to answer questions like this"

export const gapDone = (added: number) =>
  `Done — added ${pluralize(added, 'package')} to your Stack. Now let me answer what you actually asked:`
