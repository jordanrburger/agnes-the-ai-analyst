import { Button, ButtonInline, Skeleton, Tooltip, TooltipProvider } from '@keboola/design'
import { Check, CircleAlert, Pin, PinOff, Plus, Sparkles } from '@keboola/design/icons'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import { OverflowMenu } from './OverflowMenu'
import { CtaTile } from './ConnectTile'
import { DeltaChip, type DeltaMovement, type DeltaTone } from './DeltaChip'
import { MetricCard, MetricCardGrid, type MetricTrack } from './MetricCard'
import { Timestamp } from './Timestamp'
import { TileFigure, type TileFigureData } from './TileFigure'
import './patterns.css'
import './LandingPage.css'

export type MetricMovement = DeltaMovement
export type MetricTone = DeltaTone

export interface MetricChange {
  movement: MetricMovement
  tone: MetricTone
  text: string
  short?: string
  against?: 'previous' | 'target'
  size?: { amount: number; unit: '%' | 'pt' }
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
      vs?: string
      plan?: string
      planTone?: 'good' | 'bad'
      planRatio?: number
      spark?: number[]
      figure?: TileFigureData
      note?: ReactNode
    }
  | { kind: 'loading' }
  | {
      kind: 'unavailable'
      title: string
      message?: ReactNode
      detail?: string
      action?: ReactNode
      hint?: string
      technical?: string
      last?: string
      quiet?: boolean
    }

export interface MetricTileProps {
  label: string
  showSource?: boolean
  state: MetricTileState
  href?: string
  source?: string
  updated?: string | null
  stale?: boolean
  staleLabel?: string
  onAsk?: () => void
  onRemove?: () => void
  removeLabel?: string
  problem?: MetricProblem
  select?: MetricTileSelect
  after?: ReactNode
  status?: MetricStatus
  onOpen?: () => void
  wide?: boolean
  shaped?: boolean
  finding?: MetricFinding
  track?: MetricTrack
}

export interface MetricFinding {
  headline: string
  detail?: string
  actions?: ReactNode
}

export interface MetricStatus {
  label: string
  tone: 'good' | 'warn' | 'bad' | 'neutral'
  detail?: string
}

