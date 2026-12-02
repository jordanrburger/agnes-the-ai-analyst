import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { laneRows, type FlowLayout, type FlowNodeSpec } from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { overlayStatuses } from './RunOverlay'
import { runMenu } from './RunStrip'
import { notOkAnswer } from './taskAnswer'
import { unansweredSteps } from './unanswered'
import type { Definition, RunStep } from './types'

const css = (path: string): string => readFileSync(new URL(path, import.meta.url), 'utf8')

describe('parallel steps in lane rows', () => {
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

  it('share one left edge when the layer is not centred on one line', () => {
    const nodes = [spec('a', 'one'), spec('b', 'one'), spec('c', 'two')]
    const row = {
      nodes: [placed('a', 100, 160, 0), placed('b', 130, 100, 50), placed('c', 136, 110, 100)],
      edges: [],
      width: 400,
      height: 150,
      vertical: false,
      wrapped: false,
    } as unknown as FlowLayout
    const out = laneRows(row, nodes, [], ['one', 'two'], true)
    const left = (id: string) => out.nodes.find((node) => node.id === id)?.x
    expect(left('a')).toBe(left('b'))
    expect(left('a')).toBe(left('c'))
  })

  it('keep the order of the definition inside a lane, whatever the layout put first', () => {
    const nodes = [spec('first', 'one'), spec('second', 'one'), spec('third', 'one')]
    const row = {
      nodes: [
        placed('first', 100, 100, 100),
        placed('second', 100, 100, 0),
        placed('third', 100, 100, 50),
      ],
      edges: [],
      width: 400,
      height: 150,
      vertical: false,
      wrapped: false,
    } as unknown as FlowLayout
    const out = laneRows(row, nodes, [], ['one'], true)
    const top = (id: string) => out.nodes.find((node) => node.id === id)?.y as number
    expect(top('first')).toBeLessThan(top('second'))
    expect(top('second')).toBeLessThan(top('third'))
  })
})

describe('the zoom strip and an open step card', () => {
  const flow = css('../../patterns/FlowDiagram.css')

  it('takes pointer events only on its buttons and minimap', () => {
    expect(flow).toMatch(/\.flow-diagram__zoom \{[^}]*pointer-events: none/s)
    expect(flow).toMatch(
      /\.flow-diagram__zoom > \*,\s*\.flow-diagram__zoom \.flow-diagram__minimap \{\s*pointer-events: auto/,
    )
  })

  it('lies under the diagram while a card is open', () => {
    expect(flow).toMatch(/:has\(\.flow-diagram__card\) \.react-flow \{\s*z-index: 7/)
  })

  it('does not cut the group hint to a few letters', () => {
    expect(flow).toMatch(/\.flow-diagram__group-detail\[data-cut\] \{\s*visibility: hidden/)
  })
})

const ASKING: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    { read: { agent: 'reviewer', task: 'Read' } },
    { ask: { human: 'dana@example.com', task: 'Decide' } },
  ],
}

const step = (path: string, state: string, extra: Partial<RunStep> = {}): RunStep => ({
  id: `s-${path}`,
  run_id: 'r',
  step_path: path,
  branch: '',
  iteration: 0,
  state,
  attempts: 1,
  max_attempts: 1,
  decision: null,
  output: null,
  started_at: null,
  finished_at: null,
  ...extra,
})

describe('a stopped test run', () => {
  it('counts a person step that was stopped while waiting as not answered', () => {
    const steps = [
      step('read', 'succeeded'),
      step('ask', 'failed', { decision: { cancelled: true } }),
    ]
    expect(unansweredSteps(steps, ASKING)).toEqual(['ask'])
  })

  it('does not count a stopped agent step', () => {
    expect(unansweredSteps([step('read', 'failed')], ASKING)).toEqual([])
  })
})

describe('a rejected person step on the diagram', () => {
  it('is not drawn as Done', () => {
    const model = diagramModel(ASKING)
    const steps = [
      step('read', 'succeeded'),
      step('ask', 'succeeded', { output: { approved: false } }),
    ]
    const out = overlayStatuses(model, steps, true)
    const node = model.nodes.find((n) => model.info.get(n.id)?.stepKey === 'ask')
    const status = node ? out[node.id] : undefined
    expect(node?.detail?.startsWith('Waits for ')).toBe(true)
    expect(status?.label).toBe('Rejected')
    expect(notOkAnswer({ approved: true })).toBeNull()
  })
})

describe('the run picker', () => {
  const run = (id: string, at: string) =>
    ({
      id,
      mode: 'live',
      state: 'succeeded',
      created_at: at,
      started_at: at,
      definition_version: 1,
    }) as never
  const runs = Array.from({ length: 12 }, (_, i) =>
    run(`new${i}`, `2026-11-${String(30 - i).padStart(2, '0')}T10:00:00Z`),
  )
  const picker = { runs, runHref: (id: string) => `/r/${id}`, allRunsHref: '/all' }

  it('lists the shown run as shown now even when it came from an older page', () => {
    const older = run('old', '2026-01-01T10:00:00Z')
    const items = runMenu(picker, 'old', new Date('2026-12-01T10:00:00Z'), older)
    expect(items.some((item) => /shown now/.test(item.label))).toBe(true)
  })
})
