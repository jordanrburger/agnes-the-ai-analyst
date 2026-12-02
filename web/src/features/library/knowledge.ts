import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import {
  rankKnowledgeMatches,
  type KnowledgeMapGroup,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
} from '../../patterns'
import { pluralWord } from '../../patterns/pluralize'

interface GraphAttr {
  value?: unknown
}

export interface GraphSubject {
  id: string
  type: string
  aliases?: string[]
  attrs?: Record<string, GraphAttr | unknown>
  claim_count?: number
}

export interface GraphEdge {
  id: string
  src: string
  dst: string
  type: string
  attrs?: Record<string, GraphAttr | unknown>
}

export interface SourceRecord {
  kind: string
  id: string
  url: string | null
  label: string
}

export interface GraphClaim {
  id: string
  corpus_id: string
  corpus_file_id: string
  document: { name?: string; path?: string; source_url?: string | null }
  source_record?: SourceRecord
  quote: string
}

export interface KnowledgeClaims {
  items: GraphClaim[]
  more: boolean
}

export interface DocumentPreview {
  text: string | null
  filename: string | null
  reason: string | null
}

const EXCERPT_REACH = 320

export function excerptAround(text: string, quote: string): string {
  const at = text.indexOf(quote)
  if (at < 0) return text.length > EXCERPT_REACH * 2 ? `${text.slice(0, EXCERPT_REACH * 2)}…` : text
  const start = Math.max(0, at - EXCERPT_REACH)
  const end = Math.min(text.length, at + quote.length + EXCERPT_REACH)
  return `${start > 0 ? '…' : ''}${text.slice(start, end).trim()}${end < text.length ? '…' : ''}`
}

interface TypeCount {
  type: string
  count: number
}

export interface KnowledgeOverview {
  total: number
  relationships: number
  groups: KnowledgeMapGroup[]
  nodes: KnowledgeMapNode[]
  links: KnowledgeMapLink[]
  subjects: Map<string, GraphSubject>
}

export interface KnowledgeNeighbourhood {
  subjects: Map<string, GraphSubject>
  edges: GraphEdge[]
  capped?: boolean
}

export const KNOWLEDGE_KEYS = {
  overview: ['library', 'knowledge', 'overview'] as const,
  entity: (id: string) => ['library', 'knowledge', 'entity', id] as const,
  claims: (id: string) => ['library', 'knowledge', 'claims', id] as const,
  search: (term: string) => ['library', 'knowledge', 'search', term] as const,
  preview: (corpusId: string, fileId: string) =>
    ['library', 'knowledge', 'preview', corpusId, fileId] as const,
}

const SEARCH_LIMIT = 12
const EDGE_TYPES_SHOWN = 8
const EDGES_PER_TYPE = 100
const STANDALONE_TYPES_SHOWN = 4
const STANDALONE_PER_TYPE = 25

const IRREGULAR_PLURALS: Record<string, string> = { person: 'people', Person: 'People' }

