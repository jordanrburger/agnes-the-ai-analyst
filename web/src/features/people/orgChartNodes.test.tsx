import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { mergeLines, type LinesNode } from './model'
import { chartCounts, chartNote, chartSub, lensNoun, lensOn, toChartTree } from './orgChartNodes'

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
      highlight_total: 0,
      highlight_revealed: 0,
      focus_id: null,
      total: 2,
      outside_directory_count: 0,
      directory_empty: false,
      viewer_outside_directory: false,
    },
    at: 1,
  },
])

function toChartTreeOf(node: LinesNode) {
  const one = { nodes: new Map([[node.id, node]]), children: new Map(), roots: [node.id] }
  return toChartTree(one, undefined).nodes.get(node.id)
}

describe('chart node mapping', () => {
  it('words the counts so the in-all number is last and short', () => {
    const ana = tree.nodes.get('person:ana') as LinesNode
    expect(chartCounts(ana)).toBe('5 reports · 26 in all')
    expect(chartNote(ana)).toBeUndefined()
  })

  it('counts the people who report and every agent the person is accountable for, from the API', () => {
    const boss = line('person:boss', null, 8, {
      reports_count: 8,
      agent_count: 5,
      descendants_count: 40,
    })
    expect(chartCounts(boss)).toBe('8 reports · 5 agents')
    expect(toChartTreeOf(boss)).toMatchObject({ reports: 8, agents: 5 })
    const direct = line('person:two', null, 3, { reports_count: 1, agent_count: 2 })
    expect(chartCounts(direct)).toBe('1 report · 2 agents')
    const onlyAgents = line('person:solo', null, 0, { reports_count: 0, agent_count: 3 })
    expect(chartCounts(onlyAgents)).toBe('3 agents')
    expect(toChartTreeOf(onlyAgents)).toMatchObject({ reports: 0, agents: 3 })
  })

  it('falls back to the reports and the in-all number when the agents are not shown', () => {
    const hidden = line('person:ana', null, 5, { descendants_count: 26, agent_count: null })
    expect(chartCounts(hidden)).toBe('5 reports · 26 in all')
    const none = line('person:zed', null, 4, { agent_count: 0, descendants_count: 9 })
    expect(chartCounts(none)).toBe('4 reports · 9 in all')
  })

  it('maps a person to a card with a title line and the viewer marked', () => {
    const chart = toChartTree(tree, 'person:ana')
    const ana = chart.nodes.get('person:ana')
    expect(ana).toMatchObject({
      kind: 'card',
      title: 'ana (you)',
      subtitle: 'Head',
      reports: 5,
      current: true,
      childCount: 5,
      missing: 0,
    })
  })

  it('asks for a photo only for a person who has one', () => {
    const photos = mergeLines([
      {
        answer: {
          nodes: [
            line('person:with', null, 0, { email: 'with@x.test', has_photo: true }),
            line('person:without', null, 0, { email: 'without@x.test', has_photo: false }),
          ],
          root_ids: [],
          roots_total: 2,
          highlight_total: 0,
          highlight_revealed: 0,
          focus_id: null,
          total: 2,
          outside_directory_count: 0,
          directory_empty: false,
          viewer_outside_directory: false,
        },
        at: 1,
      },
    ])
    const chart = toChartTree(photos, undefined)
    expect(chart.nodes.get('person:with')?.photoUrl).toBe(
      '/api/directory/people/with%40x.test/photo',
    )
    expect(chart.nodes.get('person:without')?.photoUrl).toBeUndefined()
  })

  it('maps an agent that leads a unit to an accent card with a group frame', () => {
    const desk = tree.nodes.get('agent:desk') as LinesNode
    expect(chartSub(desk)).toBe('Agent-led · Accountable: Ana')
    expect(toChartTree(tree, undefined).nodes.get('agent:desk')).toMatchObject({
      kind: 'accent',
      group: {
        title: 'Release Desk',
        caption: 'agent-led unit',
        detail: 'led by desk · accountable Ana',
      },
    })
  })
})

