import type { ReactNode } from 'react'
import { AppLink } from './AppLink'
import { DeltaChip, type DeltaChipProps } from './DeltaChip'
import { Sparkline, type SparklineTone } from './Sparkline'
import './MetricCard.css'

export interface MetricCardProps {
  label: string
  value?: ReactNode
  delta?: DeltaChipProps
  spark?: number[]
  sparkTone?: SparklineTone
  href?: string
  current?: boolean
  foot?: ReactNode
  actions?: ReactNode
  state?: string
  stale?: boolean
  children?: ReactNode
}

export function MetricCard({
  label,
  value,
  delta,
  spark,
  sparkTone,
  href,
  current,
  foot,
  actions,
  state,
  stale,
  children,
}: MetricCardProps) {
  return (
    <article
      className="metric-tile"
      data-state={state}
      data-stale={stale ? '' : undefined}
      data-link={href ? '' : undefined}
      data-current={current ? '' : undefined}
    >
      <h3 className="metric-tile__label">
        {href ? (
          <AppLink
            href={href}
            className="metric-tile__link"
            aria-current={current ? 'true' : undefined}
          >
            {label}
          </AppLink>
        ) : (
          label
        )}
      </h3>
      {value !== undefined && (
        <div className="metric-tile__figure">
          <p className="metric-tile__value">{value}</p>
          {delta && <DeltaChip {...delta} />}
        </div>
      )}
      {children}
      {spark && <Sparkline values={spark} tone={sparkTone} className="metric-tile__spark" />}
      {foot && <p className="metric-tile__foot">{foot}</p>}
      {actions && <div className="metric-tile__actions">{actions}</div>}
    </article>
  )
}

export function MetricCardGrid({
  label,
  columns,
  className,
  children,
}: {
  label: string
  columns?: 2 | 3 | 4
  className?: string
  children: ReactNode
}) {
  return (
    <div className={className ? `metric-tile-frame ${className}` : 'metric-tile-frame'}>
      <div
        className="metric-tile-grid"
        role="group"
        aria-label={label}
        data-columns={columns}
      >
        {children}
      </div>
    </div>
  )
}
