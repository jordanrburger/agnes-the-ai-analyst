import { Skeleton, Tooltip } from '@keboola/design'
import { ArrowDownRight, ArrowRight, ArrowUpRight, Plus } from '@keboola/design/icons'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import { CtaTile } from './ConnectTile'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { Timestamp } from './Timestamp'
import './patterns.css'
import './LandingPage.css'

export type MetricMovement = 'up' | 'down' | 'flat'
export type MetricTone = 'good' | 'bad' | 'neutral'

export interface MetricChange {
  movement: MetricMovement
  tone: MetricTone
  text: string
  short?: string
}

export interface MetricProblem {
  text: string
  action?: ReactNode
}

export interface MetricCount {
  to: number
  format: (value: number) => string
}

export type MetricTileState =
  | {
      kind: 'ready'
      value: string
      count?: MetricCount
      change?: MetricChange
      spark?: number[]
      note?: ReactNode
    }
  | { kind: 'loading' }
  | {
      kind: 'unavailable'
      title: string
      message?: ReactNode
      detail?: string
      action?: ReactNode
      last?: string
    }

export interface MetricTileProps {
  label: string
  state: MetricTileState
  source?: { label: string; href: string }
  updated?: string | null
  stale?: boolean
  menu?: OverflowMenuItem[]
  onAsk?: () => void
  problem?: MetricProblem
}

const COUNT_MS = 700

function prefersReducedMotion(): boolean {
  return (
    typeof window !== 'undefined' &&
    !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  )
}

function useCountUp(count: MetricCount | undefined, final: string): string {
  const format = useRef(count?.format)
  format.current = count?.format
  const target = count?.to
  const counted = useRef(false)
  const [shown, setShown] = useState(() =>
    count && !prefersReducedMotion() ? count.format(0) : final,
  )
  useEffect(() => {
    const render = format.current
    if (counted.current || target === undefined || !render || prefersReducedMotion()) {
      setShown(final)
      return
    }
    counted.current = true
    let frame = 0
    const start = performance.now()
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / COUNT_MS)
      const eased = 1 - Math.pow(1 - t, 3)
      setShown(t < 1 ? render(target * eased) : final)
      if (t < 1) frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [target, final])
  return shown
}

function MovementIcon({ movement }: { movement: MetricMovement }) {
  if (movement === 'up') return <ArrowUpRight aria-hidden size={14} />
  if (movement === 'down') return <ArrowDownRight aria-hidden size={14} />
  return <ArrowRight aria-hidden size={14} />
}

