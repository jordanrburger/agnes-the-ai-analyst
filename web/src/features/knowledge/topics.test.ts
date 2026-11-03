import { describe, expect, it } from 'vitest'
import type { KnowledgeDecisionRow } from './decisionGroups'
import type { DefinitionRow } from './definitions'
import type { KnowledgeMemoryRow } from './memoryGroups'
import { areaFor, buildTopics, slugOf } from './topics'

const def = (over: Partial<DefinitionRow>): DefinitionRow =>
  ({
    key: `metric:${over.id ?? over.name}`,
    kind: 'metric',
    id: over.name,
    name: 'Metric',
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
    manageHref: '/x',
    model: null,
    ...over,
  }) as DefinitionRow

const decision = (
  id: string,
  title: string,
  over: Record<string, unknown> = {},
): KnowledgeDecisionRow =>
  ({
    key: `decision:${id}`,
    kind: 'decision',
    title,
    summary: `${title}.`,
    area: null,
    needsAction: false,
    decision: { id, title, statement: `${title}.`, binding: true, settles: [], ...over },
  }) as unknown as KnowledgeDecisionRow

const memory = (
  id: string,
  title: string,
  over: Record<string, unknown> = {},
): KnowledgeMemoryRow =>
  ({
    key: id,
    title,
    statement: `${title}.`,
    area: null,
    needsAction: false,
    item: {
      id,
      title,
      state: 'active',
      dismissed: false,
      disputed: false,
      conflicts_with: [],
      settled_by: null,
      can_retire: false,
      ...over,
    },
  }) as unknown as KnowledgeMemoryRow

