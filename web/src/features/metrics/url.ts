export const METRICS_PATH = '/metric-catalog'

export function findingPath(proposalId: string): string {
  return `/admin/improvement/proposals/${encodeURIComponent(proposalId)}`
}

export function metricPath(metricId: string): string {
  return `${METRICS_PATH}/${metricId.split('/').map(encodeURIComponent).join('/')}`
}

export function metricIdFromHref(href: string): string {
  const path = href.split(/[?#]/, 1)[0] ?? ''
  const rest = path.startsWith(`${METRICS_PATH}/`) ? path.slice(METRICS_PATH.length + 1) : ''
  return rest
    .split('/')
    .map((segment) => decodeURIComponent(segment))
    .join('/')
}
