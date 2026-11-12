import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FlowLayout, FlowNodeSpec } from './flowLayout'

vi.mock('./flowLayout', async (original) => {
  const actual = await original<typeof import('./flowLayout')>()
  return {
    ...actual,
    layoutFlow: (nodes: FlowNodeSpec[]): Promise<FlowLayout> =>
      Promise.resolve({
        nodes: nodes.map((node, index) => ({
          id: node.id,
          x: 0,
          y: index * 100,
          width: 200,
          height: 80,
          group: false,
        })),
        edges: [],
        width: 200,
        height: nodes.length * 100,
        vertical: true,
      }),
  }
})

import { FlowDiagram } from './FlowDiagram'

const spec = (id: string): FlowNodeSpec => ({
  id,
  shape: 'card',
  tone: 'action',
  glyph: 'action',
  title: `Step ${id}`,
})

describe('FlowDiagram', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    )
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, value: 800 })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    Reflect.deleteProperty(HTMLElement.prototype, 'clientWidth')
  })

  it('survives its steps changing while it is on screen', async () => {
    const view = render(
      <FlowDiagram label="Flow" nodes={[spec('a'), spec('b')]} edges={[]} lanes={undefined} />,
    )
    await act(async () => {})
    await act(async () => {
      view.rerender(<FlowDiagram label="Flow" nodes={[spec('c')]} edges={[]} lanes={undefined} />)
    })
    await act(async () => {})
    expect(screen.queryByText('Something went wrong!')).toBeNull()
  })

  it('shows changed titles and details of the same steps without waiting for a new layout', async () => {
    const view = render(
      <FlowDiagram label="Flow" nodes={[spec('a')]} edges={[]} lanes={undefined} />,
    )
    await act(async () => {})
    expect(screen.getByText('Step a')).toBeTruthy()
    await act(async () => {
      view.rerender(
        <FlowDiagram
          label="Flow"
          nodes={[{ ...spec('a'), title: 'Renamed', detail: 'ran 2 times' }]}
          edges={[]}
          lanes={undefined}
        />,
      )
    })
    expect(screen.getByText('Renamed')).toBeTruthy()
    expect(screen.getByText('ran 2 times')).toBeTruthy()
  })
})