function Spark({ values }: { values: number[] }) {
  const id = useId().replace(/:/g, '')
  const w = 200
  const h = 32
  const min = Math.min(...values)
  const range = Math.max(...values) - min || 1
  const points = values.map((v, i) => [
    (i / (values.length - 1)) * w,
    h - 3 - ((v - min) / range) * (h - 6),
  ])
  const line = points
    .map(([x, y], i) => `${i ? 'L' : 'M'}${x!.toFixed(1)} ${y!.toFixed(1)}`)
    .join(' ')
  return (
    <svg
      className="metric-tile__spark"
      viewBox={`0 0 ${w} ${h}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <defs>
        <linearGradient id={`${id}-fill`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" className="metric-tile__spark-fill-top" />
          <stop offset="100%" className="metric-tile__spark-fill-bottom" />
        </linearGradient>
        <linearGradient id={`${id}-line`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" className="metric-tile__spark-line-start" />
          <stop offset="100%" className="metric-tile__spark-line-end" />
        </linearGradient>
      </defs>
      <path d={`${line} L${w} ${h} L0 ${h} Z`} fill={`url(#${id}-fill)`} />
      <path
        className="metric-tile__spark-line"
        d={line}
        fill="none"
        stroke={`url(#${id}-line)`}
        strokeWidth="2"
        vectorEffect="non-scaling-stroke"
        pathLength={1}
      />
    </svg>
  )
}

function Trend({
  spark,
  note,
  problem,
}: {
  spark?: number[]
  note?: ReactNode
  problem?: MetricProblem
}) {
  return (
    <div className="metric-tile__trend" data-problem={problem ? '' : undefined}>
      {problem ? (
        <p className="metric-tile__problem">
          <span className="metric-tile__problem-text" title={problem.text}>
            {problem.text}
          </span>
          {problem.action}
        </p>
      ) : spark && spark.length > 1 ? (
        <Spark values={spark} />
      ) : note ? (
        <p className="metric-tile__why">{note}</p>
      ) : null}
    </div>
  )
}

function Ready({
  state,
  problem,
}: {
  state: Extract<MetricTileState, { kind: 'ready' }>
  problem?: MetricProblem
}) {
  const shown = useCountUp(state.count, state.value)
  const flat = state.change?.movement === 'flat'
  return (
    <>
      <div className="metric-tile__top">
        <p className="metric-tile__value">{shown}</p>
      </div>
      <div className="metric-tile__chips">{state.change && <Change change={state.change} />}</div>
      <Trend spark={flat ? undefined : state.spark} note={state.note} problem={problem} />
    </>
  )
}

function Body({ state, problem }: { state: MetricTileState; problem?: MetricProblem }) {
  if (state.kind === 'loading')
    return (
      <>
        <div className="metric-tile__top" aria-busy="true">
          <Skeleton className="metric-tile__skeleton-value" />
        </div>
        <div className="metric-tile__chips">
          <Skeleton className="metric-tile__skeleton-chip" />
        </div>
        <div className="metric-tile__trend" />
      </>
    )
  if (state.kind === 'unavailable')
    return (
      <div className="metric-tile__unavailable">
        {state.last && <p className="metric-tile__value metric-tile__value--last">{state.last}</p>}
        <p className="metric-tile__unavailable-title">{state.title}</p>
        {state.message && <p className="metric-tile__unavailable-line">{state.message}</p>}
        {(state.action || state.detail) && (
          <div className="metric-tile__unavailable-actions">
            {state.action}
            {state.detail && (
              <Tooltip tooltip={state.detail} triggerAsChild>
                <button type="button" className="landing-card__link metric-tile__details">
                  Details
                </button>
              </Tooltip>
            )}
          </div>
        )}
      </div>
    )
  return <Ready state={state} problem={problem} />
}

function Change({ change }: { change: MetricChange }) {
  const short = change.short && change.short !== change.text ? change.short : undefined
  return (
    <p
      className="metric-tile__change"
      data-tone={change.tone}
      data-short={short ? '' : undefined}
      title={change.text}
    >
      <MovementIcon movement={change.movement} />
      <span className="metric-tile__change-text">{change.text}</span>
      {short && (
        <span className="metric-tile__change-short" aria-hidden="true">
          {short}
        </span>
      )}
    </p>
  )
}

function Freshness({ updated, stale }: { updated?: string | null; stale?: boolean }) {
  if (!updated && !stale) return null
  return (
    <span className="metric-tile__updated">
      {stale && <span className="metric-tile__stale">Stale</span>}
      {stale && updated && ' · '}
      {updated && <Timestamp value={updated} mode="relative" focusable={false} />}
    </span>
  )
}

export function MetricTile({
  label,
  state,
  source,
  updated,
  stale,
  menu,
  onAsk,
  problem,
}: MetricTileProps) {
  const ask = onAsk && state.kind === 'ready'
  return (
    <article className="metric-tile" data-state={state.kind} data-stale={stale ? '' : undefined}>
      <h3 className="metric-tile__label">{label}</h3>
      <Body state={state} problem={problem} />
      {(source || updated || stale || ask) && (
        <p className="metric-tile__foot">
          {source && (
            <AppLink href={source.href} className="metric-tile__source" title={source.label}>
              {source.label}
            </AppLink>
          )}
          {ask && (
            <button
              type="button"
              className="metric-tile__ask"
              onClick={onAsk}
              aria-label={`Ask why ${label} changed`}
            >
              Why?
            </button>
          )}
          <Freshness updated={updated} stale={stale} />
        </p>
      )}
      {menu && menu.length > 0 && (
        <div className="metric-tile__menu">
          <OverflowMenu label={`${label} actions`} items={menu} variant="invisible" />
        </div>
      )}
    </article>
  )
}

export function MetricTileGrid({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="metric-tile-frame">
      <div className="metric-tile-grid" role="group" aria-label={label}>
        {children}
      </div>
    </div>
  )
}

export function MetricTileAdd({
  label,
  hint,
  onClick,
  disabled,
  first = false,
}: {
  label: string
  hint?: string
  onClick: () => void
  disabled?: boolean
  first?: boolean
}) {
  return (
    <CtaTile
      className={first ? 'metric-tile-add metric-tile-add--first' : 'metric-tile-add'}
      mark={<Plus size={18} />}
      title={label}
      hint={hint}
      onClick={onClick}
      disabled={disabled}
    />
  )
}

export function MetricTileNotice({
  title,
  hint,
  action,
}: {
  title: string
  hint?: string
  action?: ReactNode
}) {
  return (
    <article className="metric-tile metric-tile--notice" data-state="notice">
      <p className="metric-tile__unavailable-title">{title}</p>
      {hint && <p className="metric-tile__label">{hint}</p>}
      {action}
    </article>
  )
}

export function MetricTileSuggested({
  label,
  value,
  href,
  from,
  at,
  tag = 'From a report',
  tagHint,
  change,
  stale,
}: {
  label: string
  value: string
  href: string
  from?: string
  at?: string | null
  tag?: string
  tagHint?: string
  change?: MetricChange
  stale?: boolean
}) {
  return (
    <AppLink
      href={href}
      className="metric-tile metric-tile--suggested"
      data-state="suggested"
      data-stale={stale ? '' : undefined}
    >
      <span className="metric-tile__head">
        <span className="metric-tile__label">{label}</span>
        <span className="metric-tile__tag" title={tagHint}>
          {tag}
        </span>
      </span>
      <span className="metric-tile__top">
        <span className="metric-tile__value">{value}</span>
      </span>
      <span className="metric-tile__chips">
        {change && (
          <span
            className="metric-tile__change"
            data-tone={change.tone}
            data-short={change.short && change.short !== change.text ? '' : undefined}
            title={change.text}
          >
            <MovementIcon movement={change.movement} />
            <span className="metric-tile__change-text">{change.text}</span>
            {change.short && change.short !== change.text && (
              <span className="metric-tile__change-short" aria-hidden="true">
                {change.short}
              </span>
            )}
          </span>
        )}
      </span>
      <span className="metric-tile__trend" />
      <span className="metric-tile__foot">
        {from && (
          <span className="metric-tile__source" title={from}>
            {from}
          </span>
        )}
        <Freshness updated={at} stale={stale} />
      </span>
    </AppLink>
  )
}
