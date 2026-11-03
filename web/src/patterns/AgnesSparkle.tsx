import { SparklesIcon } from '@keboola/design/icons'
import { useId } from 'react'
import './AgnesSparkle.css'

export interface AgnesSparkleProps {
  size?: number
}

export function AgnesSparkle({ size = 16 }: AgnesSparkleProps) {
  const id = `agnes-sparkle-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  return (
    <span className="agnes-sparkle" aria-hidden="true">
      <svg className="agnes-sparkle__defs" width="0" height="0" focusable="false">
        <defs>
          <linearGradient id={id} x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
            <stop offset="0" className="agnes-sparkle__a" />
            <stop offset="0.55" className="agnes-sparkle__c" />
            <stop offset="1" className="agnes-sparkle__b" />
          </linearGradient>
        </defs>
      </svg>
      <SparklesIcon size={size} stroke={`url(#${id})`} />
    </span>
  )
}
