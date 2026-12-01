import { HoverCard } from '@keboola/design'
import { useRef, useState, type ReactNode } from 'react'
import { formatNumber } from './numberFormat'
import './ScoreBadge.css'

export type ScoreTone = 'good' | 'ok' | 'warn' | 'bad' | 'neutral'

export interface ScoreValue {
  value: number
  max: number
}

export interface ScoreGrade {
  label: string
  tone?: ScoreTone | null
}

export interface ScoreRingProps {
  score?: ScoreValue | null
  tone?: ScoreTone | null
  provisional?: boolean
  size?: 'md' | 'sm'
}

const RING = { md: { box: 40, stroke: 3.5 }, sm: { box: 24, stroke: 2.5 } }

function shortValue(value: number): string {
  return formatNumber(value, { digits: value >= 100 ? 0 : 1 })
}

function dashedArc(length: number, stroke: number, circumference: number): string {
  const dash = stroke * 1.2
  const gap = stroke * 1.4
  const count = Math.max(1, Math.floor((length + gap) / (dash + gap)))
  const parts: number[] = []
  for (let i = 0; i < count; i += 1) parts.push(dash, i === count - 1 ? circumference : gap)
  return parts.join(' ')
}

export function ScoreRing({ score, tone, provisional = false, size = 'md' }: ScoreRingProps) {
  const { box, stroke } = RING[size]
  const r = (box - stroke) / 2
  const c = 2 * Math.PI * r
  const share = score ? Math.min(Math.max(score.value / score.max, 0), 1) : 1
  return (
    <span
      className="score-ring"
      data-size={size}
      data-tone={tone ?? 'neutral'}
      data-provisional={provisional || undefined}
      aria-hidden
    >
      <svg width={box} height={box} viewBox={`0 0 ${box} ${box}`}>
        <circle
          className="score-ring__track"
          cx={box / 2}
          cy={box / 2}
          r={r}
          strokeWidth={stroke}
        />
        <circle
          className="score-ring__arc"
          cx={box / 2}
          cy={box / 2}
          r={r}
          strokeWidth={stroke}
          strokeDasharray={provisional ? dashedArc(c * share, stroke, c) : `${c * share} ${c}`}
          transform={`rotate(-90 ${box / 2} ${box / 2})`}
        />
      </svg>
      {score && size === 'md' ? (
        <span className="score-ring__value">{shortValue(score.value)}</span>
      ) : null}
    </span>
  )
}

export interface ScoreBadgeProps {
  name: string
  score?: ScoreValue | null
  grade: ScoreGrade
  provisional?: boolean
  provisionalLabel?: string
  size?: 'md' | 'sm'
  summary?: ReactNode
  onOpen?: () => void
}

function scoreWords(score: ScoreValue | null | undefined): string | null {
  if (!score) return null
  return `${formatNumber(score.value, { digits: 1 })} of ${formatNumber(score.max)}`
}

export function ScoreBadge({
  name,
  score,
  grade,
  provisional = false,
  provisionalLabel = 'provisional',
  size = 'md',
  summary,
  onOpen,
}: ScoreBadgeProps) {
  const [hovered, setHovered] = useState(false)
  const suppress = useRef<'opened' | 'restored' | null>(null)
  const tone = grade.tone ?? 'neutral'
  const accessible = [name, scoreWords(score), grade.label, provisional ? provisionalLabel : null]
    .filter(Boolean)
    .join(', ')
  const face = (
    <>
      <ScoreRing score={score} tone={tone} provisional={provisional} size={size} />
      <span className="score-badge__text">
        {size === 'md' && score ? (
          <span className="score-badge__score">
            {formatNumber(score.value, { digits: 1 })}
            <span className="score-badge__max"> / {formatNumber(score.max)}</span>
          </span>
        ) : null}
        <span className="score-badge__grade" data-tone={tone}>
          {size === 'sm'
            ? [score ? shortValue(score.value) : null, grade.label].filter(Boolean).join(' · ')
            : grade.label}
        </span>
        {provisional ? <span className="score-badge__note">{provisionalLabel}</span> : null}
      </span>
    </>
  )
  if (!onOpen) {
    return (
      <span
        className="score-badge"
        data-size={size}
        role="img"
        aria-label={accessible}
        title={accessible}
      >
        {face}
      </span>
    )
  }
  return (
    <HoverCard
      open={hovered && Boolean(summary)}
      onOpenChange={(next) => {
        if (next && suppress.current) return
        setHovered(next)
      }}
      openDelay={200}
      closeDelay={150}
    >
      <HoverCard.Trigger asChild>
        <button
          type="button"
          className="score-badge score-badge--button"
          data-size={size}
          aria-label={accessible}
          aria-haspopup="dialog"
          onFocus={() => {
            if (suppress.current === 'opened') suppress.current = 'restored'
          }}
          onBlur={() => {
            if (suppress.current === 'restored') suppress.current = null
          }}
          onPointerEnter={() => {
            if (suppress.current === 'restored') suppress.current = null
          }}
          onPointerLeave={() => {
            if (suppress.current === 'restored') suppress.current = null
          }}
          onClick={(event) => {
            event.currentTarget.focus()
            suppress.current = 'opened'
            setHovered(false)
            onOpen()
          }}
        >
          {face}
        </button>
      </HoverCard.Trigger>
      {summary ? (
        <HoverCard.Content align="start" sideOffset={6} className="score-badge__summary">
          {summary}
        </HoverCard.Content>
      ) : null}
    </HoverCard>
  )
}

export interface ScoreBarProps {
  label: string
  score?: ScoreValue | null
  value?: ReactNode
  note?: ReactNode
  tone?: ScoreTone | null
}

export function ScoreBar({ label, score, value, note, tone }: ScoreBarProps) {
  const share = score ? Math.min(Math.max(score.value / score.max, 0), 1) : null
  return (
    <div className="score-bar" data-tone={tone ?? 'neutral'}>
      <div className="score-bar__head">
        <span className="score-bar__label">{label}</span>
        <span className="score-bar__value">{value ?? (score ? shortValue(score.value) : '—')}</span>
      </div>
      {share !== null ? (
        <span className="score-bar__track" aria-hidden>
          <span className="score-bar__fill" style={{ inlineSize: `${share * 100}%` }} />
        </span>
      ) : null}
      {note ? <span className="score-bar__note">{note}</span> : null}
    </div>
  )
}
