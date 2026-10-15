import { LoaderCircleIcon, OctagonAlertIcon, TriangleAlertIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { SETTLED_TONES, STATUS_COLOUR, STATUS_WORDS, type StatusTone } from './statusWords'

function markFor(tone: StatusTone, px: number): ReactNode {
  switch (tone) {
    case 'needs-you':
    case 'stuck':
      return <TriangleAlertIcon aria-hidden size={px} className="status-mark__shape" />
    case 'failed':
      return <OctagonAlertIcon aria-hidden size={px} className="status-mark__shape" />
    case 'running':
      return (
        <LoaderCircleIcon aria-hidden size={px} className="status-mark__shape status-mark__spin" />
      )
    case 'found':
      return <span aria-hidden className="status-mark__dot" />
    default:
      return null
  }
}

export interface StatusMarkProps {
  tone: StatusTone
  label?: string
  size?: 'sm' | 'md'
  quiet?: boolean
  compact?: boolean
  bare?: boolean
  className?: string
}

export function StatusMark({
  tone,
  label,
  size = 'sm',
  quiet = false,
  compact = false,
  bare = false,
  className,
}: StatusMarkProps) {
  if (quiet && SETTLED_TONES.has(tone)) return null
  const word = label ?? STATUS_WORDS[tone]
  const colour = STATUS_COLOUR[tone]
  const mark = markFor(tone, size === 'md' && !compact && !bare ? 15 : 13)
  const boxed = ['status-mark', 'status-mark--compact', className].filter(Boolean).join(' ')
  if (bare) {
    if (!mark) return null
    return (
      <span className={boxed} data-tone={tone} data-colour={colour} aria-hidden>
        <span className="status-mark__box">{mark}</span>
      </span>
    )
  }
  if (compact && (mark || tone === 'nothing-new')) {
    return (
      <span className={boxed} data-tone={tone} data-colour={colour} title={word}>
        <span className="status-mark__box">{mark}</span>
        <span className="status-mark__word">{word}</span>
      </span>
    )
  }
  return (
    <span
      className={['status-mark', className].filter(Boolean).join(' ')}
      data-tone={tone}
      data-size={size}
      data-colour={colour}
    >
      {mark}
      <span className="status-mark__label">{word}</span>
    </span>
  )
}
