import { useId, useState, type CSSProperties, type PointerEvent } from 'react'
import './TileFigure.css'

const RANGE_PERIODS = 6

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

const percent = (value: number) => `${value}%`
const box = (style: CSSProperties) => style

export type TileShape = 'goal' | 'rate' | 'lower' | 'count' | 'money' | 'trend'

export interface TileFigureData {
  shape: TileShape
  values: number[]
  periods?: string[]
  display?: string[]
  target?: number | null
  good?: 'up' | 'down' | null
  goalText?: string
  caption?: string
}

const W = 240
const H = 64
const PAD = 6
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function periodLabel(period: string): string {
  const month = /^(\d{4})-(\d{2})$/.exec(period)
  if (month) return MONTHS[Number(month[2]) - 1] ?? period
  const week = /^\d{4}-W(\d{1,2})$/i.exec(period)
  if (week) return `W${Number(week[1])}`
  const day = /^(\d{4})-(\d{2})-(\d{2})/.exec(period)
  if (day) return `${Number(day[3])} ${MONTHS[Number(day[2]) - 1] ?? ''}`.trim()
  const quarter = /^(\d{4})-?Q([1-4])$/i.exec(period)
  if (quarter) return `Q${quarter[2]}`
  return period.length > 6 ? period.slice(0, 6) : period
}

export function periodName(period: string): string {
  const month = /^(\d{4})-(\d{2})$/.exec(period)
  if (month) return `${MONTHS[Number(month[2]) - 1] ?? ''} ${month[1]}`.trim()
  const week = /^(\d{4})-W(\d{1,2})$/i.exec(period)
  if (week) return `Week ${Number(week[2])}, ${week[1]}`
  const day = /^(\d{4})-(\d{2})-(\d{2})/.exec(period)
  if (day) return `${Number(day[3])} ${MONTHS[Number(day[2]) - 1] ?? ''} ${day[1]}`
  const quarter = /^(\d{4})-?Q([1-4])$/i.exec(period)
  if (quarter) return `Q${quarter[2]} ${quarter[1]}`
  return period
}

function scaleFor(values: number[], extra: number[]) {
  const all = [...values, ...extra]
  const top = Math.max(...all)
  const bottom = Math.min(...all)
  const span = top - bottom || Math.abs(top) || 1
  const min = bottom - span * 0.15
  const max = top + span * 0.15
  return (v: number) => H - PAD - ((v - min) / (max - min || 1)) * (H - PAD * 2)
}

function useScrub(count: number, slots = false) {
  const [index, setIndex] = useState<number | null>(null)
  const onPointerMove = (event: PointerEvent<HTMLElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    const share = Math.min(1, Math.max(0, (event.clientX - box.left) / (box.width || 1)))
    setIndex(
      slots ? Math.min(count - 1, Math.floor(share * count)) : Math.round(share * (count - 1)),
    )
  }
  return { index, onPointerMove, onPointerLeave: () => setIndex(null) }
}

function Tip({ data, index, left }: { data: TileFigureData; index: number; left: number }) {
  const value = data.display?.[index] ?? String(data.values[index])
  const period = data.periods?.[index]
  return (
    <span
      className="tile-figure__tip"
      data-side={left > 70 ? 'end' : left < 30 ? 'start' : undefined}
      style={box({ left: percent(left) })}
      aria-hidden="true"
    >
      {period && <span className="tile-figure__tip-period">{periodName(period)}</span>}
      <span className="tile-figure__tip-value">{value}</span>
    </span>
  )
}

function Line({
  data,
  band,
  reference,
  alert,
}: {
  data: TileFigureData
  band?: { low: number; high: number; periods: number } | null
  reference?: number | null
  alert?: boolean
}) {
  const { values } = data
  const fill = useId()
  const scrub = useScrub(values.length)
  const y = scaleFor(values, [
    ...(band ? [band.low, band.high] : []),
    ...(typeof reference === 'number' ? [reference] : []),
  ])
  const last = values.length - 1
  const x = (i: number) => (i / last) * W
  const points = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  const bandStart = band ? x(Math.max(0, last - band.periods)) : 0
  const at = scrub.index ?? last
  return (
    <div
      className="tile-figure__plot"
      data-tone={alert ? 'bad' : undefined}
      data-scrub={scrub.index === null ? undefined : ''}
      onPointerMove={scrub.onPointerMove}
      onPointerLeave={scrub.onPointerLeave}
    >
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
        <defs>
          <linearGradient id={fill} x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" className="tile-figure__fill-top" />
            <stop offset="100%" className="tile-figure__fill-bottom" />
          </linearGradient>
        </defs>
        <line className="tile-figure__base" x1={0} x2={W} y1={H - 0.5} y2={H - 0.5} />
        {band && (
          <rect
            className="tile-figure__band"
            x={bandStart}
            y={y(band.high)}
            width={x(last) - bandStart}
            height={Math.max(2, y(band.low) - y(band.high))}
          />
        )}
        {typeof reference === 'number' && (
          <line className="tile-figure__ref" x1={0} x2={W} y1={y(reference)} y2={y(reference)} />
        )}
        <polygon points={`0,${H} ${points} ${W},${H}`} fill={`url(#${fill})`} />
        <polyline className="tile-figure__line" points={points} />
      </svg>
      {scrub.index !== null && (
        <span
          className="tile-figure__cursor"
          style={box({ left: percent((at / last) * 100) })}
          aria-hidden="true"
        />
      )}
      <span
        className="tile-figure__dot"
        style={box({ left: percent((at / last) * 100), top: percent((y(values[at]!) / H) * 100) })}
        aria-hidden="true"
      />
      {scrub.index !== null && <Tip data={data} index={at} left={(at / last) * 100} />}
    </div>
  )
}

