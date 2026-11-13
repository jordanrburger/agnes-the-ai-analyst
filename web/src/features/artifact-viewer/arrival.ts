export interface Arrival {
  version: number | null
  comments: boolean
  thread: string | null
  present: boolean
}

const THREAD_RE = /^rv-thread-([A-Za-z0-9_-]{1,128})$/
const PRESENT_RE = /^present(?:=1)?$/

function hashKey(hash: string): string {
  const raw = hash.replace(/^#/, '')
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

export function readArrival(location: { search: string; hash: string }): Arrival {
  const params = new URLSearchParams(location.search)
  const raw = params.get('version') ?? ''
  const version = /^\d{1,6}$/.test(raw) && Number(raw) > 0 ? Number(raw) : null
  const key = hashKey(location.hash)
  const thread = THREAD_RE.exec(key)?.[1] ?? null
  return {
    version,
    comments: params.get('comments') === '1' || thread !== null,
    thread,
    present: PRESENT_RE.test(key),
  }
}

export function hasArrival(arrival: Arrival): boolean {
  return arrival.comments || arrival.present
}

export function withoutArrival(location: {
  pathname: string
  search: string
  hash: string
}): string {
  const params = new URLSearchParams(location.search)
  params.delete('comments')
  const rest = params.toString()
  const key = hashKey(location.hash)
  const hash = THREAD_RE.test(key) || PRESENT_RE.test(key) ? '' : location.hash
  return location.pathname + (rest ? `?${rest}` : '') + hash
}

export function withVersion(
  location: { pathname: string; search: string; hash: string },
  version: number | null,
): string {
  const params = new URLSearchParams(location.search)
  if (version === null) params.delete('version')
  else params.set('version', String(version))
  const rest = params.toString()
  return location.pathname + (rest ? `?${rest}` : '') + location.hash
}

export function arrivalVersion(asked: number | null, head: number | null): number | null {
  if (asked === null || head === null || asked >= head) return null
  return asked
}

export function stayOnReader(url: string): string {
  const cut = url.indexOf('#')
  const base = cut < 0 ? url : url.slice(0, cut)
  const hash = cut < 0 ? '' : url.slice(cut + 1)
  const joiner = base.includes('?') ? '&' : '?'
  return `${base}${joiner}reader=1${hash ? `#${hash}` : ''}`
}
