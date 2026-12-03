import { describe, expect, it } from 'vitest'
import { laneRows, type FlowLayout, type FlowNodeSpec } from '../../patterns/flowLayout'
import { answeredNotOk } from './RunStrip'
import { pathFacts } from './runs'
import { inLaneOrder } from './runLanes'

describe('a rejected final approval in the status line', () => {
  const step = (output: Record<string, unknown>) => [
    { state: 'succeeded', step_path: 'ask', branch: '', iteration: 0, output },
  ]

  it('names a flag answer with a note field, like the card does', () => {
    expect(answeredNotOk(step({ approved: false, final_reply: 'No match.' }))).toBe(
      'Rejected at Ask: No match, the run went on',
    )
  })

  it('stays silent for an approval', () => {
    expect(answeredNotOk(step({ approved: true, final_reply: 'Yes.' }))).toBeNull()
  })
})

describe('a stopped test run', () => {
  it('lists the question it was waiting on under Not answered, not Ran', () => {
    const facts = pathFacts(
      { mode: 'test', exercised: ['read', 'ask'] } as never,
      undefined,
      ['read', 'ask'],
      ['ask'],
    )
    expect(facts.find((fact) => fact.label === 'Ran')?.value).toBe('Read')
    expect(facts.find((fact) => fact.label === 'Not answered')?.value).toBe('Ask')
  })
})

describe('steps of one parallel group in lanes', () => {
  const spec = (id: string, lane: string): FlowNodeSpec =>
    ({ id, title: id, shape: 'card', lane, glyph: 'action' }) as unknown as FlowNodeSpec
  const placed = (id: string, x: number, width: number, y: number) => ({
    id,
    x,
    y,
    width,
    height: 40,
    group: false,
  })

  it('share one left edge even when their layer is centred', () => {
    const nodes = [spec('a', 'one'), spec('b', 'two')]
    const row = {
      nodes: [placed('a', 100, 160, 0), placed('b', 120, 120, 50)],
      edges: [],
      width: 400,
      height: 100,
      vertical: false,
      wrapped: false,
    } as unknown as FlowLayout
    const out = laneRows(row, nodes, [], ['one', 'two'], true)
    const left = (id: string) => out.nodes.find((node) => node.id === id)?.x
    expect(left('a')).toBe(left('b'))
  })

  it('keep the order of the lanes in every lane mode', () => {
    const nodes = [
      { ...spec('x', ''), parent: 'g' },
      { ...spec('y', ''), parent: 'g' },
      spec('z', ''),
    ]
    const out = inLaneOrder(
      nodes,
      new Map([
        ['x', 2],
        ['y', 1],
      ]),
    )
    expect(out.map((node) => node.id)).toEqual(['y', 'x', 'z'])
  })
})
