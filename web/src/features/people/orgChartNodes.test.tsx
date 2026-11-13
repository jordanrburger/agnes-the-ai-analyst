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
    const ana = tree.nodes.get('person:ana') as LinesNode
    expect(chartCounts(ana, tree, false)).toBe('5 reports · 26 in all')
    expect(chartNote(ana, false, tree, false)).toBe('+ 5 reports · 26 in all')
    expect(chartNote(ana, true, tree, false)).toBe('5 reports · 26 in all')
  })

  it('counts people as reports and agents separately, never agents as reports', () => {
    const mixed = mergeLines([
      {
        answer: {
          nodes: [
            line('person:boss', null, 4, { descendants_count: 4 }),
            line('person:p1', 'person:boss', 0),
            line('person:p2', 'person:boss', 0),
            line('agent:a1', 'person:boss', 0),
            line('agent:a2', 'person:boss', 0),
          ],
          root_ids: [],
          roots_total: 1,
          focus_id: null,
          total: 5,
          outside_directory_count: 0,
          directory_empty: false,
          viewer_outside_directory: false,
        },
        at: 1,
      },
    ])
    const boss = mixed.nodes.get('person:boss') as LinesNode
    expect(chartCounts(boss, mixed, true)).toBe('2 reports · 2 agents')
    expect(chartNote(boss, false, mixed, true)).toBe('+ 2 reports · 2 agents')
    const partial = { ...boss, children_included: false }
    expect(chartCounts(partial, mixed, true)).toBe('4 under it')
    expect(chartCounts(partial, mixed, false)).toBe('4 reports')
  })

  it('maps a person to a card with a title line and the viewer marked', () => {
    const chart = toChartTree(tree, 'person:ana', () => true, false)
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
    expect(chartSub(desk)).toBe('Agent-led · Accountable: Ana')
    expect(toChartTree(tree, undefined, () => true, false).nodes.get('agent:desk')).toMatchObject({
      kind: 'accent',
      group: {
        title: 'Release Desk',
        caption: 'agent-led unit',
        detail: 'led by desk · accountable Ana',
      },
    })
  })
})
