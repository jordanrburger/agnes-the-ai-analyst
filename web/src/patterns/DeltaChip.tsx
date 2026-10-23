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

export function DeltaChip({ movement, tone = 'neutral', text, short }: DeltaChipProps) {
  const full = typeof text === 'string' ? text : undefined
  const brief = short && short !== full ? short : undefined
  return (
    <span className="delta-chip" data-tone={tone} title={full}>
      <MovementIcon movement={movement} />
      {brief ? (
        <>
          <span aria-hidden="true">{brief}</span>
          <span className="tw:sr-only">{text}</span>
        </>
      ) : (
        <span className="delta-chip__text">{text}</span>
      )}
    </span>
  )
}