export function typeLabel(type: string): string {
  const words = type.replace(/[_-]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function pluralLabel(type: string, count: number): string {
  const label = typeLabel(type)
  if (count === 1) return label
  const irregular = IRREGULAR_PLURALS[label]
  if (irregular) return irregular
  if (/[^aeiou]y$/i.test(label)) return `${label.slice(0, -1)}ies`
  if (/(s|x|ch|sh)$/i.test(label)) return `${label}es`
  return `${label}s`
}

export function relationLabel(type: string): string {
  return type.replace(/[_-]+/g, ' ').trim()
}

const attrValue = (attr: unknown): unknown =>
  attr && typeof attr === 'object' && 'value' in attr ? (attr as GraphAttr).value : attr

export function subjectName(subject: GraphSubject): string {
  const name = attrValue(subject.attrs?.name)
  if (typeof name === 'string' && name.trim()) return name.trim()
  const alias = subject.aliases?.[0] ?? subject.id
  const tail = alias.includes(':') ? alias.slice(alias.indexOf(':') + 1) : alias
  return typeLabel(tail)
}

const PROSE_ATTRS = ['summary', 'description']

function proseKey(subject: GraphSubject): string | null {
  for (const key of PROSE_ATTRS) {
    const value = attrValue(subject.attrs?.[key])
    if (typeof value === 'string' && value.trim()) return key
  }
  return null
}

export function subjectProse(subject: GraphSubject): string | null {
  for (const key of PROSE_ATTRS) {
    const value = attrValue(subject.attrs?.[key])
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return null
}

export function edgeRole(edge: GraphEdge): string | null {
  const role = attrValue(edge.attrs?.role)
  return typeof role === 'string' && role.trim() ? role.trim() : null
}

const textAttr = (subject: GraphSubject, key: string): string | null => {
  const value = attrValue(subject.attrs?.[key])
  return typeof value === 'string' && value.trim() ? value.trim() : null
}

function summaryAttrs(subject: GraphSubject): {
  title: string | null
  org: string | null
  keys: string[]
} {
  const titleKey = ['title', 'role'].find((key) => textAttr(subject, key))
  const title = titleKey ? textAttr(subject, titleKey) : null
  const orgKey = title ? ['org', 'organization'].find((key) => textAttr(subject, key)) : undefined
  return {
    title,
    org: orgKey ? textAttr(subject, orgKey) : null,
    keys: [titleKey, orgKey].filter((k): k is string => k !== undefined),
  }
}

const UNIT = /_(eur|usd|gbp|czk|chf|pct|percent)(?:_(k|m|bn))?$/i

export function factLabel(key: string): string {
  const unit = UNIT.exec(key)
  if (!unit) return typeLabel(key)
  const base = typeLabel(key.slice(0, unit.index))
  const currency = unit[1]!.toLowerCase()
  if (currency === 'pct' || currency === 'percent') return `${base} (%)`
  return `${base} (${currency.toUpperCase()}${unit[2] ? ` ${unit[2]}` : ''})`
}

export function subjectFacts(
  subject: GraphSubject,
  { inSummary = false }: { inSummary?: boolean } = {},
): { label: string; value: string }[] {
  const used = inSummary && subjectProse(subject) === null ? summaryAttrs(subject).keys : []
  return Object.entries(subject.attrs ?? {})
    .filter(([key]) => key !== 'name' && !used.includes(key))
    .filter(([key]) => !(inSummary && key === proseKey(subject)))
    .map(([key, attr]) => ({ key, value: attrValue(attr) }))
    .filter(({ value }) => typeof value === 'string' || typeof value === 'number')
    .map(({ key, value }) => ({ label: factLabel(key), value: String(value) }))
}

export function documentLabel(name: string): string {
  return name.replace(/(\.[a-z0-9]{2,5})\.md$/i, '$1')
}

export function refusedByViewAs(error: unknown): boolean {
  return error instanceof ApiError && error.code === 'view_as_read_only'
}

export function graphUnavailable(error: unknown): 'off' | 'unsupported' | null {
  if (!(error instanceof ApiError)) return null
  if (error.code === 'requires_postgres_backend') return 'unsupported'
  const detail = error.detail as { error?: unknown } | null | undefined
  return typeof detail === 'object' && detail !== null && detail.error === 'graph_disabled'
    ? 'off'
    : null
}

export function retryKnowledgeRead(failures: number, error: unknown): boolean {
  return failures < 1 && !refusedByViewAs(error) && graphUnavailable(error) === null
}

export function knowledgeApi(api: ApiClient) {
  const edges = async (edgeType: string) =>
    (await unwrap(
      api.POST('/api/graph/edges', {
        body: {
          edge_type: edgeType,
          limit: EDGES_PER_TYPE,
          extend_from: 'dst',
          include_claims: 0,
        },
      }),
    )) as { nodes?: GraphSubject[]; edges?: GraphEdge[] }

  const standalone = async (type: string) =>
    (
      (await unwrap(
        api.POST('/api/graph/search', {
          body: { type, limit: STANDALONE_PER_TYPE, include_claims: 0 },
        }),
      )) as { subjects?: GraphSubject[] }
    ).subjects ?? []

  return {
    overview: async (): Promise<KnowledgeOverview> => {
      const map = (await unwrap(api.GET('/api/graph/type-map'))) as {
        types: TypeCount[]
        total: number
        edge_types: TypeCount[]
      }
      const failures: unknown[] = []
      const noting = <T>(read: Promise<T>, fallback: T): Promise<T> =>
        read.catch((error: unknown) => {
          failures.push(error)
          return fallback
        })
      const subjects = new Map<string, GraphSubject>()
      const linkKeys = new Set<string>()
      const links: KnowledgeMapLink[] = []
      const shown = [...map.edge_types].sort((a, b) => b.count - a.count).slice(0, EDGE_TYPES_SHOWN)
      const batches = await Promise.all(shown.map((t) => noting(edges(t.type), null)))
      for (const batch of batches) {
        for (const subject of batch?.nodes ?? []) subjects.set(subject.id, subject)
        for (const edge of batch?.edges ?? []) {
          const key = `${edge.src}>${edge.dst}>${edge.type}`
          if (linkKeys.has(key) || edge.src === edge.dst) continue
          linkKeys.add(key)
          links.push({ source: edge.src, target: edge.dst, label: relationLabel(edge.type) })
        }
      }
      if (subjects.size === 0 && map.total > 0) {
        const types = [...map.types]
          .sort((a, b) => b.count - a.count)
          .slice(0, STANDALONE_TYPES_SHOWN)
        const found = await Promise.all(types.map((t) => noting(standalone(t.type), [])))
        for (const subject of found.flat()) subjects.set(subject.id, subject)
        if (subjects.size === 0 && failures.length > 0) throw failures[0]
      }
      const degree = new Map<string, number>()
      for (const link of links) {
        degree.set(link.source, (degree.get(link.source) ?? 0) + 1)
        degree.set(link.target, (degree.get(link.target) ?? 0) + 1)
      }
      const groups = [...map.types]
        .sort((a, b) => b.count - a.count)
        .map((t) => ({
          key: t.type,
          label: pluralLabel(t.type, t.count),
          one: typeLabel(t.type),
          count: t.count,
        }))
      const nodes = [...subjects.values()]
        .filter((s) => subjects.has(s.id))
        .map((s) => ({
          id: s.id,
          label: subjectName(s),
          group: s.type,
          weight: (degree.get(s.id) ?? 0) + (s.claim_count ?? 0) / 4,
        }))
      return {
        total: map.total,
        relationships: map.edge_types.reduce((sum, t) => sum + t.count, 0),
        groups,
        nodes,
        links: links.filter((l) => subjects.has(l.source) && subjects.has(l.target)),
        subjects,
      }
    },
    neighbourhood: async (id: string): Promise<KnowledgeNeighbourhood> => {
      const body = (await unwrap(
        api.POST('/api/graph/neighbors', {
          body: { subject_id: id, depth: 1, fanout: 100, limit: 120, include_claims: 0 },
        }),
      )) as {
        nodes?: GraphSubject[]
        edges?: GraphEdge[]
        truncated?: { fanout?: boolean; result?: boolean }
      }
      return {
        subjects: new Map((body.nodes ?? []).map((n) => [n.id, n])),
        edges: body.edges ?? [],
        capped: body.truncated?.fanout === true || body.truncated?.result === true,
      }
    },
    search: async (term: string): Promise<GraphSubject[]> =>
      (
        (await unwrap(
          api.POST('/api/graph/search', {
            body: { q: term, limit: SEARCH_LIMIT, include_claims: 0 },
          }),
        )) as { subjects?: GraphSubject[] }
      ).subjects ?? [],
    claims: async (id: string): Promise<KnowledgeClaims> => {
      const body = (await unwrap(
        api.GET('/api/graph/{subject_id}/claims', {
          params: { path: { subject_id: id }, query: { limit: 30 } },
        }),
      )) as { claims?: GraphClaim[]; limit_applied?: boolean }
      return { items: body.claims ?? [], more: body.limit_applied === true }
    },
    preview: async (corpusId: string, fileId: string): Promise<DocumentPreview> => {
      const body = (await unwrap(
        api.GET('/api/collections/{collection_id}/files/{file_id}/preview', {
          params: { path: { collection_id: corpusId, file_id: fileId } },
        }),
      )) as { kind?: string; text?: string | null; filename?: string; reason?: string }
      return {
        text: body.text ?? null,
        filename: body.filename ?? null,
        reason: body.reason ?? null,
      }
    },
  }
}

export type KnowledgeClient = ReturnType<typeof knowledgeApi>

export interface KnowledgeConnection {
  other: GraphSubject
  relations: string[]
  outgoing: boolean
  role: string | null
}

export interface KnowledgeConnectionGroup {
  type: string
  connections: KnowledgeConnection[]
}

export function groupConnections(
  entityId: string,
  neighbourhood: KnowledgeNeighbourhood,
  keepDocuments: boolean,
): KnowledgeConnectionGroup[] {
  const byOther = new Map<string, KnowledgeConnection>()
  for (const edge of neighbourhood.edges) {
    if (edge.src !== entityId && edge.dst !== entityId) continue
    const otherId = edge.src === entityId ? edge.dst : edge.src
    const other = neighbourhood.subjects.get(otherId)
    if (!other || otherId === entityId) continue
    if (other.type === 'document' && !keepDocuments) continue
    const relation = relationLabel(edge.type)
    const known = byOther.get(otherId)
    if (known) {
      if (!known.relations.includes(relation)) known.relations.push(relation)
      known.role ??= edgeRole(edge)
      continue
    }
    byOther.set(otherId, {
      other,
      relations: [relation],
      outgoing: edge.src === entityId,
      role: edgeRole(edge),
    })
  }
  const groups = new Map<string, KnowledgeConnection[]>()
  for (const connection of byOther.values()) {
    const list = groups.get(connection.other.type) ?? []
    list.push(connection)
    groups.set(connection.other.type, list)
  }
  return [...groups.entries()]
    .map(([type, connections]) => ({
      type,
      connections: connections.sort((a, b) =>
        subjectName(a.other).localeCompare(subjectName(b.other)),
      ),
    }))
    .sort(
      (a, b) =>
        b.connections.length - a.connections.length ||
        typeLabel(a.type).localeCompare(typeLabel(b.type)),
    )
}

export function sharedRelation(group: KnowledgeConnectionGroup): string | null {
  const first = group.connections[0]
  if (!first || first.relations.length !== 1) return null
  const relation = first.relations[0]!
  return group.connections.every(
    (c) => c.outgoing === first.outgoing && c.relations.length === 1 && c.relations[0] === relation,
  )
    ? relation
    : null
}

const SUMMARY_NAMES = 3
const SUMMARY_GROUPS = 2

function joinNames(names: string[]): string {
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

const BARE_WORDS = new Set(['for', 'in', 'at', 'of', 'with', 'by', 'to', 'on', 'from'])

function groupClause(group: KnowledgeConnectionGroup): string {
  const count = group.connections.length
  const kind = (count === 1 ? typeLabel(group.type) : pluralLabel(group.type, count)).toLowerCase()
  const named = count <= SUMMARY_NAMES
  const things = named
    ? joinNames(group.connections.map((c) => subjectName(c.other)))
    : `${count} ${kind}`
  const relation = sharedRelation(group)
  const outgoing = group.connections[0]?.outgoing ?? false
  if (relation && outgoing) {
    const typeWord = typeLabel(group.type).toLowerCase()
    const verb = relation.endsWith(` ${typeWord}`)
      ? relation.slice(0, -typeWord.length - 1)
      : relation
    if (!BARE_WORDS.has(verb)) return `${capitalise(verb)} ${things}`
  }
  return named ? `${capitalise(kind)}: ${things}` : `Linked to ${things}`
}

function withoutTypeWord(relation: string, type: string): string | null {
  const word = typeLabel(type).toLowerCase()
  return relation.endsWith(` ${word}`) ? relation.slice(0, -word.length - 1) : null
}

export function relationNote(group: KnowledgeConnectionGroup, subjectType: string): string | null {
  const relation = sharedRelation(group)
  if (!relation) return null
  if (group.connections[0]?.outgoing) {
    const stem = withoutTypeWord(relation, group.type)
    return stem !== null && BARE_WORDS.has(stem) ? null : capitalise(relation)
  }
  const stem = withoutTypeWord(relation, subjectType)
  return stem !== null
    ? capitalise(`${stem} this ${typeLabel(subjectType).toLowerCase()}`)
    : `Linked here as “${relation}”`
}

const sentence = (text: string) => (/[.!?]$/.test(text) ? text : `${text}.`)

export function entitySummary(
  subject: GraphSubject,
  groups: readonly KnowledgeConnectionGroup[],
  documentCount: number | null,
  moreDocuments = false,
): string | null {
  const prose = subjectProse(subject)
  if (prose) return prose
  const sentences: string[] = []
  const { title, org } = summaryAttrs(subject)
  if (title) sentences.push(org ? `${title} at ${org}` : title)
  for (const group of groups.slice(0, SUMMARY_GROUPS)) sentences.push(groupClause(group))
  const rest = groups.slice(SUMMARY_GROUPS).reduce((sum, g) => sum + g.connections.length, 0)
  if (rest > 0) sentences.push(`Plus ${rest} more ${pluralWord(rest, 'connection')}`)
  if (documentCount !== null && documentCount > 0) {
    sentences.push(
      `Mentioned in ${moreDocuments ? 'at least ' : ''}${documentCount} ${documentCount === 1 && !moreDocuments ? 'source' : 'sources'} you can read`,
    )
  }
  return sentences.length > 0 ? sentences.map(sentence).join(' ') : null
}

export interface ClaimsByDocument {
  key: string
  name: string
  corpusId: string
  claims: GraphClaim[]
}

export function claimsByDocument(claims: readonly GraphClaim[]): ClaimsByDocument[] {
  const groups = new Map<string, ClaimsByDocument>()
  for (const claim of claims) {
    const key = `${claim.corpus_id}:${claim.corpus_file_id}`
    const group = groups.get(key)
    if (group) {
      if (!group.claims.some((c) => c.quote === claim.quote)) group.claims.push(claim)
      continue
    }
    groups.set(key, {
      key,
      name: claim.document?.name || claim.document?.path || 'Document',
      corpusId: claim.corpus_id,
      claims: [claim],
    })
  }
  return [...groups.values()]
}

const MATCHES_SHOWN = 8
const ALIAS_SLOTS = 3

export function mergeMatches(
  wanted: string,
  local: readonly KnowledgeMapNode[],
  found: readonly GraphSubject[],
): KnowledgeMapNode[] {
  const byId = new Map(local.map((n) => [n.id, n]))
  const remote = found.map(
    (s) =>
      byId.get(s.id) ?? {
        id: s.id,
        label: subjectName(s),
        group: s.type,
        weight: s.claim_count ?? 0,
      },
  )
  const pool = [...local, ...remote.filter((n) => !byId.has(n.id))]
  const ranked = rankKnowledgeMatches(wanted, pool, Number.POSITIVE_INFINITY)
  const named = new Set(ranked.map((n) => n.id))
  const aliased = remote.filter((n) => !named.has(n.id))
  const kept = aliased.slice(0, Math.min(ALIAS_SLOTS, aliased.length))
  return [
    ...ranked.slice(0, MATCHES_SHOWN - kept.length),
    ...kept,
    ...ranked.slice(MATCHES_SHOWN - kept.length),
  ].slice(0, MATCHES_SHOWN)
}
