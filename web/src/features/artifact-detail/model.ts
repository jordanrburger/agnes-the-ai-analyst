import { SHARING_LABEL } from '../../patterns'
import type { ArtifactDetail, ArtifactVersion, PageContext } from './api'

export type Level = PageContext['level']
export type Reach = 'public' | 'everyone' | 'groups'

const ORDER: readonly Level[] = ['read', 'contribute', 'manage', 'owner', 'admin']

export const atLeast = (level: Level, want: Level) => ORDER.indexOf(level) >= ORDER.indexOf(want)

export const listHref = (value: string | undefined): string => {
  const rewritten = value?.startsWith('/artifacts-filters')
    ? `/artifacts${value.slice('/artifacts-filters'.length)}`
    : value
  if (
    rewritten &&
    (rewritten === '/artifacts' || rewritten.startsWith('/artifacts?')) &&
    !rewritten.includes('\\') &&
    !rewritten.includes('//')
  )
    return rewritten
  return '/artifacts'
}

export const reachChoice = (artifact: ArtifactDetail): Reach =>
  artifact.visibility === 'public'
    ? 'public'
    : artifact.instance_audience === 'everyone'
      ? 'everyone'
      : 'groups'

export const reachLabel = (artifact: ArtifactDetail, publicLinks: boolean): string => {
  const choice = reachChoice(artifact)
  return SHARING_LABEL[choice === 'public' && !publicLinks ? 'groups' : choice]
}

export const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`

export const peopleCount = (count: number) =>
  `${count} ${count === 1 ? 'person' : 'people'} shared directly`

export const accessMeta = (artifact: ArtifactDetail, context: PageContext): string => {
  const groups = (context.shared_groups ?? []).length
  const people = context.shared_people_count
  return [
    reachLabel(artifact, context.public_links),
    ...(groups > 0 || people === 0 ? [plural(groups, 'group')] : []),
    ...(people > 0 ? [peopleCount(people)] : []),
  ].join(' · ')
}

export const metaLine = (artifact: ArtifactDetail, context: PageContext): string[] => [
  reachLabel(artifact, context.public_links),
  ...(artifact.head_version ? [`Current version v${artifact.head_version}`] : []),
  ...(context.threads_open > 0 ? [`${plural(context.threads_open, 'open comment')}`] : []),
]

export interface ShareLink {
  label: string
  url: string
}

export const shareLinks = (artifact: ArtifactDetail): ShareLink[] =>
  artifact.url
    ? [
        { label: 'reader', url: artifact.url },
        ...(artifact.review_url ? [{ label: 'review', url: artifact.review_url }] : []),
        { label: 'presentation', url: `${artifact.url}#present` },
        ...(artifact.raw_url ? [{ label: 'raw', url: artifact.raw_url }] : []),
      ]
    : []

const hasCollectionShareId = (value: string | null | undefined): value is string =>
  Boolean(value && /^[A-Za-z0-9_-]{1,128}$/.test(value))

export const collectionPath = (
  collection: unknown,
  value: unknown,
  currentShareId?: string | null,
): string[] => {
  if (!hasCollectionShareId(typeof collection === 'string' ? collection : undefined)) return []
  const parent = collection as string
  if (parent === currentShareId) return []
  if (typeof value !== 'string' || value.length > 1031) return [parent]
  const ids = value.split(',')
  return ids.length <= 8 &&
    ids.every(hasCollectionShareId) &&
    new Set(ids).size === ids.length &&
    ids.at(-1) === parent &&
    !ids.includes(currentShareId ?? '')
    ? ids
    : [parent]
}

export const memberCollectionPath = (ancestors: string[], shareId?: string | null): string[] => {
  if (!hasCollectionShareId(shareId)) return []
  const path = [...ancestors, shareId]
  return path.length <= 8 && new Set(path).size === path.length ? path : [shareId]
}

export const collectionManageHref = (
  artifactId: string,
  collectionShareId?: string | null,
  path?: string[],
) => {
  const canonical = `/artifacts/${encodeURIComponent(artifactId)}`
  const ids = collectionPath(collectionShareId, path?.join(','))
  if (!ids.length) return canonical
  const query = new URLSearchParams({ collection: ids.at(-1)! })
  if (path?.length) query.set('collection_path', ids.join(','))
  return `${canonical}?${query}`
}

export const collectionReaderHref = (
  memberUrl: string | null | undefined,
  collectionUrl: string | null | undefined,
  collectionShareId?: string | null,
  path?: string[],
  hints?: Record<string, string>,
): string | null => {
  if (!memberUrl) return null
  try {
    const homepage = new URL(collectionUrl || memberUrl)
    const member = new URL(memberUrl, homepage)
    if (
      !['https:', 'http:'].includes(homepage.protocol) ||
      member.origin !== homepage.origin ||
      !/^\/p\/[A-Za-z0-9_-]+(?:\/pages\/[A-Za-z0-9_-]+)?(?:\/v\/[1-9]\d*)?\/?$/.test(
        member.pathname,
      )
    )
      return memberUrl
    const ids = collectionPath(collectionShareId, path?.join(','), member.pathname.split('/')[2])
    const query = new URLSearchParams()
    for (const key of ['v', 'vs']) {
      const value = member.searchParams.get(key)
      if (value && /^[1-9]\d{0,8}$/.test(value)) query.set(key, value)
    }
    if (ids.length) {
      query.set('collection', ids.at(-1)!)
      if (path?.length) query.set('collection_path', ids.join(','))
      for (const [key, value] of Object.entries(collectionViewHints(hints ?? {})))
        query.set(key, value)
    }
    member.search = query.toString()
    member.hash = ''
    return member.href
  } catch {
    return memberUrl
  }
}

