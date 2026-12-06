import { describe, expect, it } from 'vitest'
import { layoutFlow, supportsLaneRows, usedLanes } from '../../patterns/flowLayout'
import { diagramModel, WORKFLOW_LANES } from './diagram'
import { parseLaneMode, runLanes } from './runLanes'
import type { Definition } from './types'

const DEFINITION = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    { read: { agent: 'reviewer', task: 'Read the comments' } },
    { ask: { human: 'dana@example.com', task: 'Decide' } },
    { count: { call: 'agnes.query', input: { sql: 'select 1' } } },
  ],
}

describe('runLanes', () => {
  const model = diagramModel(DEFINITION)

  it('draws one lane per agent, per person and one Built in lane, in the order the flow uses them', () => {
    const out = runLanes({ mode: 'who', model, definition: DEFINITION })
    expect(out.rows).toBe(true)
    expect(out.lanes.map((lane) => lane.label)).toEqual([
      'Built in',
      'reviewer',
      'dana@example.com',
    ])
    const laneOf = (key: string) =>
      out.nodes.find((node) => model.info.get(node.id)?.stepKey === key)?.lane
    expect(laneOf('read')).toBe(out.lanes[1]?.id)
    expect(laneOf('ask')).toBe(out.lanes[2]?.id)
    expect(laneOf('count')).toBe('built-in')
  })

  it('maps by kind to the workflow lanes and leaves no lanes at all for No lanes', () => {
    const kind = runLanes({ mode: 'kind', model, definition: DEFINITION })
    expect(kind.lanes).toEqual([...WORKFLOW_LANES])
    expect(kind.nodes.every((node) => node.lane !== undefined)).toBe(true)
    const none = runLanes({ mode: 'none', model, definition: DEFINITION })
    expect(none.rows).toBe(false)
    expect(none.nodes).toBe(model.nodes)
    expect(none.edges).toBe(model.edges)
  })

  it('reads a stored mode', () => {
    expect(parseLaneMode(null)).toBe('who')
    expect(parseLaneMode('kind')).toBe('kind')
  })
})

describe('runLanes with loops and branches', () => {
  const SHAPED: Definition = {
    workflow: 'w',
    trigger: { schedule: 'every 3h' },
    do: [
      { read: { agent: 'reviewer', task: 'Read the comments' } },
      {
        fan: {
          fork: {
            ask: { human: 'dana@example.com', task: 'Decide' },
            count: { call: 'agnes.query', input: { sql: 'select 1' } },
          },
        },
      },
      { again: { for: { max_iterations: 2, do: [{ work: { agent: 'writer' } }] } } },
      {
        route: {
          switch: [
            { when: true, do: [{ send: { call: 'slack.post_message' } }] },
            { default: [{ log: { agent: 'reviewer' } }] },
          ],
        },
      },
    ],
  }
  const model = diagramModel(SHAPED)

  it('draws lanes as rows for every shape, with the flattened connectors', () => {
    for (const mode of ['who', 'kind'] as const) {
      const out = runLanes({ mode, model, definition: SHAPED })
      expect(out.rows).toBe(true)
      expect(supportsLaneRows(out.nodes)).toBe(true)
      expect(out.edges.length).toBe(out.origins.length)
      expect(out.nodes.every((node) => node.lane)).toBe(true)
    }
  })

  it('puts parallel branches in their own lanes and a fork or loop in the lane before it', () => {
    const out = runLanes({ mode: 'who', model, definition: SHAPED })
    const laneOf = (id: string) => out.nodes.find((node) => node.id === id)?.lane
    expect(out.lanes.map((lane) => lane.label)).toEqual([
      'Built in',
      'reviewer',
      'dana@example.com',
      'writer',
    ])
    expect(laneOf('n:fan')).toBeUndefined()
    expect(laneOf('n:ask')).toBe('person:dana@example.com')
    expect(laneOf('n:count')).toBe('built-in')
    expect(laneOf('n:again')).toBe(laneOf('n:ask'))
    expect(laneOf('n:work')).toBe('agent:writer')
    expect(laneOf('n:route~after')).toBe(laneOf('n:route'))
    expect(out.edges.some((edge) => edge.from === 'n:work' && edge.to === 'n:again')).toBe(true)
  })

  it('draws a loop once per round when asked to unroll it', () => {
    const out = runLanes({ mode: 'kind', model, definition: SHAPED, loops: 'unroll' })
    expect(out.edges.some((edge) => edge.to === 'n:again' && edge.from === 'n:work')).toBe(false)
    expect(out.nodes.find((node) => node.id === 'n:again')?.lane).toBe('people')
  })

  it('lays the parallel steps of a fork and the options of a decision out in one column', async () => {
    const out = runLanes({ mode: 'who', model, definition: SHAPED })
    const order = usedLanes(out.nodes, out.lanes).map((lane) => lane.id)
    const layout = await layoutFlow(out.nodes, out.edges, false, false, undefined, order, true)
    const at = (id: string) => layout.nodes.find((node) => node.id === id)!
    expect(layout.lanes?.map((lane) => lane.id)).toEqual(order)
    expect(at('n:ask').x).toBe(at('n:count').x)
    expect(at('n:send').x).toBe(at('n:log').x)
    expect(at('n:work').x).toBeGreaterThan(at('n:again').x)
    expect(layout.edges).toHaveLength(out.edges.length)
  })
})
