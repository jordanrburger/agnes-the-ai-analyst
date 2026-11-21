import type { CSSProperties } from 'react'
import './RangeChart.css'

const RANGE_PERIODS = 6

const W = 320
const H = 96
const PAD = 6

export interface RangeView {
  low: number
  high: number
  periods: number
}

export function rangeOf(values: number[], periods = RANGE_PERIODS): RangeView | null {
  const earlier = values.slice(0, -1).slice(-periods)
  if (earlier.length < 3) return null
  const low = Math.min(...earlier)
  const high = Math.max(...earlier)
  return { low, high, periods: earlier.length }
}

export function RangeChart({
  series,
  target,
  format,
  label,
  alert = false,
}: {
  alert?: boolean
  series: { period: string; value: number }[]
  target?: number | null
  format: (value: number) => string
  label: string
}) {
  const values = series.map((point) => point.value)
  const range = rangeOf(values)
  if (values.length < 2) return null
  const all = [...values, ...(typeof target === 'number' ? [target] : [])]
  const span = Math.max(...all) - Math.min(...all) || 1
  const min = Math.min(...all) - span * 0.12
  const max = Math.max(...all) + span * 0.12
  const y = (v: number) => H - PAD - ((v - min) / (max - min || 1)) * (H - PAD * 2)
  const x = (i: number) => PAD + (i / (values.length - 1)) * (W - PAD * 2)
  const line = values
    .map((v, i) => `${Math.round(x(i) * 10) / 10},${Math.round(y(v) * 10) / 10}`)
    .join(' ')
  const last = values.length - 1
  const first = series[0]?.period
  const end = series[last]?.period
  const top = Math.max(...values)
  const bottom = Math.min(...values)
  const at = (v: number) => `${(y(v) / H) * 100}%`
  const placed = (v: number, left?: string): CSSProperties => ({ left, top: at(v) })
  const bandStart = range ? x(Math.max(0, last - range.periods)) : PAD
  return (
    <figure className="range-chart">
      <div className="range-chart__plot">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`${label}: ${series.map((p) => `${p.period} ${format(p.value)}`).join(', ')}`}
        >
          {range && (
            <rect
              className="range-chart__band"
              x={bandStart}
              width={x(last - 1) - bandStart}
              y={y(range.high)}
              height={Math.max(1, y(range.low) - y(range.high))}
            />
          )}
          {typeof target === 'number' && (
            <line
              className="range-chart__target"
              x1={PAD}
              x2={W - PAD}
              y1={y(target)}
              y2={y(target)}
            />
          )}
          <polyline className="range-chart__line" points={line} />
        </svg>
        <span
          className="range-chart__dot"
          data-alert={alert || undefined}
          style={placed(values[last]!, `calc(52px + (100% - 52px) * ${x(last) / W})`)}
          aria-hidden="true"
        />
        <span className="range-chart__axis" style={placed(top)} aria-hidden="true">
          {format(top)}
        </span>
        {bottom !== top && (
          <span className="range-chart__axis" style={placed(bottom)} aria-hidden="true">
            {format(bottom)}
          </span>
        )}
      </div>
      <figcaption className="range-chart__legend">
        <span>
          {first} – {end}
        </span>
        {range && (
          <span className="range-chart__key" data-key="band">
            Range of the previous {range.periods} periods ({format(range.low)}–{format(range.high)})
          </span>
        )}
        {typeof target === 'number' && (
          <span className="range-chart__key" data-key="target">
            Target {format(target)}
          </span>
        )}
      </figcaption>
    </figure>
  )
}
