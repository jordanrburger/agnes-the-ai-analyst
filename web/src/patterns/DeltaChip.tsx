import { ArrowDownRight, ArrowRight, ArrowUpRight } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import './DeltaChip.css'

export type DeltaMovement = 'up' | 'down' | 'flat'
export type DeltaTone = 'good' | 'bad' | 'neutral'

export interface DeltaChipProps {
  movement: DeltaMovement
  tone?: DeltaTone
  text: ReactNode
  short?: string
  against?: 'previous' | 'target'
  iconOnly?: boolean
}

function MovementIcon({ movement }: { movement: DeltaMovement }) {
  if (movement === 'up') return <ArrowUpRight aria-hidden size={14} className="tw:size-3.5" />
  if (movement === 'down') return <ArrowDownRight aria-hidden size={14} className="tw:size-3.5" />
  return <ArrowRight aria-hidden size={14} className="tw:size-3.5" />
}

const VERDICT: Record<'previous' | 'target', Record<DeltaTone, string>> = {
  previous: { good: 'better than before', bad: 'worse than before', neutral: '' },
  target: { good: 'on track', bad: 'off track', neutral: '' },
}

export function DeltaChip({
  movement,
  tone = 'neutral',
  text,
  short,
  against = 'previous',
  iconOnly = false,
}: DeltaChipProps) {
  const full = typeof text === 'string' ? text : undefined
  const brief = short && short !== full ? short : undefined
  const verdict = VERDICT[against][tone]
  if (iconOnly)
    return (
      <span className="delta-chip" data-tone={tone} data-icon-only="" title={full}>
        <MovementIcon movement={movement} />
        <span className="tw:sr-only">
          {text}
          {verdict && `, ${verdict}`}
        </span>
      </span>
    )
  return (
    <span className="delta-chip" data-tone={tone} title={full}>
      <MovementIcon movement={movement} />
      {brief || verdict ? (
        <>
          <span className={brief ? undefined : 'delta-chip__text'} aria-hidden="true">
            {brief ?? text}
          </span>
          <span className="tw:sr-only">
            {text}
            {verdict && `, ${verdict}`}
          </span>
        </>
      ) : (
        <span className="delta-chip__text">{text}</span>
      )}
    </span>
  )
}