function Bars({
  data,
  alert,
  labels,
}: {
  data: TileFigureData
  alert?: boolean
  labels?: boolean
}) {
  const { values, periods } = data
  const scrub = useScrub(values.length, true)
  const band = alert ? rangeOf(values) : null
  const top = Math.max(...values, band?.high ?? 0) || 1
  const pct = (v: number) => `${Math.max(3, (Math.max(0, v) / top) * 100)}%`
  const at = scrub.index ?? values.length - 1
  return (
    <div className="tile-figure__bars-wrap" data-tone={alert ? 'bad' : undefined}>
      <div
        className="tile-figure__bars"
        aria-hidden="true"
        data-scrub={scrub.index === null ? undefined : ''}
        onPointerMove={scrub.onPointerMove}
        onPointerLeave={scrub.onPointerLeave}
      >
        {band && (
          <span
            className="tile-figure__bars-band"
            style={box({
              bottom: pct(band.low),
              height: `calc(${pct(band.high)} - ${pct(band.low)})`,
            })}
          />
        )}
        {values.map((v, i) => (
          <span
            key={i}
            className="tile-figure__bar"
            data-on={i === at ? '' : undefined}
            style={box({ height: pct(v) })}
          />
        ))}
        {scrub.index !== null && (
          <Tip data={data} index={at} left={((at + 0.5) / values.length) * 100} />
        )}
      </div>
      {periods && periods.length === values.length && (
        <div className="tile-figure__labels" data-ends={labels ? undefined : ''} aria-hidden="true">
          {periods.map((p, i) => (
            <span key={i}>{periodLabel(p)}</span>
          ))}
        </div>
      )}
    </div>
  )
}

function goalRatio(data: TileFigureData): number {
  const value = data.values[data.values.length - 1] ?? 0
  const target = data.target ?? 0
  if (!target || !value) return 0
  return Math.min(1, data.good === 'down' ? target / value : value / target)
}

function goalTone(data: TileFigureData, alert?: boolean) {
  const value = data.values[data.values.length - 1] ?? 0
  const target = data.target ?? 0
  if (alert) return 'bad'
  if (!target) return undefined
  const reached = data.good === 'down' ? value <= target : value >= target
  return reached ? 'good' : undefined
}

function Goal({ data, alert, wide }: { data: TileFigureData; alert?: boolean; wide?: boolean }) {
  const tone = goalTone(data, alert)
  return (
    <div className="tile-figure" data-shape="goal" data-wide={wide ? '' : undefined}>
      <div className="tile-figure__goal" data-tone={tone}>
        {data.values.length >= 2 ? (
          <Line data={data} reference={data.target} alert={alert} />
        ) : (
          <div
            className="tile-figure__track"
            role="meter"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(goalRatio(data) * 100)}
            aria-label={data.goalText ?? 'Progress to goal'}
          >
            <span
              className="tile-figure__fill"
              style={box({ width: percent(goalRatio(data) * 100) })}
            />
          </div>
        )}
      </div>
      <p className="tile-figure__goal-text">
        <span>{data.goalText}</span>
        {data.caption && <span className="tile-figure__goal-gap">{data.caption}</span>}
      </p>
    </div>
  )
}

export function TileFigure({
  data,
  alert = false,
  wide = false,
}: {
  data: TileFigureData
  alert?: boolean
  wide?: boolean
}) {
  const { shape, values } = data
  if (shape === 'goal')
    return (
      <>
        <Goal data={data} alert={alert} wide={wide} />
        {values.length > 1 && <span className="tw:sr-only">{historyText(data)}</span>}
      </>
    )
  if (values.length < 2) return null
  const body =
    shape === 'count' ? (
      <Bars data={data} alert={alert} labels={wide} />
    ) : shape === 'rate' ? (
      <Line data={data} band={rangeOf(values)} reference={data.target} alert={alert} />
    ) : shape === 'lower' ? (
      <Line data={data} reference={data.target} alert={alert} />
    ) : (
      <Line data={data} alert={alert} band={alert ? rangeOf(values) : null} />
    )
  const first = data.periods?.[0]
  const end = data.periods?.[data.periods.length - 1]
  return (
    <div className="tile-figure" data-shape={shape} data-wide={wide ? '' : undefined}>
      {body}
      {shape !== 'count' && first && end && (
        <div className="tile-figure__axis" aria-hidden="true">
          <span>{periodLabel(first)}</span>
          <span>{periodLabel(end)}</span>
        </div>
      )}
      {data.caption && <p className="tile-figure__caption">{data.caption}</p>}
      <span className="tw:sr-only">{historyText(data)}</span>
    </div>
  )
}

function historyText({ values, periods, display }: TileFigureData) {
  return values
    .map((value, i) => {
      const shown = display?.[i] ?? String(value)
      const period = periods?.[i]
      return period ? `${periodName(period)}: ${shown}` : shown
    })
    .join(', ')
}
