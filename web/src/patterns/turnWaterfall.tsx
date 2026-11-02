import { useMemo } from 'react'
import {
  axisTicks,
  computeWaterfall,
  formatDuration,
  turnTitle,
  type TranscriptTurn,
} from './transcript'

export interface TurnWaterfallProps {
  turn: TranscriptTurn
  onPick: (cardKey: number) => void
}

const spanLabel = (label: string, durMs: number) => `${label} · ${formatDuration(durMs)}`

const percent = (part: number, total: number) => `${(100 * part) / total}%`

export function TurnWaterfall({ turn, onPick }: TurnWaterfallProps) {
  const waterfall = useMemo(() => computeWaterfall(turn.cards), [turn.cards])
  if (waterfall.rows.length === 0) return null
  const total = waterfall.totalMs || 1
  const timed = waterfall.mode === 'timed'
  return (
    <div className="transcript__waterfall" role="group" aria-label={`${turnTitle(turn)} spans`}>
      <div className="transcript__waterfall-row transcript__waterfall-axis" aria-hidden>
        <span>Span</span>
        <span className="transcript__waterfall-ticks">
          {timed ? (
            axisTicks(waterfall.totalMs).map((tick, i) => (
              <span key={i}>{formatDuration(tick)}</span>
            ))
          ) : (
            <span>Timing not recorded</span>
          )}
        </span>
      </div>
      {waterfall.rows.map((row) => (
        <button
          key={row.key}
          type="button"
          className="transcript__waterfall-row"
          aria-label={timed ? spanLabel(row.label, row.durMs) : row.label}
          title={timed ? spanLabel(row.label, row.durMs) : undefined}
          onClick={() => onPick(row.key)}
        >
          <span className="transcript__waterfall-label">{row.label}</span>
          <span className="transcript__waterfall-track">
            <span
              className="transcript__waterfall-bar"
              data-kind={row.kind}
              data-error={row.error ? 'true' : undefined}
              style={{ left: percent(row.startMs, total), width: percent(row.durMs, total) }}
            />
          </span>
        </button>
      ))}
    </div>
  )
}
