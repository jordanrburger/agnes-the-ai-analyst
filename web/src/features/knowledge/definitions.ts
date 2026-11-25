import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { KindGlyphName } from '../../patterns/KindGlyph'
import type { StatusTone } from '../../patterns/statusWords'
import type { SemanticLayerList } from '../semantic-layer/types'

export type DefinitionKind = 'metric' | 'term' | 'query'

export const DEFINITION_KINDS: readonly {
  kind: DefinitionKind
  label: string
  plural: string
  glyph: KindGlyphName
  tone: string
  hint: string
}[] = [
  {
    kind: 'metric',
    label: 'Metric',
    plural: 'Metrics',
    glyph: 'metrics',
    tone: 'library',
    hint: 'Numbers and how they’re calculated',
  },
  {
    kind: 'term',
    label: 'Term',
    plural: 'Terms',
    glyph: 'bulb',
    tone: 'plugin',
    hint: 'What words mean here',
  },
  {
    kind: 'query',
    label: 'Certified query',
    plural: 'Certified queries',
    glyph: 'certified',
    tone: 'recipe',
    hint: 'Ready-made queries for common questions',
  },
]

export const kindInfo = (kind: DefinitionKind) => DEFINITION_KINDS.find((k) => k.kind === kind)!

export type ReviewState = 'agreed' | 'not_reviewed' | 'out_of_date'

export const REVIEW_WORDS: Record<ReviewState, string> = {
  agreed: 'Agreed',
  not_reviewed: 'Not reviewed',
  out_of_date: 'Out of date',
}

const REVIEW_TONES: Record<ReviewState, StatusTone> = {
  agreed: 'ready',
  not_reviewed: 'draft',
  out_of_date: 'needs-you',
}

const reviewStatus = (review: ReviewState | null) =>
  review ? { tone: REVIEW_TONES[review], label: REVIEW_WORDS[review] } : null

export interface PackageRef {
  slug: string
  name: string
  href: string
}

export interface ModelRef {
  slug: string
  name: string
  href: string
}

export const modelHref = (slug: string) => `/semantic-layer/${encodeURIComponent(slug)}`

export interface DefinitionRow {
  key: string
  kind: DefinitionKind
  id: string
  name: string
  summary: string
  status: { tone: StatusTone; label: string } | null
  review: ReviewState | null
  owner: string | null
  ownerId: string | null
  approver: string | null
  lapse: string | null
  updated: string | null
  synonyms: string[]
  aliases: string[]
  category: string | null
  approvedAt: string | null
  metricId: string | null
  seeAlso: string[]
  glossary?: { id: string; name: string; text: string }
  formula: string | null
  rules: string[]
  sql: string | null
  facts: { label: string; value: string }[]
  href: string
  manageHref: string
  model: ModelRef | null
}

export interface DefinitionsAvailability {
  certified_queries: boolean
}

interface MetricRow {
  id: string
  name: string
  display_name?: string | null
  description?: string | null
  description_text?: string | null
  unit?: string | null
  grain?: string | null
  table_name?: string | null
  synonyms?: string[] | null
  expression?: string | null
  sql?: string | null
  notes?: string[] | null
  category?: string | null
  updated_at?: string | null
  approval?: {
    state?: string
    approved_at?: string | null
    owner?: { user_id?: string | null; email?: string | null; name?: string | null } | null
    approved_by?: string | null
    approved_by_email?: string | null
  } | null
}

interface TermRow {
  id: string
  term: string
  definition?: string | null
  see_also?: string[] | null
  updated_at?: string | null
}

interface QueryRow {
  id: string
  slug: string
  title: string
  question: string
  metric_id?: string | null
  owner?: { user_id?: string | null; email?: string | null; name?: string | null } | null
  updated_at?: string | null
  certification?: {
    state?: string
    reason?: string | null
    certified_by?: string | null
    certified_by_email?: string | null
    certified_at?: string | null
  } | null
}

const personName = (person?: { name?: string | null; email?: string | null } | null) =>
  person?.name || person?.email || null

const METRIC_REVIEW: Record<string, ReviewState> = {
  approved: 'agreed',
  lapsed: 'out_of_date',
}

const QUERY_REVIEW: Record<string, ReviewState> = {
  certified: 'agreed',
  stale: 'out_of_date',
}

