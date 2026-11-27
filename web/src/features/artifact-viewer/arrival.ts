export interface Arrival {
  version: number | null
  comments: boolean
  thread: string | null
  present: boolean
  slide: number | null
}

const THREAD_RE = /^rv-thread-([A-Za-z0-9_-]{1,128})$/
const PRESENT_RE = /^present(?:=([1-9][0-9]{0,4}))?$/

function hashKey(hash: string): string {
  const raw = hash.replace(/^#/, '')
  try {
    return decodeURIComponent(raw)
  } catch {
    return raw
  }
}

function slideFrom(key: string): number | null {
  const n = PRESENT_RE.exec(key)?.[1]
  return n && Number(n) <= 10000 ? Number(n) : null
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
    slide: slideFrom(key),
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

export function arrivalVersion(
  asked: number | null,
  head: number | null,
  available: readonly number[],
): number | null {
  if (asked === null || head === null || asked === head || !available.includes(asked)) return null
  return asked
}

const SECTION_RE = /^[A-Za-z0-9_.:%-]{1,200}$/

export function sectionHash(hash: string): string {
  const raw = hash.replace(/^#/, '')
  if (!SECTION_RE.test(raw)) return ''
  const key = hashKey(hash)
  if (THREAD_RE.test(key) || PRESENT_RE.test(key) || key === 'lifecycle') return ''
  return `#${raw}`
}

const PASSAGE_RE =
  /^(?:[A-Za-z0-9!$&'()*+,\-./:;=?@_~%]{0,512}&)?agnes-passage=[A-Za-z0-9!'()*\-._~%]{1,4100}$/
const PASSAGE_MAX = 4200

export function passageHash(hash: string): string {
  const raw = hash.replace(/^#/, '')
  return raw.length <= PASSAGE_MAX && PASSAGE_RE.test(raw) ? `#${raw}` : ''
}

const PAGE_RE = /^[A-Za-z0-9_-]{1,128}$/

export function passageLink(
  readerUrl: string | null | undefined,
  version: number | null,
  pageId: string | null,
  fragment: unknown,
): string | null {
  if (!readerUrl || typeof fragment !== 'string') return null
  if (!version || !Number.isInteger(version) || version < 1 || version >= 1_000_000_000) return null
  if (pageId !== null && !PAGE_RE.test(pageId)) return null
  const hash = passageHash(fragment)
  if (!hash) return null
  let url: URL
  try {
    url = new URL(readerUrl)
  } catch {
    return null
  }
  const base = url.pathname.replace(/\/+$/, '')
  url.pathname = `${base}${pageId ? `/pages/${pageId}` : ''}/v/${version}`
  url.search = ''
  url.hash = ''
  return url.href + hash
}

export function documentHash(hash: string): string {
  return passageHash(hash) || (hashKey(hash).startsWith('pd-') ? '' : sectionHash(hash))
}

export function arrivesAtPlace(location: { search: string; hash: string }): boolean {
  const arrival = readArrival(location)
  return arrival.thread !== null || arrival.present || documentHash(location.hash) !== ''
}

export function reviewHref(reviewUrl: string, version?: number | null): string {
  return `${reviewUrl}${version ? `?v=${version}` : ''}`
}

const UTM_PARAMS = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content'] as const
const UTM_UNSAFE = /[\p{Cc}\p{Cs}\p{Cf}\p{Zl}\p{Zp}]/u

export function utmTags(search: string): [string, string][] {
  const params = new URLSearchParams(search)
  return UTM_PARAMS.flatMap((name): [string, string][] => {
    const value = params.get(name)
    return value && value.length <= 100 && !UTM_UNSAFE.test(value) ? [[name, value]] : []
  })
}

const LANG_RE = /^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}$/

export function validLanguage(value: string | null | undefined): value is string {
  return typeof value === 'string' && LANG_RE.test(value)
}

export function withLanguage(href: string, lang: string | null): string {
  if (!validLanguage(lang)) return href
  try {
    const url = new URL(href)
    url.searchParams.set('lang', lang)
    return url.toString()
  } catch {
    return href
  }
}

export function linkLanguage(search: string): string | null {
  const values = new URLSearchParams(search).getAll('lang')
  const value = values.length === 1 ? values[0] : null
  return validLanguage(value) ? value : null
}
