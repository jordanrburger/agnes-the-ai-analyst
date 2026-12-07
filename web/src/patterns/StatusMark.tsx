import {
  CircleCheckIcon,
  CircleDashedIcon,
  CircleMinusIcon,
  ClockIcon,
  LoaderCircleIcon,
  OctagonAlertIcon,
  ShieldCheckIcon,
  TriangleAlertIcon,
} from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { SETTLED_TONES, STATUS_COLOR, STATUS_WORDS, type StatusTone } from './statusWords'
import './StatusMark.css'

function markFor(tone: StatusTone, px: number, glyph = false, shield = false): ReactNode {
  if (shield) return <ShieldCheckIcon aria-hidden size={px} className="status-mark__shape" />
  if (glyph) {
    const quiet = quietGlyph(tone, px)
    if (quiet) return quiet
  }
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

function quietGlyph(tone: StatusTone, px: number): ReactNode {
  switch (tone) {
    case 'ready':
    case 'nothing-new':
      return <CircleCheckIcon aria-hidden size={px} className="status-mark__shape" />
    case 'draft':
    case 'scheduled':
      return <CircleDashedIcon aria-hidden size={px} className="status-mark__shape" />
    case 'paused':
    case 'waiting':
      return <ClockIcon aria-hidden size={px} className="status-mark__shape" />
    case 'stopped':
    case 'unpublished':
    case 'unavailable':
      return <CircleMinusIcon aria-hidden size={px} className="status-mark__shape" />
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
  glyph?: boolean
  shield?: boolean
  className?: string
}

export function StatusMark({
  tone,
  label,
  size = 'sm',
  quiet = false,
  compact = false,
  bare = false,
  glyph = false,
  shield = false,
  className,
}: StatusMarkProps) {
  if (quiet && SETTLED_TONES.has(tone)) return null
  const word = label ?? STATUS_WORDS[tone]
  const color = STATUS_COLOR[tone]
  const mark = markFor(tone, size === 'md' && !compact && !bare ? 15 : 13, glyph, shield)
  const boxed = ['status-mark', 'status-mark--compact', className].filter(Boolean).join(' ')
  if (bare) {
    if (!mark) return null
    return (
      <span className={boxed} data-tone={tone} data-color={color} aria-hidden>
        <span className="status-mark__box">{mark}</span>
      </span>
    )
  }
  if (compact) {
    return (
      <span className={boxed} data-tone={tone} data-color={color} title={word}>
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
      data-color={color}
    >
      {mark}
      <span className="status-mark__label">{word}</span>
    </span>
  )
}
