import { useId } from 'react'
import './Sparkline.css'

export type SparklineTone = 'accent' | 'good' | 'bad' | 'neutral'

export interface SparklineProps {
  values: number[]
  tone?: SparklineTone
  className?: string
}

const W = 200
const H = 32

export function Sparkline({ values, tone = 'accent', className }: SparklineProps) {
  const id = useId().replace(/:/g, '')
  const points = values.filter((v) => Number.isFinite(v))
  if (points.length < 2) return null
  const min = Math.min(...points)
  const range = Math.max(...points) - min || 1
  const line = points
    .map((v, i) => {
      const x = (i / (points.length - 1)) * W
      const y = H - 3 - ((v - min) / range) * (H - 6)
      return `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`
    })
    .join(' ')
  return (
    <svg
      className={className ? `sparkline ${className}` : 'sparkline'}
      data-tone={tone === 'accent' ? undefined : tone}
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`${id}-fill`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" className="sparkline__fill-top" />
          <stop offset="100%" className="sparkline__fill-bottom" />
        </linearGradient>
        <linearGradient id={`${id}-line`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" className="sparkline__line-start" />
          <stop offset="100%" className="sparkline__line-end" />
        </linearGradient>
      </defs>
      <path d={`${line} L${W} ${H} L0 ${H} Z`} fill={`url(#${id}-fill)`} />
      <path
        d={line}
        fill="none"
        stroke={`url(#${id}-line)`}
        strokeWidth="2"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  )
}
