import { AppLink } from '../../../patterns/AppLink'
import { Card } from '@keboola/design'
import type { ReactNode } from 'react'
import { METRIC_DEFINITIONS, MetricLabel, type MetricId } from '../ui'

export interface DrillDown {
  label: string
  href: string
}

export interface MetricCardProps {
  metric: MetricId
  value: string
  unknown?: boolean
  basis: ReactNode
  drill: DrillDown
  children?: ReactNode
}

export function MetricCard({ metric, value, unknown, basis, drill, children }: MetricCardProps) {
  return (
    <Card bordered padding="none">
      <Card.Content padded>
        <section
          aria-label={METRIC_DEFINITIONS[metric].label}
          className="tw:flex tw:h-full tw:flex-col tw:gap-2"
        >
          <MetricLabel id={metric} />
          <strong
            className="tw:text-2xl"
            style={{ color: unknown ? 'var(--ds-warn-ink)' : 'var(--ds-text-primary)' }}
          >
            {value}
          </strong>
          <span className="tw:text-sm" style={{ color: 'var(--ds-text-secondary)' }}>
            {basis}
          </span>
          {children}
          <AppLink href={drill.href} className="tw:mt-auto tw:text-sm">
            {drill.label}
          </AppLink>
        </section>
      </Card.Content>
    </Card>
  )
}
