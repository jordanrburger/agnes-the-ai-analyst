import type { ThinkingMoment } from '../../patterns/motion'
import type { ToolPart } from './model'
import type { Segment } from './segments'
import { progressLine } from './steps'

const STATUS_MAX = 80

export const writtenStatus = (description: unknown): string => {
  if (typeof description !== 'string') return ''
  const line = description.trim().replace(/[.…\s]+$/, '')
  return line && line.length <= STATUS_MAX && !line.includes('\n') ? line : ''
}

export const updateKeys = (segments: readonly Segment[]): ReadonlySet<string> => {
  const lastSteps = segments.reduce(
    (last, segment, index) => (segment.kind === 'steps' ? index : last),
    -1,
  )
  const firstDecision = segments.findIndex((segment) => segment.kind === 'decision')
  const bound = firstDecision === -1 ? lastSteps : Math.min(lastSteps, firstDecision)
  return new Set(
    segments.flatMap((segment, index) =>
      segment.kind === 'text' && index < bound ? [segment.key] : [],
    ),
  )
}

export interface LiveStatus {
  label: string
  moment: ThinkingMoment
}

export const liveStatus = (parts: readonly ToolPart[], writing: boolean): LiveStatus => {
  if (parts.some((part) => part.state === 'input-available'))
    return { label: progressLine(parts, true, 0, true), moment: 'searching' }
  if (writing) return { label: 'Writing…', moment: 'writing' }
  return { label: 'Thinking…', moment: 'thinking' }
}

export const heldKeys = (segments: readonly Segment[]): ReadonlySet<string> => {
  const lastOther = segments.reduce(
    (last, segment, index) => (segment.kind === 'text' ? last : index),
    -1,
  )
  return new Set(segments.slice(lastOther + 1).map((segment) => segment.key))
}