export const readerVersion = (value: unknown): number | undefined => {
  const number =
    typeof value === 'number'
      ? value
      : typeof value === 'string' && /^[1-9]\d{0,8}$/.test(value)
        ? Number(value)
        : NaN
  return Number.isSafeInteger(number) && number > 0 && number <= 999999999 ? number : undefined
}

export const collectionViewHints = (raw: Record<string, unknown>): Record<string, string> => {
  const result: Record<string, string> = {}
  for (const [key, maximum, minimum] of [
    ['collection_position', 10000000, 0],
    ['collection_offset', 100000, 0],
    ['collection_limit', 100, 1],
  ] as const) {
    const input = raw[key]
    const value = typeof input === 'number' && Number.isSafeInteger(input) ? String(input) : input
    if (
      typeof value === 'string' &&
      /^\d{1,8}$/.test(value) &&
      Number(value) >= minimum &&
      Number(value) <= maximum
    )
      result[key] = String(Number(value))
  }
  if (typeof raw.collection_q === 'string' && raw.collection_q.length <= 200)
    result.collection_q = raw.collection_q
  return result
}

export const isTrashed = (artifact: ArtifactDetail) => artifact.status === 'trashed'

export const VERSIONS_SHOWN = 10

export const sortedVersions = (versions: ArtifactVersion[]): ArtifactVersion[] =>
  [...versions].sort((a, b) => b.number - a.number)

export const firstVersions = (versions: ArtifactVersion[], head: number | null | undefined) => {
  const sorted = sortedVersions(versions)
  const headRow = sorted.find((v) => v.number === head)
  const others = sorted.filter((v) => v.number !== head)
  const shown = headRow
    ? [headRow, ...others.slice(0, VERSIONS_SHOWN - 1)]
    : others.slice(0, VERSIONS_SHOWN)
  return sorted.filter((v) => shown.includes(v))
}

export const parseKeywords = (value: string): string[] =>
  value
    .split(',')
    .map((part) => part.trim().toLowerCase())
    .filter((part, index, all) => part && all.indexOf(part) === index)

export const KEYWORDS_MAX = 20
export const KEYWORD_MAX_CHARS = 40
export const SUMMARY_MAX = 2000

export const keywordsProblem = (keywords: string[]): string | null =>
  keywords.length > KEYWORDS_MAX || keywords.some((k) => k.length > KEYWORD_MAX_CHARS)
    ? `At most ${KEYWORDS_MAX} tags of at most ${KEYWORD_MAX_CHARS} characters.`
    : null

export type DiffLineKind = 'add' | 'remove' | 'context' | 'hunk' | 'meta'

export interface DiffLine {
  kind: DiffLineKind
  text: string
  oldNumber: number | null
  newNumber: number | null
  gap?: number
}

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/

export const parseUnified = (unified: string): DiffLine[] => {
  let oldLine = 0
  let newLine = 0
  return unified
    .split('\n')
    .filter((line, index, all) => !(index === all.length - 1 && line === ''))
    .map((line): DiffLine => {
      const hunk = HUNK.exec(line)
      if (hunk) {
        const start = Number(hunk[1])
        const gap = Math.max(0, start - (oldLine || 1))
        oldLine = start
        newLine = Number(hunk[2])
        return { kind: 'hunk', text: line, oldNumber: null, newNumber: null, gap }
      }
      if (line.startsWith('+++') || line.startsWith('---'))
        return { kind: 'meta', text: line, oldNumber: null, newNumber: null }
      if (line.startsWith('+'))
        return { kind: 'add', text: line.slice(1), oldNumber: null, newNumber: newLine++ }
      if (line.startsWith('-'))
        return { kind: 'remove', text: line.slice(1), oldNumber: oldLine++, newNumber: null }
      return { kind: 'context', text: line.slice(1), oldNumber: oldLine++, newNumber: newLine++ }
    })
    .filter((line) => line.kind !== 'meta' && !(line.kind === 'hunk' && line.gap === 0))
}

export const foldText = (gap: number) => `⋯ ${gap} unchanged line${gap === 1 ? '' : 's'}`

export const gateText = (reason: unknown) =>
  reason === 'password'
    ? 'This artifact is password-protected. Open it once to unlock it on the reader host, then reopen this comparison.'
    : 'Open the artifact once to sign in on the reader host, then reopen this comparison.'

export const embedSrc = (
  readerUrl: string,
  number: number,
  other: number,
  code: string | undefined,
) => {
  const params = [
    ...(code ? [`c=${encodeURIComponent(code)}`] : []),
    ...(other !== number ? [`vs=${encodeURIComponent(String(other))}`] : []),
  ]
  return `${readerUrl}/v/${encodeURIComponent(String(number))}/embed${params.length ? `?${params.join('&')}` : ''}`
}

export const comparePair = (a: number, b: number): [number, number] => (a < b ? [a, b] : [b, a])

export const topicHref = (keyword: string) =>
  `/artifacts?topic=${encodeURIComponent(JSON.stringify(keyword.replace(/\\/g, '\\\\').replace(/,/g, '\\,')))}`

export const retainedSectionOpen = (
  chosen: Readonly<Record<string, boolean>>,
  sectionId: string,
  hash: string,
): boolean | undefined => chosen[sectionId] ?? (sectionId === hash ? true : undefined)
