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
  Boolean(value && value.length <= 200)

export const collectionManageHref = (artifactId: string, collectionShareId?: string | null) => {
  const canonical = `/artifacts/${encodeURIComponent(artifactId)}`
  return hasCollectionShareId(collectionShareId)
    ? `${canonical}?collection=${encodeURIComponent(collectionShareId)}`
    : canonical
}

export const collectionReaderHref = (
  memberUrl: string | null | undefined,
  collectionUrl: string | null | undefined,
  collectionShareId?: string | null,
): string | null => {
  if (!memberUrl) return null
  if (!collectionUrl || !hasCollectionShareId(collectionShareId)) return memberUrl
  try {
    const homepage = new URL(collectionUrl)
    const member = new URL(memberUrl, homepage)
    if (
      !['https:', 'http:'].includes(homepage.protocol) ||
      member.origin !== homepage.origin ||
      !/^\/p\/[^/]+(?:\/v\/[1-9]\d*)?\/?$/.test(member.pathname)
    )
      return memberUrl
    member.searchParams.set('collection', collectionShareId)
    member.hash = ''
    return member.href
  } catch {
    return memberUrl
  }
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
