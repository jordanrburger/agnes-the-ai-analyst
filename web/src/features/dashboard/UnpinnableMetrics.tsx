import { ButtonInline, Collapsible } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { pluralize } from '../../patterns'
import type { MetricCandidate } from './api'
import { briefReason } from './metricTiles'

export interface UnpinnableMetric {
  metric: MetricCandidate
  reason: string
}

export function UnpinnableMetrics({ items }: { items: UnpinnableMetric[] }) {
  const title = `${pluralize(items.length, 'metric')} can’t be ${items.length === 1 ? 'a number' : 'numbers'} on Home`
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline color="muted" className="metric-gallery__unpinnable-toggle">
          <ChevronRight className="metric-gallery__unpinnable-chevron" aria-hidden />
          {title}
        </ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <ul className="metric-gallery__unpinnable" aria-label={title}>
          {items.map(({ metric, reason }) => (
            <li key={metric.metric_id} className="metric-gallery__unpinnable-item">
              <span className="metric-gallery__unpinnable-name" title={metric.label}>
                {metric.label}
              </span>
              <span className="metric-gallery__unpinnable-reason">{briefReason(reason)}</span>
            </li>
          ))}
        </ul>
      </Collapsible.Content>
    </Collapsible>
  )
}
