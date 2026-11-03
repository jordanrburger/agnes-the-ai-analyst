import { describe, expect, it } from 'vitest'
import type { KnowledgeDecisionRow } from './decisionGroups'
import type { DefinitionRow } from './definitions'
import type { KnowledgeMemoryRow } from './memoryGroups'
import { assembleTopics, familyLine, type TopicShape } from './topics'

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

const shape = (over: Partial<TopicShape>): TopicShape => ({
  id: 'topic',
  name: 'Topic',
  area: null,
  family: false,
  related: [],
  definitions: [],
  answers: [],
  decisions: [],
  memory: [],
  ...over,
})

describe('assembleTopics', () => {
  it('fills a topic with the rows the viewer can see and says what agents use', () => {
    const arr = def({ key: 'def:metric:arr', name: 'Annual Recurring Revenue', review: 'agreed' })
    const [topic] = assembleTopics(
      [
        shape({
          id: 'arr',
          name: 'ARR',
          area: 'Finance',
          definitions: ['def:metric:arr', 'def:metric:hidden'],
          decisions: ['d1'],
          memory: ['m1', 'm-hidden'],
        }),
      ],
      {
        definitions: [arr],
        decisions: [decision('d1', 'ARR excludes one-off services')],
        memory: [memory('m1', 'ARR is reported at plan FX rates')],
      },
    )
    expect(topic!.definitions).toEqual([arr])
    expect(topic!.memory.map((m) => m.item.id)).toEqual(['m1'])
    expect(topic!.agentsUse).toMatchObject({
      kind: 'definition',
      rules: [{ text: 'ARR excludes one-off services.' }],
    })
    expect(topic!.state).toBe('agreed')
    expect(topic!.area).toBe('Finance')
  })

  it('leaves out topics with nothing the viewer can see and drops related links to them', () => {
    const topics = assembleTopics(
      [
        shape({ id: 'a', name: 'A', definitions: ['def:term:a'], related: ['b'] }),
        shape({ id: 'b', name: 'B', definitions: ['def:term:hidden'] }),
      ],
      {
        definitions: [def({ key: 'def:term:a', kind: 'term', name: 'A' })],
        decisions: [],
        memory: [],
      },
    )
    expect(topics.map((t) => t.id)).toEqual(['a'])
    expect(topics[0]!.related).toEqual([])
  })

  it('finds a folded glossary term through its metric', () => {
    const metric = def({
      key: 'def:metric:arr',
      name: 'Annual Recurring Revenue',
      glossary: { id: 'arr', name: 'ARR', text: 'x' },
    })
    const [topic] = assembleTopics([shape({ id: 'arr', definitions: ['def:term:arr'] })], {
      definitions: [metric],
      decisions: [],
      memory: [],
    })
    expect(topic!.definitions).toEqual([metric])
  })

  it('shows a decision that replaced a learned item as out of date, not a conflict', () => {
    const [topic] = assembleTopics(
      [shape({ id: 'fiscal-year', decisions: ['d1'], memory: ['m1'] })],
      {
        definitions: [],
        decisions: [decision('d1', 'Fiscal year starts 1 February')],
        memory: [
          memory('m1', 'Fiscal year follows the calendar year', {
            settled_by: {
              decision_id: 'd1',
              title: 'Fiscal year starts 1 February',
              status: 'pending',
            },
          }),
        ],
      },
    )
    expect(topic!.disagreements).toHaveLength(1)
    expect(topic!.disagreements[0]).toMatchObject({ why: 'settled', a: { kind: 'decision' } })
    expect(topic!.state).toBe('agreed')
  })

  it('pairs two conflicting memory items once', () => {
    const [topic] = assembleTopics([shape({ memory: ['a', 'b'] })], {
      definitions: [],
      decisions: [],
      memory: [
        memory('a', 'Rolling 24 hours', {
          disputed: true,
          conflicts_with: [{ kind: 'item', id: 'b' }],
        }),
        memory('b', 'Calendar day', {
          disputed: true,
          conflicts_with: [{ kind: 'item', id: 'a' }],
        }),
      ],
    })
    expect(topic!.disagreements).toHaveLength(1)
    expect(topic!.state).toBe('conflict')
  })

  it('reads a family as several measures with no single meaning', () => {
    const rows = ['Open Pipeline', 'Pipeline Value', 'Pipeline Coverage'].map((name) =>
      def({ key: `def:metric:${name}`, name, review: 'agreed' }),
    )
    const [topic] = assembleTopics(
      [
        shape({
          id: 'pipeline',
          name: 'Pipeline',
          family: true,
          definitions: rows.map((r) => r.key),
        }),
      ],
      { definitions: rows, decisions: [], memory: [] },
    )
    expect(topic!.agentsUse).toBeNull()
    expect(topic!.aliases).toEqual([])
    expect(familyLine(topic!)).toBe(
      '3 related measures: Open Pipeline, Pipeline Value and Pipeline Coverage.',
    )
  })
})
