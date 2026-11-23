import { bootSwitchOn } from './bootSwitch'
import type { ThinkingMoment } from '../../patterns/motion'
import type { ToolPart } from './model'
import type { Segment } from './segments'
import { progressLine } from './steps'

export const textingStyleOn = (): boolean => bootSwitchOn('texting_style')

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
  return new Set(
    segments.flatMap((segment, index) =>
      segment.kind === 'text' && index < lastSteps ? [segment.key] : [],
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

export const heldKey = (segments: readonly Segment[]): string | null => {
  const last = segments.at(-1)
  return last?.kind === 'text' ? last.key : null
}
