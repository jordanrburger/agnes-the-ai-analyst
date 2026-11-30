import { describe, expect, it } from 'vitest'
import { supportsLaneRows, type FlowEdgeSpec } from '../../patterns/flowLayout'
import { AFTER_DECISION, diagramModel } from './diagram'
import { laneGraph, REPEAT_LABEL } from './laneGraph'
import type { Definition } from './types'

const pairs = (edges: readonly FlowEdgeSpec[]) =>
  edges.map((edge) => `${edge.from}>${edge.to}${edge.label ? `|${edge.label}` : ''}`)

const SHAPES: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    { draft: { agent: 'a', title: 'Draft summary' } },
    {
      route: {
        switch: [
          { when: true, do: [{ send: { call: 'slack.post_message' } }] },
          { default: [{ log: { agent: 'b' } }] },
        ],
      },
    },
    { fan: { fork: { left: { do: [{ one: { agent: 'a' } }] }, right: { agent: 'c' } } } },
    { again: { for: { max_iterations: 2, do: [{ work: { agent: 'b' } }] } } },
    {
      fix: {
        rework: { max_repeats: 2, do: [{ redo: { agent: 'b' } }, { check: { agent: 'c' } }] },
      },
    },
    { last: { agent: 'z' } },
  ],
}

describe('laneGraph', () => {
  const model = diagramModel(SHAPES)
  const flat = laneGraph(model.nodes, model.edges)
  const node = (id: string) => flat.nodes.find((n) => n.id === id)

  it('turns every group into a pill that keeps its id and leaves a flat graph', () => {
    expect(supportsLaneRows(model.nodes)).toBe(false)
    expect(supportsLaneRows(flat.nodes)).toBe(true)
    expect(flat.nodes.some((n) => n.scope === 'branch')).toBe(false)
    expect(node('n:fan')).toMatchObject({
      shape: 'pill',
      glyph: 'fork',
      detail: 'at the same time',
    })
    expect(node('n:fan')?.branches).toBeUndefined()
    expect(node('n:again')).toMatchObject({ shape: 'pill', glyph: 'repeat' })
    expect(node('n:again')?.detail).toBe('repeat up to 2 times')
    expect(node('n:fix')?.detail).toBe('Repeats up to 2 times when rejected')
    expect(flat.nodes[0]?.id).toBe(model.nodes[0]?.id)
  })

  it('opens a fork into its branches and joins them into the next step', () => {
    const edges = pairs(flat.edges)
    expect(edges).toContain('n:fan>n:one')
    expect(edges).toContain('n:fan>n:right')
    expect(edges).toContain('n:one>n:again')
    expect(edges).toContain('n:right>n:again')
    expect(edges.filter((edge) => edge.endsWith('>n:fan'))).toEqual(['n:route~after>n:fan'])
  })

  it('draws a loop and a rework block once with a connector back to their pill', () => {
    const edges = pairs(flat.edges)
    expect(edges).toContain('n:again>n:work')
    expect(edges).toContain('n:work>n:fix|when done')
    expect(edges).toContain('n:fix>n:redo')
    expect(edges).toContain('n:redo>n:check')
    expect(edges).toContain('n:check>n:last|when done')
    const back = flat.edges.filter((edge) => edge.label === REPEAT_LABEL)
    expect(pairs(back)).toEqual(['n:work>n:again|repeat', 'n:check>n:fix|repeat'])
    expect(back.every((edge) => edge.reference)).toBe(true)
    const unrolled = laneGraph(model.nodes, model.edges, { loops: 'unroll' })
    expect(unrolled.edges.some((edge) => edge.label === REPEAT_LABEL)).toBe(false)
  })

  it('drops the frames of a decision and sends each condition to its first step', () => {
    const edges = pairs(flat.edges)
    expect(edges).toContain('n:route>n:send|Always')
    expect(edges).toContain('n:route>n:log|otherwise')
    expect(edges).toContain('n:send>n:route~after')
    expect(edges).toContain('n:log>n:route~after')
    expect(node('n:route~after')?.title).toBe(AFTER_DECISION)
  })

  it('keeps where each connector came from, and none for the ones it adds', () => {
    const drawnAt = (from: string, to: string) =>
      flat.origins[flat.edges.findIndex((edge) => edge.from === from && edge.to === to)]
    const modelAt = (from: string, to: string) =>
      model.edges.findIndex((edge) => edge.from === from && edge.to === to)
    expect(drawnAt('n:one', 'n:again')).toBe(modelAt('n:fan', 'n:again'))
    expect(drawnAt('n:right', 'n:again')).toBe(modelAt('n:fan', 'n:again'))
    expect(drawnAt('n:route', 'n:send')).toBe(modelAt('n:route', 'n:route~case:0'))
    expect(drawnAt('n:draft', 'n:route')).toBe(modelAt('n:draft', 'n:route'))
    expect(drawnAt('n:fan', 'n:one')).toBeNull()
    expect(drawnAt('n:work', 'n:again')).toBeNull()
    expect(flat.origins).toHaveLength(flat.edges.length)
  })

  it('ends an otherwise branch at its end, inside a loop too, with no way on or back', () => {
    const definition: Definition = {
      do: [
        {
          again: {
            for: {
              max_iterations: 2,
              do: [
                {
                  pick: {
                    switch: [{ when: 'a == 1', do: [{ one: { agent: 'a' } }] }, { default: 'end' }],
                  },
                },
              ],
            },
          },
        },
        { next: { agent: 'z' } },
      ],
    }
    const nested = diagramModel(definition)
    const out = laneGraph(nested.nodes, nested.edges)
    const end = out.nodes.find((n) => n.shape === 'end')!
    expect(supportsLaneRows(out.nodes)).toBe(true)
    expect(out.edges.some((edge) => edge.from === end.id)).toBe(false)
    expect(out.edges.find((edge) => edge.to === end.id)).toMatchObject({
      from: 'n:pick',
      label: 'otherwise',
    })
    expect(pairs(out.edges)).toEqual(
      expect.arrayContaining([
        'n:again>n:pick',
        'n:pick>n:one|The condition is met',
        'n:one>n:pick~after',
        'n:pick~after>n:next|when done',
        'n:pick~after>n:again|repeat',
      ]),
    )
  })

  it('lifts the editing slots with their steps and keeps every insertion point once', () => {
    const editing = diagramModel(SHAPES, { edit: true })
    const out = laneGraph(editing.nodes, editing.edges)
    expect(supportsLaneRows(out.nodes)).toBe(true)
    const kept = (graph: { nodes: typeof out.nodes; edges: typeof out.edges }) =>
      [
        ...graph.nodes.filter((n) => n.shape === 'slot').map((n) => n.id),
        ...graph.edges.flatMap((edge) => (edge.insert ? [edge.insert.id] : [])),
      ].sort()
    expect(kept(out)).toEqual(kept(editing))
    expect(pairs(out.edges)).toContain('n:again>slot:again:do:^')
    expect(pairs(out.edges)).toContain('slot:again:do:work>n:again|repeat')
  })
})