const QUERY_LAPSE: Record<string, string> = {
  definition_changed: 'The query changed after it was certified.',
  owner_changed: 'The owner changed after it was certified.',
}

export const DEFINITION_PAGE = '/knowledge/definitions'

export const definitionPageHref = (kind: DefinitionKind, id: string) =>
  `${DEFINITION_PAGE}/${kind}/${id.split('/').map(encodeURIComponent).join('/')}`

export function definitionKeyOfPath(splat: string): string | null {
  const [kind, ...rest] = splat.split('/')
  if (kind !== 'metric' && kind !== 'term' && kind !== 'query') return null
  if (rest.length === 0) return null
  return definitionKey(kind, rest.map(decodeURIComponent).join('/'))
}

export const definitionKey = (kind: DefinitionKind, id: string) => `def:${kind}:${id}`

const enc = encodeURIComponent

function acronym(name: string): string | null {
  const words = name
    .split('(')[0]!
    .split(/[^A-Za-z0-9]+/)
    .filter(Boolean)
  return words.length > 1 ? words.map((w) => w[0]).join('') : null
}

function aliasesOf(id: string, name: string): string[] {
  const tail = id.split('/').pop() ?? id
  return [id, tail, tail.replace(/_/g, ' '), acronym(name)].filter((a): a is string => !!a)
}

function approverOf(approval: MetricRow['approval']): string | null {
  if (!approval?.approved_by) return null
  const owner = approval.owner
  if (owner?.user_id === approval.approved_by && owner.name) return owner.name
  return approval.approved_by_email ?? owner?.email ?? null
}

function metricRow(m: MetricRow, governance: boolean): DefinitionRow {
  const name = m.display_name || m.name
  const state = m.approval?.state ?? ''
  const review: ReviewState | null =
    governance && state ? (METRIC_REVIEW[state] ?? 'not_reviewed') : null
  return {
    key: definitionKey('metric', m.id),
    kind: 'metric',
    id: m.id,
    name,
    summary: (m.description_text ?? m.description ?? '').trim(),
    status: reviewStatus(review),
    review,
    owner: personName(m.approval?.owner),
    ownerId: m.approval?.owner?.user_id ?? null,
    approver: approverOf(m.approval),
    lapse:
      review === 'out_of_date'
        ? 'Approval is out of date. The definition changed after it was approved.'
        : null,
    updated: m.updated_at ?? null,
    synonyms: (m.synonyms ?? []).map((s) => s.replace(/_/g, ' ')),
    aliases: aliasesOf(m.id, name),
    category: (m.category ?? '').trim() || null,
    approvedAt: m.approval?.state === 'approved' ? (m.approval.approved_at ?? null) : null,
    metricId: null,
    seeAlso: [],
    formula: (m.expression ?? '').trim() || null,
    rules: (m.notes ?? []).map((n) => n.trim()).filter(Boolean),
    sql: (m.sql ?? '').trim() || null,
    facts: [
      m.unit ? { label: 'Unit', value: m.unit } : null,
      m.grain ? { label: 'Grain', value: m.grain } : null,
      m.table_name ? { label: 'Source table', value: m.table_name } : null,
    ].filter((f): f is { label: string; value: string } => f !== null),
    href: definitionPageHref('metric', m.id),
    manageHref: governance
      ? `/metric-catalog/${m.id.split('/').map(enc).join('/')}`
      : `/semantic-layer?tab=all_metrics&q=${enc(name)}`,
    model: null,
  }
}

function termRow(t: TermRow): DefinitionRow {
  return {
    key: definitionKey('term', t.id),
    kind: 'term',
    id: t.id,
    name: t.term,
    summary: (t.definition ?? '').trim(),
    status: null,
    review: null,
    owner: null,
    ownerId: null,
    approver: null,
    lapse: null,
    updated: t.updated_at ?? null,
    synonyms: [],
    aliases: aliasesOf(t.id, t.term),
    category: null,
    approvedAt: null,
    metricId: null,
    seeAlso: t.see_also ?? [],
    formula: null,
    rules: [],
    sql: null,
    facts: [],
    href: definitionPageHref('term', t.id),
    manageHref: `/semantic-layer?tab=all_glossary&q=${enc(t.term)}`,
    model: null,
  }
}

