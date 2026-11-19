import { rangeOf } from './RangeChart'
import './TileFigure.css'

export type TileShape = 'goal' | 'rate' | 'lower' | 'count' | 'money' | 'trend'

export interface TileFigureData {
  shape: TileShape
  values: number[]
  periods?: string[]
  target?: number | null
  good?: 'up' | 'down' | null
  goalText?: string
  caption?: string
}

const W = 240
const H = 64
const PAD = 5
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

function scaleFor(values: number[], extra: number[]) {
  const all = [...values, ...extra]
  const top = Math.max(...all)
  const bottom = Math.min(...all)
  const span = top - bottom || Math.abs(top) || 1
  const min = bottom - span * 0.15
  const max = top + span * 0.15
  return (v: number) => H - PAD - ((v - min) / (max - min || 1)) * (H - PAD * 2)
}

function Line({
  values,
  band,
  reference,
  area,
  alert,
}: {
  values: number[]
  band?: { low: number; high: number; periods: number } | null
  reference?: number | null
  area?: boolean
  alert?: boolean
}) {
  const y = scaleFor(values, [
    ...(band ? [band.low, band.high] : []),
    ...(typeof reference === 'number' ? [reference] : []),
  ])
  const last = values.length - 1
  const x = (i: number) => (i / last) * W
  const points = values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  const tone = alert ? 'bad' : undefined
  const bandStart = band ? x(Math.max(0, last - band.periods)) : 0
  return (
    <div className="tile-figure__plot" data-tone={tone}>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden="true">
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
        {area && <polygon className="tile-figure__area" points={`0,${H} ${points} ${W},${H}`} />}
        <polyline className="tile-figure__line" points={points} />
      </svg>
      <span
        className="tile-figure__dot"
        style={{ left: '100%', top: `${(y(values[last]!) / H) * 100}%` }}
        aria-hidden="true"
      />
    </div>
  )
}

function Bars({
  values,
  periods,
  alert,
  labels,
}: {
  values: number[]
  periods?: string[]
  alert?: boolean
  labels?: boolean
}) {
  const band = alert ? rangeOf(values) : null
  const top = Math.max(...values, band?.high ?? 0) || 1
  const pct = (v: number) => `${Math.max(3, (Math.max(0, v) / top) * 100)}%`
  return (
    <div className="tile-figure__bars-wrap" data-tone={alert ? 'bad' : undefined}>
      <div className="tile-figure__bars" aria-hidden="true">
        {band && (
          <span
            className="tile-figure__bars-band"
            style={{
              bottom: pct(band.low),
              height: `calc(${pct(band.high)} - ${pct(band.low)})`,
            }}
          />
        )}
        {values.map((v, i) => (
          <span
            key={i}
            className="tile-figure__bar"
            data-last={i === values.length - 1 ? '' : undefined}
            style={{ height: pct(v) }}
          />
        ))}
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

function Goal({ data, alert }: { data: TileFigureData; alert?: boolean }) {
  const value = data.values[data.values.length - 1] ?? 0
  const target = data.target ?? 0
  const ratio =
    target === 0 || value === 0
      ? 0
      : data.good === 'down'
        ? Math.min(1, target / value)
        : Math.min(1, value / target)
  const tone = alert ? 'bad' : ratio >= 1 ? 'good' : ratio >= 0.95 ? undefined : 'warn'
  return (
    <div className="tile-figure__goal" data-tone={tone}>
      {data.values.length >= 2 && (
        <div className="tile-figure__goal-trend">
          <Line values={data.values} area alert={alert} />
        </div>
      )}
      <div
        className="tile-figure__track"
        role="meter"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(ratio * 100)}
        aria-label={data.goalText ?? 'Progress to target'}
      >
        <span className="tile-figure__fill" style={{ width: `${ratio * 100}%` }} />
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
  if (shape === 'goal') return <Goal data={data} alert={alert} />
  if (values.length < 2) return null
  const body =
    shape === 'count' ? (
      <Bars values={values} periods={data.periods} alert={alert} labels={wide} />
    ) : shape === 'rate' ? (
      <Line values={values} band={rangeOf(values)} reference={data.target} alert={alert} />
    ) : shape === 'lower' ? (
      <Line values={values} reference={data.target} alert={alert} area />
    ) : (
      <Line values={values} area alert={alert} band={alert ? rangeOf(values) : null} />
    )
  return (
    <div className="tile-figure" data-shape={shape} data-wide={wide ? '' : undefined}>
      {body}
      {data.caption && <p className="tile-figure__caption">{data.caption}</p>}
    </div>
  )
}