describe('views on the chart', () => {
  const lens = mergeLines([
    {
      answer: {
        nodes: [
          line('person:boss', null, 3, { highlight_match: false, highlight_below: 7 }),
          line('person:lead', 'person:boss', 1, { highlight_match: true, highlight_below: 0 }),
          line('person:gone', 'person:boss', 0, {
            highlight_match: true,
            highlight_below: 0,
            fix_reason: 'manager_not_listed',
          }),
        ],
        root_ids: ['person:boss'],
        roots_total: 1,
        highlight_total: 8,
        highlight_revealed: 0,
        focus_id: null,
        total: 3,
        outside_directory_count: 0,
        directory_empty: false,
        viewer_outside_directory: false,
      },
      at: 1,
    },
  ])

  it('mutes what does not match and says how many match below a card', () => {
    const chart = toChartTree(lens, undefined, { groups: ['agents'] })
    expect(chart.nodes.get('person:boss')).toMatchObject({ muted: true })
    expect(chart.nodes.get('person:boss')?.note).toMatch(/^7 agents below$/)
    expect(chart.nodes.get('person:lead')?.muted).toBe(false)
  })

  it('puts the reason on a card that needs fixing', () => {
    const chart = toChartTree(lens, undefined, { groups: ['needs_fixing'] })
    expect(chart.nodes.get('person:gone')).toMatchObject({
      note: "Manager isn't in the directory",
      noteTone: 'warning',
    })
    expect(chart.nodes.get('person:boss')?.note).toMatch(/7 cards to fix below$/)
  })

  it('mutes nothing without a view', () => {
    const chart = toChartTree(lens, undefined)
    expect([...chart.nodes.values()].some((node) => node.muted)).toBe(false)
    expect(chart.nodes.get('person:boss')?.note ?? '').not.toMatch(/below/)
  })
})

describe('the Operations and Coverage lenses', () => {
  const lens = mergeLines([
    {
      answer: {
        nodes: [
          line('person:busy', null, 0, {
            operations_count: 12,
            highlight_match: true,
          } as Partial<LinesNode>),
          line('person:calm', null, 0, {
            operations_count: 1,
            highlight_match: true,
          } as Partial<LinesNode>),
          line('person:solo', null, 0, {
            coverage_reason: 'only_holder',
            coverage_detail: 'Payouts',
            highlight_match: true,
          } as Partial<LinesNode>),
          line('agent:bare', null, 0, {
            coverage_reason: 'agent_no_backup',
            highlight_match: true,
          } as Partial<LinesNode>),
        ],
        root_ids: [],
        roots_total: 4,
        highlight_total: 4,
        highlight_revealed: 0,
        focus_id: null,
        total: 4,
        outside_directory_count: 0,
        directory_empty: false,
        viewer_outside_directory: false,
      },
      at: 1,
    },
  ])

  it('tints a person by how many questions they got and says the count', () => {
    const chart = toChartTree(lens, undefined, { groups: ['operations'] })
    expect(chart.nodes.get('person:busy')?.heat).toBe(3)
    expect(chart.nodes.get('person:busy')?.note).toContain('12')
    expect(chart.nodes.get('person:calm')?.heat).toBe(1)
    expect(chart.nodes.get('person:calm')?.note).toBeTruthy()
  })

  it('names the gap on the card', () => {
    const chart = toChartTree(lens, undefined, { groups: ['coverage'] })
    expect(chart.nodes.get('person:solo')?.note).toContain('Payouts')
    expect(chart.nodes.get('person:solo')?.noteTone).toBe('warning')
    expect(chart.nodes.get('agent:bare')?.note).toBeTruthy()
    expect(chart.nodes.get('person:solo')?.heat).toBeUndefined()
  })
})

describe('the Group lens', () => {
  it('is on only once a group is picked and counts members', () => {
    expect(lensOn({ groups: ['access_group'] })).toBe(false)
    expect(lensOn({ groups: ['access_group'], accessGroups: ['g1'] })).toBe(true)
    expect(lensNoun({ groups: ['access_group'], accessGroups: ['g1'] })).toEqual([
      'member',
      'members',
    ])
  })
})

describe('a chart with several highlights lit', () => {
  it('names what each lit card matches and counts matches below', () => {
    const ana = line('person:ana', null, 2, {
      highlight_match: true,
      highlight_below: 2,
      highlight_lenses: ['leads', 'away'],
    })
    const one = { nodes: new Map([[ana.id, ana]]), children: new Map(), roots: [ana.id] }
    const node = toChartTree(one, undefined, { groups: ['leads', 'away'] }).nodes.get(ana.id)
    render(<>{node?.badges}</>)
    expect(screen.getByText('Leads')).toBeTruthy()
    expect(screen.queryByText('Away')).toBeNull()
    expect(node?.note).toMatch(/2 matches below$/)
    expect(lensNoun({ groups: ['leads', 'away'] })).toEqual(['match', 'matches'])
  })

  it('keeps the question tint on a card lit for Agent questions beside another highlight', () => {
    const asked = line('person:ben', null, 0, {
      highlight_match: true,
      highlight_lenses: ['operations'],
      operations_count: 12,
    })
    const one = { nodes: new Map([[asked.id, asked]]), children: new Map(), roots: [asked.id] }
    const node = toChartTree(one, undefined, { groups: ['leads', 'operations'] }).nodes.get(
      asked.id,
    )
    expect(node?.heat).toBeGreaterThan(0)
  })
})
