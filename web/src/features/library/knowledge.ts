import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { KnowledgeMapGroup, KnowledgeMapLink, KnowledgeMapNode } from '../../patterns'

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
}

export interface GraphClaim {
  id: string
  corpus_id: string
  corpus_file_id: string
  document: { name?: string; path?: string; source_url?: string | null }
  quote: string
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
}

export const KNOWLEDGE_KEYS = {
  overview: ['library', 'knowledge', 'overview'] as const,
  entity: (id: string) => ['library', 'knowledge', 'entity', id] as const,
  claims: (id: string) => ['library', 'knowledge', 'claims', id] as const,
  preview: (corpusId: string, fileId: string) =>
    ['library', 'knowledge', 'preview', corpusId, fileId] as const,
}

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

export function subjectFacts(subject: GraphSubject): { label: string; value: string }[] {
  return Object.entries(subject.attrs ?? {})
    .filter(([key]) => key !== 'name')
    .map(([key, attr]) => ({ key, value: attrValue(attr) }))
    .filter(({ value }) => typeof value === 'string' || typeof value === 'number')
    .map(({ key, value }) => ({ label: typeLabel(key), value: String(value) }))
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
      const subjects = new Map<string, GraphSubject>()
      const linkKeys = new Set<string>()
      const links: KnowledgeMapLink[] = []
      const shown = [...map.edge_types].sort((a, b) => b.count - a.count).slice(0, EDGE_TYPES_SHOWN)
      const batches = await Promise.all(shown.map((t) => edges(t.type).catch(() => null)))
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
        const found = await Promise.all(types.map((t) => standalone(t.type).catch(() => [])))
        for (const subject of found.flat()) subjects.set(subject.id, subject)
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
      )) as { nodes?: GraphSubject[]; edges?: GraphEdge[] }
      return {
        subjects: new Map((body.nodes ?? []).map((n) => [n.id, n])),
        edges: body.edges ?? [],
      }
    },
    claims: async (id: string): Promise<GraphClaim[]> => {
      const body = (await unwrap(
        api.GET('/api/graph/{subject_id}/claims', {
          params: { path: { subject_id: id }, query: { limit: 30 } },
        }),
      )) as { claims?: GraphClaim[] }
      return body.claims ?? []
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
