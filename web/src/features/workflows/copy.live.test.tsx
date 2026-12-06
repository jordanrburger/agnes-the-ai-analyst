import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FlowEdgeSpec, FlowLayout, FlowNodeSpec } from '../../patterns/flowLayout'
import { outputSummary } from './passes'

vi.mock('../../patterns/flowLayout', async (original) => {
  const actual = await original<typeof import('../../patterns/flowLayout')>()
  return {
    ...actual,
    layoutFlow: (nodes: FlowNodeSpec[], edges: FlowEdgeSpec[]): Promise<FlowLayout> =>
      Promise.resolve({
        nodes: nodes.map((node, index) => ({
          id: node.id,
          x: 0,
          y: index * 100,
          width: 200,
          height: 80,
          group: false,
        })),
        edges: edges.map((edge, index) => ({
          id: `e${index}`,
          from: edge.from,
          to: edge.to,
          points: [],
          labelAt: null,
        })),
        width: 200,
        height: nodes.length * 100,
        vertical: true,
        wrapped: false,
      }),
  }
})

import { FlowDiagram } from '../../patterns/FlowDiagram'

const card = (id: string): FlowNodeSpec => ({
  id,
  shape: 'card',
  tone: 'action',
  glyph: 'action',
  title: `Step ${id}`,
})

describe('run card copy', () => {
  it('does not double the full stop after a quoted answer', () => {
    expect(outputSummary({ answer: 'OK, pass it on.' })).toBe('Returned answer “OK, pass it on.”')
    expect(outputSummary({ decision: 'ok' })).toBe('Returned decision “ok”.')
  })

  describe('diagram legend', () => {
    beforeEach(() => {
      vi.stubGlobal(
        'ResizeObserver',
        class {
          observe() {}
          unobserve() {}
          disconnect() {}
        },
      )
      Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
        configurable: true,
        value: 800,
      })
    })
    afterEach(() => {
      vi.unstubAllGlobals()
      Reflect.deleteProperty(HTMLElement.prototype, 'clientWidth')
    })

    it("names unreached steps of a finished run Didn't run, not Hasn't run yet", async () => {
      const { container } = render(
        <FlowDiagram
          label="Flow"
          compact
          nodes={[card('a'), card('b')]}
          edges={[{ from: 'a', to: 'b' }]}
          statuses={{
            a: { tone: 'ready', label: 'Done', finished: true },
            b: { tone: 'stopped', label: "Didn't run", skipped: true },
          }}
        />,
      )
      await screen.findAllByText('Step a')
      const legend = container.querySelector('.flow-diagram__states')
      expect(legend?.textContent).toContain("Didn't run")
      expect(legend?.textContent).not.toContain("Hasn't run yet")
    })
  })
})
