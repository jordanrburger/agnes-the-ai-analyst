import { bootSwitchOn } from './bootSwitch'
import type { Segment } from './segments'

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

export const WRITING = 'Writing…'

export const heldKey = (segments: readonly Segment[]): string | null => {
  const last = segments.at(-1)
  return last?.kind === 'text' ? last.key : null
}
