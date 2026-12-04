import type {
  Facet,
  FacetSelection,
  IndexGrouping,
  IndexOrdering,
  StatusTone,
} from '../../patterns'
import { ORDER_LABELS } from '../../patterns/indexDisplay'
import type { AskIntent, AskVocabulary } from '../../patterns/askQuery'
import type { KindGlyphName } from '../../patterns/KindGlyph'
import type { LayerModel } from '../semantic-layer/types'
import {
  REVIEW_WORDS,
  categoryLabel,
  definitionSearchText,
  kindInfo,
  modelLabel,
  type DefinitionRow,
} from './definitions'

export type DefinitionGroupKey = 'metric' | 'term' | 'query' | 'model'

const KIND_LABELS: Record<DefinitionGroupKey, string> = {
  metric: 'Metrics',
  term: 'Terms',
  query: 'Certified queries',
  model: 'Semantic models',
}

const KIND_HINTS: Record<string, string> = {
  Metrics: 'Numbers and how they are calculated.',
  Terms: 'What words mean at your company.',
  'Certified queries': 'Common questions with a checked answer agents reuse as is.',
  'Semantic models': 'Where definitions come from: tables, joins and rules.',
}

export const KIND_SINGULAR: Record<DefinitionGroupKey, string> = {
  metric: 'Metric',
  term: 'Term',
  query: 'Certified query',
  model: 'Model',
}

const KIND_GLYPHS: Record<DefinitionGroupKey, KindGlyphName> = {
  metric: kindInfo('metric').glyph,
  term: kindInfo('term').glyph,
  query: kindInfo('query').glyph,
  model: 'definitions',
}

const KIND_TONES: Record<DefinitionGroupKey, string> = {
  metric: kindInfo('metric').tone,
  term: kindInfo('term').tone,
  query: kindInfo('query').tone,
  model: 'data',
}

const NOT_REVIEWED = REVIEW_WORDS.not_reviewed
export const definitionKind = (kind: string) => (kind === 'Ready answer' ? 'Certified query' : kind)

export const NEEDS_MY_ACTION = 'Needs you'
const STATUS_HINTS: Record<string, string> = {
  [NEEDS_MY_ACTION]: 'Waiting on you.',
  Agreed: 'Approved or certified, and in use.',
  'Not reviewed': 'Nobody has reviewed these yet.',
  'Out of date': 'Changed since they were approved.',
}
const WAITING_ON_YOU = 'Waiting on you'
const STATUS_ORDER = [REVIEW_WORDS.agreed, REVIEW_WORDS.not_reviewed, REVIEW_WORDS.out_of_date]
const GROUP_ORDER = [NEEDS_MY_ACTION, ...STATUS_ORDER]

export interface KnowledgeDefinitionRow {
  key: string
  kindLabel: string
  group: DefinitionGroupKey
  glyph: KindGlyphName
  tone: string
  name: string
  summary: string
  href: string
  definition: DefinitionRow | null
  status: DefinitionRow['status']
  mark: { tone: StatusTone; label: string } | null
  needsYou: boolean
  review: DefinitionRow['review']
  owner: string | null
  ownerId: string | null
  modelName: string | null
  area: string | null
  updated: string | null
  searchText: string[]
}

export const fromDefinition = (
  row: DefinitionRow,
  viewerId: string | null = null,
): KnowledgeDefinitionRow => {
  const needsYou =
    viewerId !== null &&
    row.ownerId === viewerId &&
    (row.review === 'not_reviewed' || row.review === 'out_of_date')
  const mark = needsYou
    ? { tone: 'needs-you' as const, label: WAITING_ON_YOU }
    : (row.status ??
      (row.kind === 'term' ? { tone: 'draft' as const, label: REVIEW_WORDS.not_reviewed } : null))
  return {
    key: row.key,
    kindLabel: KIND_SINGULAR[row.kind],
    group: row.kind,
    glyph: KIND_GLYPHS[row.kind],
    tone: KIND_TONES[row.kind],
    name: row.name,
    summary: row.summary,
    href: row.href,
    definition: row,
    status: row.status,
    mark,
    needsYou,
    review: row.review,
    owner: row.owner,
    ownerId: row.ownerId,
    modelName: row.model?.name ?? null,
    area: row.category ? categoryLabel(row.category) : null,
    updated: row.updated,
    searchText: definitionSearchText(row),
  }
}

export const fromModel = (model: LayerModel): KnowledgeDefinitionRow => ({
  key: `model:${model.slug}`,
  kindLabel: KIND_SINGULAR.model,
  group: 'model',
  glyph: KIND_GLYPHS.model,
  tone: KIND_TONES.model,
  name: modelLabel(model.name),
  summary: (model.description ?? '').trim(),
  href: `/semantic-layer/${encodeURIComponent(model.slug)}`,
  definition: null,
  status: null,
  mark: null,
  needsYou: false,
  review: null,
  owner: null,
  ownerId: null,
  modelName: modelLabel(model.name),
  area: null,
  updated: null,
  searchText: [model.name, model.name.replace(/_/g, ' '), model.slug, model.description ?? ''],
})