function queryRow(q: QueryRow): DefinitionRow {
  const cert = q.certification
  const review = QUERY_REVIEW[cert?.state ?? ''] ?? 'not_reviewed'
  const certifier =
    cert?.certified_by && cert.certified_by === q.owner?.user_id
      ? personName(q.owner)
      : (cert?.certified_by_email ?? null)
  return {
    key: definitionKey('query', q.id),
    kind: 'query',
    id: q.id,
    name: q.title,
    summary: q.question,
    status: reviewStatus(review),
    review,
    owner: personName(q.owner),
    ownerId: q.owner?.user_id ?? null,
    approver: review === 'agreed' ? certifier : null,
    lapse:
      review === 'out_of_date'
        ? `Certification is out of date. ${QUERY_LAPSE[cert?.reason ?? ''] ?? ''}`.trim()
        : null,
    updated: q.updated_at ?? null,
    synonyms: [],
    aliases: [],
    category: null,
    approvedAt: review === 'agreed' ? (cert?.certified_at ?? null) : null,
    metricId: q.metric_id ?? null,
    seeAlso: [],
    formula: null,
    rules: [],
    sql: null,
    facts: [],
    href: definitionPageHref('query', q.id),
    manageHref: `/certified-queries/${enc(q.id)}`,
    model: null,
  }
}

export const DEFINITION_KEYS = {
  all: (on: DefinitionsAvailability) => ['knowledge', 'definitions', on.certified_queries] as const,
}

export interface DefinitionsLoad {
  rows: DefinitionRow[]
  failed: string[]
}

export async function loadDefinitions(
  api: ApiClient,
  on: DefinitionsAvailability,
): Promise<DefinitionsLoad> {
  const metrics = unwrap(
    api.GET('/api/metrics', {
      params: {
        query: { view: 'summary', ...(on.certified_queries ? { include: 'approval' } : {}) },
      },
    }),
  ).then((body) =>
    ((body as { metrics?: MetricRow[] }).metrics ?? []).map((m) =>
      metricRow(m, on.certified_queries),
    ),
  )
  const terms = unwrap(api.GET('/api/glossary')).then((body) =>
    ((body as { terms?: TermRow[] }).terms ?? []).map(termRow),
  )
  const queries = on.certified_queries
    ? unwrap(api.GET('/api/certified-queries')).then((body) =>
        ((body as { data?: QueryRow[] }).data ?? []).map(queryRow),
      )
    : Promise.resolve([])
  const settled = await Promise.allSettled([metrics, terms, queries])
  if (settled.every((s) => s.status === 'rejected')) throw new Error('definitions_unavailable')
  const plurals = DEFINITION_KINDS.map((k) => k.plural.toLowerCase())
  const categoryOf = new Map(
    (settled[0].status === 'fulfilled' ? settled[0].value : []).map((m) => [m.id, m.category]),
  )
  return {
    rows: settled
      .flatMap((s) => (s.status === 'fulfilled' ? s.value : []))
      .map((row) =>
        row.metricId ? { ...row, category: categoryOf.get(row.metricId) ?? null } : row,
      )
      .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' })),
    failed: settled.flatMap((s, i) => (s.status === 'rejected' ? [plurals[i]!] : [])),
  }
}

export function modelLabel(name: string): string {
  return /^[A-Za-z0-9]+(?:[_-][A-Za-z0-9]+)+$/.test(name) ? categoryLabel(name) : name
}

