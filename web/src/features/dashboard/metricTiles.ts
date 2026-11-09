import type { MetricCandidate, TileData } from './api'
import { tileView } from './tileView'

export const unpinnableReason = (value: TileData | undefined): string | null => {
  if (!value) return null
  const state = tileView(value).state
  if (state.kind !== 'unavailable') return null
  return value.error ?? (typeof state.message === 'string' ? state.message : state.title)
}

export const METRICS_GROUP = 'Metrics'

export const METRIC_SOURCE = 'Metric'

export const metricSearchText = (m: MetricCandidate) => [
  METRICS_GROUP,
  m.label,
  m.description,
  m.category ?? '',
]

export const metricWhyQuestion = (label: string) =>
  `Why is the metric “${label}” at its current value? Compare it with the previous period.`

export const metricHref = (metricId: string) => `/metric-catalog/${encodeURIComponent(metricId)}`

export const METRIC_UNAVAILABLE: Record<string, { title: string; message: string }> = {
  metric_gone: {
    title: 'This number was removed',
    message: 'The metric it came from is no longer defined.',
  },
  no_access: {
    title: 'You can’t see this number anymore',
    message: 'Your access to the data this metric reads ended.',
  },
  metrics_off: {
    title: 'Metrics on Home are off',
    message: 'An admin turned metrics on Home off on this instance.',
  },
}

export const briefReason = (reason: string) =>
  reason.replace(
    /, so (?:it can[’']t be (?:a|one) number|there[’']s no current number)[^.]*\./u,
    '.',
  )