export interface MetricTileSelect {
  pressed: boolean
  onToggle: () => void
  disabled?: boolean
  busy?: boolean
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

function Problem({ problem }: { problem: MetricProblem }) {
  return (
    <p className="metric-tile__problem">
      <span className="metric-tile__problem-text" title={problem.text}>
        {problem.text}
      </span>
      {problem.action}
    </p>
  )
}

function Unavailable({ state }: { state: Extract<MetricTileState, { kind: 'unavailable' }> }) {
  const [open, setOpen] = useState(false)
  const technicalId = useId()
  return (
    <div className="metric-tile__unavailable">
      {state.last && <p className="metric-tile__value metric-tile__value--last">{state.last}</p>}
      <p className="metric-tile__unavailable-title" title={state.detail}>
        {!state.quiet && <CircleAlert size={14} aria-hidden />}
        {state.title}
      </p>
      {state.message && <p className="metric-tile__unavailable-line">{state.message}</p>}
      {state.hint && <p className="metric-tile__unavailable-hint">{state.hint}</p>}
      {(state.action || state.technical) && (
        <div className="metric-tile__unavailable-actions">
          {state.action}
          {state.technical && (
            <ButtonInline
              color="link"
              aria-expanded={open}
              aria-controls={technicalId}
              onClick={() => setOpen(!open)}
            >
              {open ? 'Hide details' : 'Show details'}
            </ButtonInline>
          )}
        </div>
      )}
      {state.technical && open && (
        <p id={technicalId} className="metric-tile__technical">
          {state.technical}
        </p>
      )}
    </div>
  )
}

function Freshness({
  updated,
  stale,
  staleLabel = 'Stale',
}: {
  updated?: string | null
  stale?: boolean
  staleLabel?: string
}) {
  if (!updated && !stale) return null
  return (
    <span className="metric-tile__updated">
      {stale && <span className="metric-tile__stale">{staleLabel}</span>}
      {stale && updated && ' · '}
      {updated && <Timestamp value={updated} mode="relative" focusable={false} />}
    </span>
  )
}

function Foot({
  source,
  updated,
  stale,
  staleLabel,
}: {
  source?: string
  updated?: string | null
  stale?: boolean
  staleLabel?: string
}) {
  const fresh = updated || stale
  if (!source && !fresh) return null
  return (
    <>
      {source && (
        <span className="metric-tile__source" title={source}>
          {source}
        </span>
      )}
      {source && fresh && (
        <span className="metric-tile__dot" aria-hidden="true">
          ·
        </span>
      )}
      <Freshness updated={updated} stale={stale} staleLabel={staleLabel} />
    </>
  )
}

function Actions({
  label,
  onAsk,
  onRemove,
  removeLabel,
}: {
  label: string
  onAsk?: () => void
  onRemove?: () => void
  removeLabel?: string
}) {
  if (!onAsk && !onRemove) return null
  return (
    <>
      {onAsk && (
        <Button
          variant="invisible"
          size="small"
          className="metric-tile__ask"
          onClick={onAsk}
          aria-label={`Ask why ${label} changed`}
        >
          <Sparkles size={14} aria-hidden />
          Why?
        </Button>
      )}
      {onRemove && (
        <TooltipProvider>
          <Tooltip tooltip={removeLabel ?? 'Unpin from Home'} placement="top" triggerAsChild>
            <Button
              variant="invisible"
              size="icon-sm"
              aria-label={removeLabel ? `${removeLabel}: ${label}` : `Unpin ${label} from Home`}
              onClick={onRemove}
            >
              <PinOff size={14} aria-hidden />
            </Button>
          </Tooltip>
        </TooltipProvider>
      )}
    </>
  )
}

function CardMenu({
  label,
  onAsk,
  onRemove,
  removeLabel = 'Unpin from Home',
}: {
  label: string
  onAsk?: () => void
  onRemove?: () => void
  removeLabel?: string
}) {
  const items = [
    ...(onAsk ? [{ label: 'Ask why it changed', onSelect: onAsk }] : []),
    ...(onRemove ? [{ label: removeLabel, onSelect: onRemove, danger: true }] : []),
  ]
  if (items.length === 0) return null
  return <OverflowMenu label={`More for ${label}`} variant="invisible" items={items} />
}

function selectProps(label: string, select?: MetricTileSelect) {
  if (!select) return {}
  return {
    pressed: select.pressed,
    onPress: select.onToggle,
    disabled: select.disabled,
    linkLabel: select.pressed ? `${label}, on Home` : `${label}, pin to Home`,
    mark: select.pressed ? (
      <>
        <Check size={12} aria-hidden />
        On Home
      </>
    ) : undefined,
    actions: select.disabled ? undefined : (
      <Button
        variant="invisible"
        size="small"
        className="metric-tile__toggle"
        tabIndex={-1}
        aria-hidden="true"
        disabled={select.busy}
        onClick={select.onToggle}
      >
        {select.pressed ? (
          <>
            <PinOff size={14} aria-hidden />
            Unpin
          </>
        ) : (
          <>
            <Pin size={14} aria-hidden />
            Pin
          </>
        )}
      </Button>
    ),
  }
}

function StatusLine({ status }: { status: MetricStatus }) {
  return (
    <p
      className="metric-tile__state"
      data-tone={status.tone}
      title={status.detail ? `${status.label} · ${status.detail}` : status.label}
    >
      <span className="metric-tile__state-dot" aria-hidden="true" />
      {status.label}
      {status.detail && <span className="metric-tile__state-plan"> · {status.detail}</span>}
    </p>
  )
}

function ReadyTile({
  props,
  state,
}: {
  props: MetricTileProps
  state: Extract<MetricTileState, { kind: 'ready' }>
}) {
  const { label, href, source, updated, stale, onAsk, onRemove, problem, select, status, onOpen } =
    props
  const shown = useCountUp(state.count, state.value)
  const picked = selectProps(label, select)
  const { wide, finding, shaped } = props
  const alert = status?.tone === 'bad'
  const figure = shaped ? state.figure : undefined
  const chart = figure ? <TileFigure data={figure} alert={alert} wide={wide} /> : undefined
  return (
    <MetricCard
      {...picked}
      label={label}
      track={props.track}
      showSource={props.showSource}
      href={onOpen ? undefined : href}
      onOpen={onOpen}
      mark={picked.mark}
      state="ready"
      stale={stale}
      value={shown}
      delta={state.change}
      vs={shaped ? state.vs : undefined}
      whole={shaped && !select}
      spark={state.spark}
      shape={shaped ? (figure?.shape ?? 'single') : undefined}
      wide={wide}
      figure={
        wide && finding ? (
          <div className="metric-tile__wide">
            {chart}
            <div className="metric-tile__finding">
              <p className="metric-tile__finding-text">
                {finding.headline}
                {finding.detail && <span> {finding.detail}</span>}
              </p>
              {finding.actions && (
                <div className="metric-tile__finding-actions">{finding.actions}</div>
              )}
            </div>
          </div>
        ) : (
          chart
        )
      }
      foot={
        source || updated || stale ? (
          <Foot source={source} updated={updated} stale={stale} staleLabel={props.staleLabel} />
        ) : undefined
      }
      actions={
        select ? (
          picked.actions
        ) : shaped && (onAsk || onRemove) ? (
          <CardMenu
            label={label}
            onAsk={onAsk}
            onRemove={onRemove}
            removeLabel={props.removeLabel}
          />
        ) : onAsk || onRemove ? (
          <Actions
            label={label}
            onAsk={onAsk}
            onRemove={onRemove}
            removeLabel={props.removeLabel}
          />
        ) : undefined
      }
    >
      {status && <StatusLine status={status} />}
      {state.note && <p className="metric-tile__why metric-tile__note">{state.note}</p>}
      {problem && <Problem problem={problem} />}
      {props.after}
    </MetricCard>
  )
}

export function MetricTile(props: MetricTileProps) {
  const { label, state, href, source, updated, stale, onRemove, select, onOpen } = props
  if (state.kind === 'ready') return <ReadyTile props={props} state={state} />
  const fresh = source || updated || stale
  const picked = selectProps(label, select)
  return (
    <MetricCard
      {...picked}
      label={label}
      track={props.track}
      showSource={props.showSource}
      href={onOpen ? undefined : href}
      onOpen={onOpen}
      state={state.kind}
      stale={stale}
      foot={
        fresh ? (
          <Foot source={source} updated={updated} stale={stale} staleLabel={props.staleLabel} />
        ) : undefined
      }
      actions={
        select ? (
          picked.actions
        ) : onRemove && props.shaped ? (
          <CardMenu label={label} onRemove={onRemove} removeLabel={props.removeLabel} />
        ) : onRemove ? (
          <Actions label={label} onRemove={onRemove} removeLabel={props.removeLabel} />
        ) : undefined
      }
    >
      {state.kind === 'loading' ? (
        <div className="metric-tile__figure" aria-busy="true">
          <Skeleton className="metric-tile__skeleton-value" />
          <Skeleton className="metric-tile__skeleton-chip" />
        </div>
      ) : (
        <Unavailable state={state} />
      )}
      {props.status && <StatusLine status={props.status} />}
      {props.after}
    </MetricCard>
  )
}

export function MetricTileGrid({ label, children }: { label: string; children: ReactNode }) {
  return <MetricCardGrid label={label}>{children}</MetricCardGrid>
}

export interface MetricTileAddAction {
  label: string
  onClick: () => void
  ask?: boolean
}

export function MetricTileAdd({
  label,
  hint,
  onClick,
  actions,
  disabled,
  first = false,
}: {
  label: string
  hint?: string
  onClick?: () => void
  actions?: MetricTileAddAction[]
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
      actions={
        actions?.length ? (
          <>
            {actions.map((action) => (
              <Button
                key={action.label}
                variant="secondary"
                size="small"
                disabled={disabled}
                onClick={action.onClick}
              >
                {action.ask && <Sparkles size={14} aria-hidden />}
                {action.label}
              </Button>
            ))}
          </>
        ) : undefined
      }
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
      <h3 className="metric-tile__label" title={title}>
        {title}
      </h3>
      <div className="metric-tile__unavailable">
        {hint && <p className="metric-tile__unavailable-line">{hint}</p>}
        {action && <div className="metric-tile__unavailable-actions">{action}</div>}
      </div>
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
  note,
  onOpen,
  track,
}: {
  onOpen?: () => void
  track?: MetricTrack
  label: string
  value: string
  href: string
  from?: string
  at?: string | null
  tag?: string
  tagHint?: string
  change?: MetricChange
  stale?: boolean
  note?: string
}) {
  return (
    <AppLink
      href={href}
      className="metric-tile metric-tile--suggested"
      data-state="suggested"
      data-link=""
      data-stale={stale ? '' : undefined}
      data-track-item={track?.item}
      data-track-kind={track?.kind}
      aria-haspopup={onOpen ? 'dialog' : undefined}
      onClick={(event) => {
        if (!onOpen || event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0)
          return
        event.preventDefault()
        onOpen()
      }}
    >
      <span className="metric-tile__head">
        <span className="metric-tile__label" title={label}>
          {label}
        </span>
        {!note && (
          <span className="metric-tile__tag" title={tagHint}>
            {tag}
          </span>
        )}
      </span>
      <span className="metric-tile__top">
        <span className="metric-tile__value">{value}</span>
      </span>
      <span className="metric-tile__chips">{change && <DeltaChip {...change} />}</span>
      {note && (
        <span className="metric-tile__why" title={note}>
          {note}
        </span>
      )}
      {note && (
        <span className="metric-tile__source-line" title={tagHint}>
          {stale && <span className="metric-tile__stale">Stale · </span>}
          {tag}
          {at ? ' · ' : ''}
          {at && <Timestamp value={at} mode="relative" focusable={false} />}
        </span>
      )}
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