describe('topics', () => {
  it('gathers a definition with the decision and memory that name it', () => {
    const topics = buildTopics({
      definitions: [
        def({
          name: 'Annual Recurring Revenue',
          synonyms: ['annual_revenue'],
          aliases: ['ARR'],
          review: 'agreed',
        }),
      ],
      decisions: [decision('d1', 'ARR excludes one-off services')],
      memory: [
        memory('m1', 'ARR is reported at plan FX rates'),
        memory('m2', 'Arrival dates are UTC'),
      ],
    })
    const arr = topics.find((t) => t.name === 'Annual Recurring Revenue')!
    expect(arr.decisions.map((d) => d.title)).toEqual(['ARR excludes one-off services'])
    expect(arr.memory.map((m) => m.title)).toEqual(['ARR is reported at plan FX rates'])
    expect(arr.agentsUse).toMatchObject({
      kind: 'decision',
      text: 'ARR excludes one-off services.',
    })
    expect(arr.state).toBe('agreed')
  })

  it('matches an acronym only in capitals', () => {
    const topics = buildTopics({
      definitions: [def({ name: 'Annual Recurring Revenue', aliases: ['ARR'] })],
      decisions: [],
      memory: [memory('m1', 'Our arr rate is fine')],
    })
    expect(topics[0]!.memory).toEqual([])
  })

  it('prefers the longer name when one topic name contains another', () => {
    const topics = buildTopics({
      definitions: [def({ name: 'ARR' }), def({ name: 'Expansion ARR' })],
      decisions: [],
      memory: [memory('m1', 'Expansion ARR counts add-ons')],
    })
    expect(topics.find((t) => t.name === 'Expansion ARR')!.memory).toHaveLength(1)
    expect(topics.find((t) => t.name === 'ARR')!.memory).toHaveLength(0)
  })

  it('shows a decision and the memory it settles as a disagreement, decision first', () => {
    const topics = buildTopics({
      definitions: [],
      decisions: [
        decision('d1', 'Fiscal year starts 1 February', { settles: [{ id: 'm1', title: 'x' }] }),
      ],
      memory: [
        memory('m1', 'Fiscal year follows the calendar year', {
          settled_by: {
            decision_id: 'd1',
            title: 'Fiscal year starts 1 February',
            status: 'pending',
          },
        }),
        memory('m2', 'Fiscal year starts in February'),
      ],
    })
    const fy = topics.find((t) => t.id === 'fiscal-year')!
    expect(fy.name).toBe('Fiscal year')
    expect(fy.state).toBe('agreed')
    expect(fy.disagreements).toHaveLength(1)
    expect(fy.disagreements[0]).toMatchObject({
      why: 'settled',
      a: { kind: 'decision' },
      b: { id: 'm1' },
    })
    expect(fy.agentsUse?.kind).toBe('decision')
  })

  it('pairs two conflicting memory items once and joins a definition that starts with their name', () => {
    const topics = buildTopics({
      definitions: [def({ name: 'Daily Active Users' })],
      decisions: [],
      memory: [
        memory('a', 'Daily active means a rolling 24 hours', {
          disputed: true,
          conflicts_with: [{ kind: 'item', id: 'b' }],
        }),
        memory('b', 'Daily active means a calendar day', {
          disputed: true,
          conflicts_with: [{ kind: 'item', id: 'a' }],
        }),
      ],
    })
    expect(topics).toHaveLength(1)
    expect(topics[0]!.name).toBe('Daily Active Users')
    expect(topics[0]!.disagreements).toHaveLength(1)
    expect(topics[0]!.agentsUse).toBeNull()
  })

  it('turns a lone decision into a topic but not a lone memory item', () => {
    const topics = buildTopics({
      definitions: [],
      decisions: [decision('d1', 'Enterprise means 1,000+ employees')],
      memory: [memory('m1', 'Deploy freeze during close')],
    })
    expect(topics.map((t) => t.name)).toEqual(['Enterprise'])
  })

  it('merges a term and a metric with the same name', () => {
    const topics = buildTopics({
      definitions: [
        def({ name: 'Active Accounts' }),
        def({ kind: 'term', key: 'term:a', name: 'Active Account' }),
      ],
      decisions: [],
      memory: [],
    })
    expect(topics).toHaveLength(1)
    expect(topics[0]!.definitions).toHaveLength(2)
  })

  it('makes readable addresses', () => {
    expect(slugOf('Upsell & Expansion Revenue')).toBe('upsell-and-expansion-revenue')
    expect(slugOf('Discounts above 20%')).toBe('discounts-above-20-percent')
  })

  it('puts a measure of a concept under the concept', () => {
    const topics = buildTopics({
      definitions: [
        def({ kind: 'term', key: 'term:churn', id: 'churn', name: 'Churn' }),
        def({ name: 'Monthly Churn Rate' }),
        def({ kind: 'term', key: 'term:exp', id: 'expansion-arr', name: 'Expansion ARR' }),
        def({ kind: 'term', key: 'term:arr', id: 'arr', name: 'ARR' }),
      ],
      decisions: [],
      memory: [],
    })
    expect(topics.find((t) => t.name === 'Churn')!.definitions.map((d) => d.name)).toEqual([
      'Churn',
      'Monthly Churn Rate',
    ])
    expect(topics.map((t) => t.name).sort()).toEqual(['ARR', 'Churn', 'Expansion ARR'])
  })

  it('links related topics by see-also and shared names, not by aliases', () => {
    const topics = buildTopics({
      definitions: [
        def({ kind: 'term', key: 'term:a', id: 'open-pipeline', name: 'Open Pipeline' }),
        def({ name: 'Pipeline Value' }),
        def({ name: 'New Customers', synonyms: ['first_time_buyers'] }),
        def({ name: 'Support Resolution Time', synonyms: ['time_to_resolve'] }),
        def({ kind: 'term', key: 'term:m', id: 'mrr', name: 'MRR', seeAlso: ['open-pipeline'] }),
      ],
      decisions: [],
      memory: [],
    })
    const by = (name: string) => topics.find((t) => t.name === name)!
    expect(by('Pipeline Value').related).toContain(by('Open Pipeline').id)
    expect(by('MRR').related).toEqual([by('Open Pipeline').id])
    expect(by('New Customers').related).toEqual([])
  })

  it('takes the area from the team area list', () => {
    const areas = [
      { name: 'Finance', slug: 'finance', description: 'Revenue, ARR and FX conventions.' },
      { name: 'Sales', slug: 'sales', description: '' },
      { name: 'Product', slug: 'product', description: '' },
    ]
    expect(areaFor('revenue', areas)).toBe('Finance')
    expect(areaFor('sales_reporting', areas)).toBe('Sales')
    expect(areaFor('product_usage', areas)).toBe('Product')
    expect(areaFor('logistics', areas)).toBeNull()
    const topics = buildTopics({
      definitions: [def({ name: 'Total Revenue', category: 'revenue' })],
      decisions: [decision('d1', 'Enterprise means 1,000+ employees')],
      memory: [],
      areas,
    })
    expect(topics.find((t) => t.name === 'Total Revenue')!.area).toBe('Finance')
    expect(topics.find((t) => t.name === 'Enterprise')!.area).toBe('Organization-wide')
  })

  it('gathers a family of three or more definitions that share a word into one topic', () => {
    const topics = buildTopics({
      definitions: [
        def({ kind: 'term', key: 'term:op', id: 'open-pipeline', name: 'Open Pipeline' }),
        def({ name: 'Pipeline Value' }),
        def({ name: 'Pipeline Coverage' }),
        def({ name: 'Daily Active Users' }),
        def({ kind: 'term', key: 'term:aa', id: 'active-account', name: 'Active Account' }),
      ],
      decisions: [],
      memory: [memory('m1', 'Pipeline review is the first Monday')],
    })
    const pipeline = topics.find((t) => t.name === 'Pipeline')!
    expect(pipeline.definitions.map((d) => d.name).sort()).toEqual([
      'Open Pipeline',
      'Pipeline Coverage',
      'Pipeline Value',
    ])
    expect(pipeline.memory.map((m) => m.title)).toEqual(['Pipeline review is the first Monday'])
    expect(topics.map((t) => t.name).sort()).toEqual([
      'Active Account',
      'Daily Active Users',
      'Pipeline',
    ])
  })
})