export function categoryLabel(category: string): string {
  const words = category.replace(/[_-]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export const definitionSearchText = (row: DefinitionRow): string[] => [
  row.name,
  row.summary,
  ...row.synonyms,
  ...row.aliases,
]

const fold = (text: string) =>
  text
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()

function exactly(row: DefinitionRow, term: string): boolean {
  const wanted = fold(term)
  if (!wanted) return false
  return [row.name, row.name.split('(')[0]!, ...row.synonyms, ...row.aliases].some(
    (n) => fold(n) === wanted,
  )
}

export function bestFirst(rows: readonly DefinitionRow[], term: string): DefinitionRow[] {
  if (!term.trim()) return [...rows]
  return [...rows.filter((r) => exactly(r, term)), ...rows.filter((r) => !exactly(r, term))]
}

export function findDefinition(
  rows: readonly DefinitionRow[],
  key: string | null | undefined,
): DefinitionRow | undefined {
  if (!key) return undefined
  const direct = rows.find((r) => r.key === key)
  if (direct || !key.startsWith('def:term:')) return direct
  const termId = key.slice('def:term:'.length)
  return rows.find((r) => r.glossary?.id === termId)
}

const foldKey = (text: string) => text.toLowerCase().replace(/[^a-z0-9]/g, '')

const MIN_ACRONYM = 3

function metricKeys(row: DefinitionRow): Set<string> {
  const short = acronym(row.name)
  const keys = [row.name, ...row.synonyms, short && short.length >= MIN_ACRONYM ? short : '']
  return new Set(keys.map(foldKey).filter(Boolean))
}

function termKeys(row: DefinitionRow): string[] {
  const aliases = [...row.name.matchAll(/\(([^)]*)\)/g)].map((m) => m[1]!)
  return [row.name, row.name.split('(')[0]!, ...aliases].map(foldKey).filter(Boolean)
}

export function foldGlossary(rows: readonly DefinitionRow[]): DefinitionRow[] {
  const metrics = rows
    .filter((r) => r.kind === 'metric')
    .map((r) => ({ row: r, keys: metricKeys(r) }))
  const foldedInto = new Map<string, DefinitionRow>()
  for (const term of rows.filter((r) => r.kind === 'term')) {
    const match = metrics.find((m) => termKeys(term).some((k) => m.keys.has(k)))
    if (match && ![...foldedInto.values()].includes(match.row)) foldedInto.set(term.id, match.row)
  }
  const glossaryOf = new Map(
    [...foldedInto.entries()].map(([termId, metric]) => {
      const term = rows.find((r) => r.kind === 'term' && r.id === termId)!
      return [metric.key, { id: term.id, name: term.name, text: term.summary }] as const
    }),
  )
  const area = new Map<string, string | null>()
  const terms = rows.filter((r) => r.kind === 'term' && !foldedInto.has(r.id))
  for (let pass = 0; pass < 2; pass++)
    for (const term of terms)
      if (!area.get(term.id))
        area.set(
          term.id,
          term.seeAlso
            .map((id) => foldedInto.get(id)?.category ?? area.get(id) ?? null)
            .find((c) => !!c) ?? null,
        )
  return rows
    .filter((r) => !(r.kind === 'term' && foldedInto.has(r.id)))
    .map((r) => {
      if (r.kind === 'term') return { ...r, category: area.get(r.id) ?? null }
      const glossary = glossaryOf.get(r.key)
      if (!glossary) return r
      const called = glossary.name.split('(')[0]!.trim()
      const known = new Set([r.name, ...r.synonyms].map(foldKey))
      return {
        ...r,
        glossary,
        synonyms: called && !known.has(foldKey(called)) ? [...r.synonyms, called] : r.synonyms,
        aliases: [...r.aliases, glossary.name, glossary.id],
      }
    })
}

export interface ModelIndex {
  models: ModelRef[]
  modelIds: Map<string, ModelRef>
  metrics: Map<string, ModelRef>
}

export function buildModelIndex(list: SemanticLayerList | undefined): ModelIndex {
  const bySlug = new Map(
    (list?.models ?? []).map((m) => [
      m.slug,
      {
        id: m.id,
        ref: { slug: m.slug, name: modelLabel(m.name || m.slug), href: modelHref(m.slug) },
      },
    ]),
  )
  const metrics = new Map<string, ModelRef>()
  for (const metric of list?.metrics ?? []) {
    const model = metric.facet_model ? bySlug.get(metric.facet_model) : undefined
    if (model) metrics.set(metric.id, model.ref)
  }
  return {
    models: [...bySlug.values()].map((m) => m.ref),
    modelIds: new Map([...bySlug.values()].flatMap((m) => (m.id ? [[m.id, m.ref] as const] : []))),
    metrics,
  }
}

function termModel(id: string, index: ModelIndex): ModelRef | null {
  let best: { length: number; ref: ModelRef } | null = null
  for (const [modelId, ref] of index.modelIds)
    if (id.startsWith(`${modelId}/`) && (!best || modelId.length > best.length))
      best = { length: modelId.length, ref }
  return best?.ref ?? null
}

export function withModels(rows: readonly DefinitionRow[], index: ModelIndex): DefinitionRow[] {
  if (index.models.length === 0) return [...rows]
  return rows.map((row) => {
    const model =
      row.kind === 'metric'
        ? (index.metrics.get(row.id) ?? null)
        : row.kind === 'term'
          ? termModel(row.id, index)
          : null
    return model ? { ...row, model } : row
  })
}
