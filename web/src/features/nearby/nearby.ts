import type { components } from '../../api/schema'
import { ApiError } from '../../api/errors'
import { readBootstrap } from '../../bootstrap'
import { formatPercent } from '../../patterns/numberFormat'

export type NearbyResponse = components['schemas']['ArtifactNearbyResponse']
type NearbyItem = components['schemas']['ArtifactNearbyItem']
export type NearbyResult = Omit<NearbyItem, 'explanation'> & {
  explanation?: NearbyItem['explanation'] | null
}
export type NearbyPair = components['schemas']['ArtifactNearbyPair']
export type NearbyIndex = NearbyResponse['index']

export const NEARBY_LIMIT = 5
export const NOTHING_CLOSE = 'Nothing close enough to show.'
export const PARTIAL = 'Some artifacts were left out while they are being updated.'
const UNAVAILABLE = 'Nearby artifacts are not available right now. Try again later.'
const NO_HEADING = 'Text without a heading'
const PAGE_ID = /^[A-Za-z0-9_-]{1,128}$/

export function nearbyOn(): boolean {
  if (typeof document === 'undefined') return false
  try {
    return readBootstrap().switches?.better_search === true
  } catch {
    return false
  }
}

export function isNearbyOff(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 404) return false
  const detail = error.detail
  return (
    typeof detail === 'object' &&
    detail !== null &&
    'error' in detail &&
    detail.error === 'better_search_disabled'
  )
}

export const lastHeading = (path: string): string => (path.split(' > ').at(-1) ?? '').trim()

export const headingLabel = (path: string): string => lastHeading(path) || NO_HEADING

export interface Explained {
  coverage: number
  source: string
  target: string
  terms: string[]
}

const clamp = (value: number): number =>
  Number.isFinite(value) ? Math.min(100, Math.max(0, Math.round(value))) : 0

export function explain(item: NearbyResult): Explained {
  const given = item.explanation
  const first = item.pairs[0]
  if (!given) {
    return {
      coverage: clamp(item.score * 100),
      source: lastHeading(first?.source_heading ?? ''),
      target: lastHeading(first?.heading ?? ''),
      terms: [],
    }
  }
  return {
    coverage: clamp(given.coverage_pct),
    source: given.top_pair?.source_heading ?? '',
    target: given.top_pair?.heading ?? '',
    terms: given.shared_terms.filter((term) => term !== ''),
  }
}

export const coverageText = ({ coverage }: Explained): string =>
  `Covers ${formatPercent(coverage / 100)}`

export function explanationText(explained: Explained): string {
  const source = explained.source.trim()
  const target = explained.target.trim()
  const terms = explained.terms.map((term) => term.trim()).filter(Boolean)
  const parts: string[] = []
  if (source && target && source.toLowerCase() !== target.toLowerCase())
    parts.push(`Strongest match: “${source}” and “${target}”`)
  else if (target) parts.push(`Strongest match: “${target}”`)
  if (terms.length > 0) parts.push(`Shared terms: ${terms.join(', ')}`)
  return parts.join(' · ')
}

export interface Place {
  href: string
  external: boolean
}

export function placeOf(
  artifactId: string,
  pair: NearbyPair | undefined,
  pageId: string | null | undefined,
  readerUrl: string | null | undefined,
  pageLinks: boolean,
): Place {
  if (!readerUrl || !/^https?:\/\//.test(readerUrl)) {
    return { href: `/artifacts/${encodeURIComponent(artifactId)}`, external: false }
  }
  const base = readerUrl.replace(/\/+$/, '')
  const page = pair ? (pair.open.tool === 'artifact_read' ? null : pair.open.page_id) : pageId
  if (!pageLinks || !page || !PAGE_ID.test(page)) return { href: base, external: true }
  return { href: `${base}/pages/${page}`, external: true }
}

export const statusReason = (index: NearbyIndex): string => index.reason || UNAVAILABLE

export const emptyReason = (index: NearbyIndex): string => index.reason || NOTHING_CLOSE
