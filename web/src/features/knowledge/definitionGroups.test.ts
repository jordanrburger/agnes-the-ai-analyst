import { describe, expect, it } from 'vitest'
import { foldGlossary, type DefinitionRow } from './definitions'
import {
  NEEDS_MY_ACTION,
  DEFINITION_GROUPINGS,
  definitionFacets,
  fromDefinition,
  fromModel,
  needsMyAction,
  type KnowledgeDefinitionRow,
} from './definitionGroups'

function row(over: Partial<DefinitionRow>): DefinitionRow {
  return {
    key: 'def:metric:m',
    kind: 'metric',
    id: 'm',
    name: 'M',
    summary: '',
    status: null,
    review: null,
    owner: null,
    ownerId: null,
    approver: null,
    lapse: null,
    updated: null,
    synonyms: [],
    aliases: [],
    category: null,
    approvedAt: null,
    metricId: null,
    seeAlso: [],
    formula: null,
    rules: [],
    sql: null,
    facts: [],
    href: '/x',
    manageHref: '/y',
    model: null,
    ...over,
  }
}

const list = (rows: DefinitionRow[]): KnowledgeDefinitionRow[] => rows.map((r) => fromDefinition(r))

describe('Needs my action', () => {
  const mine = row({ key: 'a', ownerId: 'me', owner: 'Me', review: 'not_reviewed' })
  const lapsed = row({ key: 'b', ownerId: 'me', owner: 'Me', review: 'out_of_date' })
  const agreed = row({ key: 'c', ownerId: 'me', owner: 'Me', review: 'agreed' })
  const theirs = row({ key: 'd', ownerId: 'other', owner: 'Other', review: 'not_reviewed' })

  it('narrows to what the viewer owns and has not settled', () => {
    const rows = list([mine, lapsed, agreed, theirs])
    expect(rows.filter((r) => needsMyAction(r, 'me')).map((r) => r.key)).toEqual(['a', 'b'])
  })

  it('is offered to someone who owns a definition, never to anyone else', () => {
    const keys = (id: string) =>
      definitionFacets([mine, theirs].map((r) => fromDefinition(r, id))).map((f) => f.label)
    expect(keys('me')).toContain(NEEDS_MY_ACTION)
    expect(keys('nobody')).not.toContain(NEEDS_MY_ACTION)
  })
})

describe('foldGlossary', () => {
  const metric = row({
    key: 'def:metric:rev/arr',
    id: 'rev/arr',
    name: 'Annual Recurring Revenue',
    category: 'rev',
  })
  const term = row({
    key: 'def:term:arr',
    kind: 'term',
    id: 'arr',
    name: 'ARR',
    summary: 'Finance meaning.',
  })
  const other = row({ key: 'def:term:churn', kind: 'term', id: 'churn', name: 'Churn' })

  it('moves a matching term into its metric and keeps the rest', () => {
    const out = foldGlossary([metric, term, other])
    expect(out.map((r) => r.key)).toEqual(['def:metric:rev/arr', 'def:term:churn'])
    expect(out[0]!.glossary).toEqual({ id: 'arr', name: 'ARR', text: 'Finance meaning.' })
    expect(out[0]!.synonyms).toContain('ARR')
  })

  it('does not let a short acronym swallow a term with that alias', () => {
    const gross = row({ key: 'def:metric:gm', id: 'gm', name: 'Gross Margin' })
    const manager = row({
      key: 'def:term:gm',
      kind: 'term',
      id: 'gm',
      name: 'GM (General Manager)',
    })
    expect(foldGlossary([gross, manager]).map((r) => r.key)).toEqual([
      'def:metric:gm',
      'def:term:gm',
    ])
  })

  it('does not fold on an id tail alone', () => {
    const total = row({ key: 'def:metric:rev/total', id: 'rev/total', name: 'Total Revenue' })
    const word = row({ key: 'def:term:total', kind: 'term', id: 'total', name: 'Total' })
    expect(foldGlossary([total, word])).toHaveLength(2)
  })

  it('gives an unmatched term the area of a metric it points to', () => {
    const pointing = row({ key: 'def:term:x', kind: 'term', id: 'x', name: 'X', seeAlso: ['arr'] })
    const out = foldGlossary([metric, term, pointing])
    expect(out.find((r) => r.id === 'x')!.category).toBe('rev')
  })
})

describe('status grouping', () => {
  const owned = (review: DefinitionRow['review']) =>
    fromDefinition(row({ ownerId: 'me', owner: 'Me', review, status: null }), 'me')

  it('opens with Needs you, then Agreed, Not reviewed and Out of date', () => {
    expect(DEFINITION_GROUPINGS[0]!.id).toBe('status')
    expect(DEFINITION_GROUPINGS[0]!.order).toEqual([
      'Needs you',
      'Agreed',
      'Not reviewed',
      'Out of date',
    ])
  })

  it('puts a definition the viewer must review in Needs you and says so in its status', () => {
    const waiting = owned('not_reviewed')
    expect(DEFINITION_GROUPINGS[0]!.groupOf!(waiting)).toBe('Needs you')
    expect(waiting.mark).toEqual({ tone: 'needs-you', label: 'Waiting on you' })
    expect(DEFINITION_GROUPINGS[0]!.groupOf!(owned('agreed'))).not.toBe('Needs you')
  })

  it('always gives terms a status', () => {
    expect(fromDefinition(row({ kind: 'term' })).mark?.label).toBe('Not reviewed')
  })
})

describe('kinds in the list', () => {
  const kinds = (['metric', 'term', 'query'] as const).map((kind) =>
    fromDefinition(row({ kind, key: `def:${kind}:x` })),
  )

  it('labels each kind plainly', () => {
    expect(kinds.map((r) => r.kindLabel)).toEqual(['Metric', 'Term', 'Certified query'])
  })

  it('gives every kind its own tone and glyph', () => {
    const model = fromModel({ id: 'm', slug: 'sales_reporting', name: 'sales_reporting' } as never)
    const all = [...kinds, model]
    expect(new Set(all.map((r) => r.tone)).size).toBe(4)
    expect(new Set(all.map((r) => r.glyph)).size).toBe(4)
    expect(all.map((r) => r.tone)).not.toContain('metric')
  })

  it('turns a slug into a readable model name', () => {
    expect(
      fromModel({ id: 'm', slug: 'sales_reporting', name: 'sales_reporting' } as never).name,
    ).toBe('Sales reporting')
    expect(fromModel({ id: 'm', slug: 'x', name: 'Finance model' } as never).name).toBe(
      'Finance model',
    )
  })
})
