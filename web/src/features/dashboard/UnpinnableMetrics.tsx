import { ButtonInline, Collapsible } from '@keboola/design'
import { CollapsibleList, pluralize } from '../../patterns'
import type { MetricCandidate } from './api'

export interface UnpinnableMetric {
  metric: MetricCandidate
  reason: string
}

export function UnpinnableMetrics({ items }: { items: UnpinnableMetric[] }) {
  const title = `${pluralize(items.length, 'metric')} can’t be ${items.length === 1 ? 'a number' : 'numbers'} on Home`
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline color="link">{title} · Show why</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <CollapsibleList
          label={title}
          initialCount={items.length}
          items={items.map(({ metric, reason }) => ({
            id: metric.metric_id,
            summary: (
              <>
                <strong>{metric.label}</strong> · {reason}
              </>
            ),
          }))}
        />
      </Collapsible.Content>
    </Collapsible>
  )
}
