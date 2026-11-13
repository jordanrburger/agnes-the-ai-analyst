import { describe, expect, it } from 'vitest'
import { mergeLines, type LinesNode } from './model'
import { chartCounts, chartNote, chartSub, toChartTree } from './orgChartNodes'

function line(id: string, parent: string | null, count: number, extra: Partial<LinesNode> = {}) {
  return {
    id,
    kind: id.startsWith('agent:') ? 'agent' : 'person',
    name: id.replace(/^(person|agent):/, ''),
    email: null,
    user_id: null,
    title: null,
    unit: null,
    unit_path: null,
    parent_id: parent,
    root_reason: parent ? null : 'no_manager',
    level: 0,
    children_count: count,
    descendants_count: count,
    children_included: true,
    agent: null,
    ...extra,
  } as LinesNode
}

const tree = mergeLines([
  {
    answer: {
      nodes: [
        line('person:ana', null, 5, { descendants_count: 26, title: 'Head', unit: 'Finance' }),
        line('agent:desk', 'person:ana', 2, {
          agent: {
            status: 'ready',
            accountable: { email: 'ana@x.test', name: 'Ana' },
            leads_unit: { id: 'u1', name: 'Release Desk', agent_count: 2, unit_path: [] },
          },
        } as Partial<LinesNode>),
      ],
      root_ids: [],
      roots_total: 1,
      focus_id: null,
      total: 2,
      outside_directory_count: 0,
      directory_empty: false,
      viewer_outside_directory: false,
    },
    at: 1,
  },
])

describe('chart node mapping', () => {
  it('words the counts so the in-all number is last and short', () => {
    expect(chartCounts(tree.nodes.get('person:ana') as LinesNode)).toBe('5 reports · 26 in all')
    expect(chartNote(tree.nodes.get('person:ana') as LinesNode, false)).toBe(
      '+ 5 reports · 26 in all',
    )
    expect(chartNote(tree.nodes.get('person:ana') as LinesNode, true)).toBe('5 reports · 26 in all')
  })

  it('maps a person to a card with a title line and the viewer marked', () => {
    const chart = toChartTree(tree, 'person:ana', () => true)
    const ana = chart.nodes.get('person:ana')
    expect(ana).toMatchObject({
      kind: 'card',
      title: 'ana (you)',
      subtitle: 'Head · Finance',
      current: true,
      childCount: 5,
      missing: 0,
      stubLabel: '+ 4 more here',
    })
  })

  it('maps an agent that leads a unit to an accent card with a group frame', () => {
    const desk = tree.nodes.get('agent:desk') as LinesNode
    expect(chartSub(desk)).toBe('Agent-led · answers: Ana')
    expect(toChartTree(tree, undefined, () => true).nodes.get('agent:desk')).toMatchObject({
      kind: 'accent',
      group: {
        title: 'Release Desk',
        caption: 'agent-led unit',
        detail: 'led by desk · accountable Ana',
      },
    })
  })
})