const statusLabel = (row: KnowledgeDefinitionRow) => row.status?.label ?? NOT_REVIEWED

export const DEFINITION_GROUPINGS: readonly IndexGrouping<KnowledgeDefinitionRow>[] = [
  {
    id: 'status',
    label: 'Status',
    groupOf: (row) => (row.needsYou ? NEEDS_MY_ACTION : statusLabel(row)),
    order: GROUP_ORDER,
    head: (label) => ({ hint: STATUS_HINTS[label] }),
  },
  {
    id: 'kind',
    label: 'Kind',
    groupOf: (row) => KIND_LABELS[row.group],
    order: Object.values(KIND_LABELS),
    head: (label) => ({ hint: KIND_HINTS[label] }),
  },
  { id: 'area', label: 'Category', groupOf: (row) => row.area ?? 'No category' },
  { id: 'model', label: 'Model', groupOf: (row) => row.modelName ?? 'No model' },
  { id: 'owner', label: 'Owner', groupOf: (row) => row.owner ?? 'No owner' },
  { id: 'none', label: 'No grouping' },
]

const byName = (a: KnowledgeDefinitionRow, b: KnowledgeDefinitionRow) =>
  a.name.localeCompare(b.name, undefined, { sensitivity: 'base' })

export const DEFINITION_ORDERINGS: readonly IndexOrdering<KnowledgeDefinitionRow>[] = [
  { id: 'name', label: ORDER_LABELS.name, compare: byName },
  {
    id: 'updated',
    label: ORDER_LABELS.edited,
    compare: (a, b) => (b.updated ?? '').localeCompare(a.updated ?? '') || byName(a, b),
  },
]

export const DEFINITION_FACETS: readonly Facet<KnowledgeDefinitionRow>[] = [
  {
    key: 'kind',
    label: 'Kind',
    values: (row) => [KIND_SINGULAR[row.group]],
    order: Object.values(KIND_SINGULAR),
  },
  { key: 'status', label: 'Status', values: (row) => [statusLabel(row)], order: STATUS_ORDER },
  { key: 'area', label: 'Category', values: (row) => (row.area ? [row.area] : []) },
  { key: 'owner', label: 'Owner', values: (row) => (row.owner ? [row.owner] : []) },
]

export const needsMyAction = (row: KnowledgeDefinitionRow, userId: string | null) =>
  userId !== null &&
  row.ownerId === userId &&
  (row.review === 'not_reviewed' || row.review === 'out_of_date')

export const NEEDS_YOU_FACET_KEY = 'action'

export function definitionFacets(
  rows: readonly KnowledgeDefinitionRow[],
): Facet<KnowledgeDefinitionRow>[] {
  if (!rows.some((row) => row.needsYou)) return [...DEFINITION_FACETS]
  return [
    {
      key: 'action',
      label: NEEDS_MY_ACTION,
      values: (row) => (row.needsYou ? [NEEDS_MY_ACTION] : []),
      options: [NEEDS_MY_ACTION],
      toggle: true,
    },
    ...DEFINITION_FACETS,
  ]
}

export const DEFINITION_ASK_PLACEHOLDER = 'Search or ask'

const DEFINITION_KIND_WORDS: Record<string, string> = {
  metric: KIND_SINGULAR.metric,
  measure: KIND_SINGULAR.metric,
  kpi: KIND_SINGULAR.metric,
  term: KIND_SINGULAR.term,
  'glossary term': KIND_SINGULAR.term,
  glossary: KIND_SINGULAR.term,
  word: KIND_SINGULAR.term,
  'ready answer': KIND_SINGULAR.query,
  answer: KIND_SINGULAR.query,
  query: KIND_SINGULAR.query,
  'certified query': KIND_SINGULAR.query,
  model: KIND_SINGULAR.model,
  'semantic model': KIND_SINGULAR.model,
}

export function definitionAskVocabulary(rows: readonly KnowledgeDefinitionRow[]): AskVocabulary {
  const owners = [...new Set(rows.flatMap((row) => (row.owner ? [row.owner] : [])))]
  return {
    kinds: DEFINITION_KIND_WORDS,
    people: owners.map((id) => ({ id, name: id })),
    labels: { kind: 'Kind', person: 'Owner', text: 'Search' },
  }
}

export function definitionAskSelection(intent: AskIntent): FacetSelection {
  const next: Record<string, readonly string[]> = {}
  if (intent.kinds.length > 0) next.kind = [...new Set(intent.kinds)]
  if (intent.people.length > 0) next.owner = intent.people
  return next
}
