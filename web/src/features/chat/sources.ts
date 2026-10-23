import type { SourceState } from '@keboola/design'
import type { SourceClaim } from './model'

export const CITATION_KINDS = ['table', 'metric', 'glossary', 'document'] as const
export type CitationKind = (typeof CITATION_KINDS)[number]

export const isCitationKind = (kind: string): kind is CitationKind =>
  CITATION_KINDS.some((known) => known === kind)

export const SOURCES_VISIBLE = 4

const KIND_WORD: Readonly<Record<string, string>> = {
  table: 'table',
  metric: 'metric',
  glossary: 'glossary',
  document: 'document',
  artifact: 'artifact',
  memory: 'memory item',
  decision: 'company decision',
  assumption: 'assumes',
}

const RECORD_KINDS: ReadonlySet<string> = new Set(['memory', 'decision'])

export const UNVERIFIED_TITLE =
  'No tool call in this turn touched this — the answer named it, nothing ran on it.'

export interface AssumptionOrigin {
  label: string
  title: string
}

const ORIGINS: Readonly<Record<string, AssumptionOrigin>> = {
  user: { label: 'from your question', title: 'Your question said or implied this.' },
  definition: {
    label: 'from a definition',
    title: 'A metric definition, semantic model, glossary term or knowledge-base document says so.',
  },
  data: {
    label: 'data gap',
    title: 'The data does not carry what the question needs, so a proxy or a subset stood in.',
  },
  judgment: {
    label: 'own judgment',
    title:
      "The answer's own choice — nothing in the question, the definitions or the data settles it.",
  },
}

export const UNSTATED_ORIGIN: AssumptionOrigin = {
  label: 'origin not stated',
  title: 'The answer did not say where this assumption came from.',
}

export const JUDGMENT_TITLE =
  'Chosen by the answer itself — nothing in the question, the definitions or the data settles it.'

export const originOf = (origin: string | null | undefined): AssumptionOrigin =>
  (origin ? ORIGINS[origin] : undefined) ?? UNSTATED_ORIGIN

export const isAssumption = (claim: SourceClaim) => claim.kind === 'assumption'

export const provenanceOf = (claims: readonly SourceClaim[]) =>
  claims.filter((c) => !isAssumption(c))

export const assumptionsOf = (claims: readonly SourceClaim[]) => claims.filter(isAssumption)

export const judgedCount = (assumptions: readonly SourceClaim[]) =>
  assumptions.filter((c) => c.origin === 'judgment').length

const FIGURE = /^\s*\|.*\|\s*$|!\[[^\]]*\]\([^)]*\)|```mermaid|<svg\b/im

export const hasFigure = (markdown: string) => FIGURE.test(markdown)

export const showsSourcesRow = (
  sources: { declared: boolean; claims: readonly SourceClaim[] },
  text: string,
): { sources: boolean; assumptions: boolean } => {
  const provenance = provenanceOf(sources.claims)
  const assumptions = assumptionsOf(sources.claims).length > 0
  const figure = hasFigure(text)
  if (!sources.declared && sources.claims.length === 0 && !figure) {
    return { sources: false, assumptions: false }
  }
  return { sources: provenance.length > 0 || figure, assumptions }
}

export const httpHref = (url: string | null | undefined): string =>
  typeof url === 'string' && /^https?:\/\//.test(url) ? url : ''

export const safeHref = (url: string | null | undefined): string =>
  typeof url === 'string' && (/^https?:\/\//i.test(url) || /^\/(?![/\\])/.test(url)) ? url : ''

export const artifactName = (claim: SourceClaim): string =>
  claim.title?.trim() || claim.ref || 'Untitled artifact'

const recordName = (claim: SourceClaim): string => claim.title?.trim() || claim.ref

export const claimName = (claim: SourceClaim): string =>
  claim.kind === 'artifact'
    ? artifactName(claim)
    : RECORD_KINDS.has(claim.kind)
      ? recordName(claim)
      : claim.ref

const asOf = (iso: string): string => {
  const date = new Date(iso)
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

export const claimLabel = (claim: SourceClaim): string => {
  if (claim.kind !== 'artifact') return claimName(claim)
  const bits = [
    Number.isInteger(claim.version) ? `v${claim.version}` : '',
    claim.query ?? '',
    claim.refreshed_at ? `data as of ${asOf(claim.refreshed_at)}` : '',
  ].filter(Boolean)
  return [artifactName(claim), ...bits].join(' · ')
}

export const claimHref = (claim: SourceClaim): string => {
  const ref = claim.ref
  if (!ref) return ''
  const encoded = encodeURIComponent(ref)
  switch (claim.kind) {
    case 'table':
      return `/catalog/t/${encoded}`
    case 'metric':
      return `/semantic-layer?tab=all_metrics&q=${encoded}`
    case 'glossary':
      return `/semantic-layer?tab=all_glossary&q=${encoded}`
    case 'document':
      return safeHref(claim.url)
    case 'artifact':
      return httpHref(claim.url)
    default:
      return ''
  }
}

export const claimState = (claim: SourceClaim): SourceState =>
  claim.verified === true ? 'verified' : claim.verified === false ? 'unverified' : 'neutral'

export const claimKindWord = (claim: SourceClaim): string => KIND_WORD[claim.kind] ?? claim.kind

export const claimTitle = (claim: SourceClaim): string | undefined => {
  if (claim.verified === false) return UNVERIFIED_TITLE
  if (claim.verified !== true) return undefined
  if (claim.kind === 'artifact') return 'The agent read this artifact in this turn.'
  if (RECORD_KINDS.has(claim.kind)) return `${claim.ref}, available to this conversation.`
  return 'A tool call in this turn used this.'
}

const escapeLinkText = (text: string) => text.replace(/([\\[\]])/g, '\\$1')

const FENCE = /^(\s*)(`{3,}|~{3,})/

export const linkArtifactIds = (markdown: string, claims: readonly SourceClaim[]): string => {
  const byId = new Map<string, SourceClaim>()
  claims
    .filter((c) => c.kind === 'artifact' && httpHref(c.url))
    .forEach((c) => {
      if (c.ref) byId.set(c.ref, c)
      if (c.share_id) byId.set(c.share_id, c)
    })
  if (byId.size === 0) return markdown
  let fence = ''
  return markdown
    .split('\n')
    .map((line) => {
      const match = FENCE.exec(line)
      if (match?.[2]) {
        const marker = match[2].charAt(0)
        if (!fence) fence = marker
        else if (fence === marker) fence = ''
        return line
      }
      if (fence) return line
      return line.replace(/`([^`\n]+)`/g, (whole, code: string) => {
        const claim = byId.get(code.trim())
        return claim ? `[${escapeLinkText(artifactName(claim))}](${httpHref(claim.url)})` : whole
      })
    })
    .join('\n')
}
