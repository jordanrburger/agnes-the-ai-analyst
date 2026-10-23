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
}

function MovementIcon({ movement }: { movement: DeltaMovement }) {
  if (movement === 'up') return <ArrowUpRight aria-hidden size={14} />
  if (movement === 'down') return <ArrowDownRight aria-hidden size={14} />
  return <ArrowRight aria-hidden size={14} />
}

const TONE_WORDS: Record<DeltaTone, string> = {
  good: 'better than before',
  bad: 'worse than before',
  neutral: '',
}

export function DeltaChip({ movement, tone = 'neutral', text, short }: DeltaChipProps) {
  const full = typeof text === 'string' ? text : undefined
  const brief = short && short !== full ? short : undefined
  const verdict = TONE_WORDS[tone]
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
