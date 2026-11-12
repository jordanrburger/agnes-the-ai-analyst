export const CERTIFIED_QUERIES_PATH = '/certified-queries'

export function certifiedQueryPath(ref: string): string {
  return `${CERTIFIED_QUERIES_PATH}/${encodeURIComponent(ref)}`
}

export function certifiedQueryRefFromHref(href: string): string {
  const path = href.split(/[?#]/, 1)[0] ?? ''
  const rest = path.startsWith(`${CERTIFIED_QUERIES_PATH}/`)
    ? path.slice(CERTIFIED_QUERIES_PATH.length + 1)
    : ''
  return decodeURIComponent(rest)
}
