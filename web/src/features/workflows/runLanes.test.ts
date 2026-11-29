import { describe, expect, it } from 'vitest'
import { diagramModel, WORKFLOW_LANES } from './diagram'
import { parseLaneMode, runLanes } from './runLanes'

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

  it('draws one lane per agent, per person and one Agnes lane, in the order the flow uses them', () => {
    const out = runLanes({ mode: 'who', model, definition: DEFINITION })
    expect(out.rows).toBe(true)
    expect(out.lanes.map((lane) => lane.label)).toEqual(['Agnes', 'reviewer', 'dana@example.com'])
    const laneOf = (key: string) =>
      out.nodes.find((node) => model.info.get(node.id)?.stepKey === key)?.lane
    expect(laneOf('read')).toBe(out.lanes[1]?.id)
    expect(laneOf('ask')).toBe(out.lanes[2]?.id)
    expect(laneOf('count')).toBe('agnes')
  })

  it('maps by kind to the workflow lanes and leaves no lanes at all for No lanes', () => {
    const kind = runLanes({ mode: 'kind', model, definition: DEFINITION })
    expect(kind.lanes).toEqual([...WORKFLOW_LANES])
    expect(kind.nodes.every((node) => node.lane !== undefined)).toBe(true)
    const none = runLanes({ mode: 'none', model, definition: DEFINITION })
    expect(none.rows).toBe(false)
    expect(none.nodes).toBe(model.nodes)
  })

  it('draws no rows for a workflow with a loop or a branch, and reads a stored mode', () => {
    const looped = { ...DEFINITION, do: [{ again: { for: { max_iterations: 2, do: [] } } }] }
    expect(runLanes({ mode: 'who', model: diagramModel(looped), definition: looped }).rows).toBe(
      false,
    )
    expect(parseLaneMode(null)).toBe('who')
    expect(parseLaneMode('kind')).toBe('kind')
  })
})
