import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FlowEdgeSpec, FlowLayout, FlowNodeSpec } from './flowLayout'

vi.mock('./flowLayout', async (original) => {
  const actual = await original<typeof import('./flowLayout')>()
  return {
    ...actual,
    layoutFlow: (nodes: FlowNodeSpec[], edges: FlowEdgeSpec[]): Promise<FlowLayout> => {
      const widths = nodes.map((node) => actual.chipWidth(node.title))
      return Promise.resolve({
        nodes: nodes.map((node, index) => ({
          id: node.id,
          x: widths.slice(0, index).reduce((sum, width) => sum + width + 40, 0),
          y: 0,
          width: widths[index] ?? 0,
          height: 40,
          group: false,
        })),
        edges: edges.map((edge, index) => ({
          id: `e${index}`,
          from: edge.from,
          to: edge.to,
          points: [],
          labelAt: null,
        })),
        width: widths.reduce((sum, width) => sum + width + 40, 0),
        height: 40 + widths.length,
        vertical: false,
        wrapped: false,
      })
    },
  }
})

import { FlowDiagram } from './FlowDiagram'
import { chipWidth } from './flowLayout'

const step = (id: string, title: string): FlowNodeSpec => ({
  id,
  shape: 'card',
  tone: 'action',
  glyph: 'action',
  title,
  openable: true,
})

describe('a field in the selected step card', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    )
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, value: 1200 })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    Reflect.deleteProperty(HTMLElement.prototype, 'clientWidth')
  })

  it('keeps focus when a new title gives the step a wider card', async () => {
    const before = 'Pass on'
    const after = 'Pass on to the parts finder'
    expect(chipWidth(after)).toBeGreaterThan(chipWidth(before))
    const card = {
      label: 'Step',
      onClose: vi.fn(),
      render: () => <input aria-label="Title" defaultValue="" />,
    }
    const draw = (title: string) => (
      <FlowDiagram
        label="Flow"
        nodes={[step('a', title), step('b', 'Notify')]}
        edges={[{ from: 'a', to: 'b' }]}
        selectedId="a"
        selectedCard={card}
        onOpen={vi.fn()}
        compact
        wrap
      />
    )
    const view = render(draw(before))
    await act(async () => {})
    const field = screen.getByRole('textbox', { name: 'Title' })
    await userEvent.click(field)
    await userEvent.type(field, 'Z')
    expect(document.activeElement).toBe(field)
    view.rerender(draw(after))
    await act(async () => {})
    await act(async () => {})
    expect(screen.getByRole('textbox', { name: 'Title' })).toBe(field)
    expect(document.activeElement).toBe(field)
    expect(field).toHaveValue('Z')
  })

  it('grows with its content in a compact diagram instead of scrolling on its own', async () => {
    render(
      <FlowDiagram
        label="Flow"
        nodes={[step('a', 'Pass on')]}
        edges={[]}
        selectedId="a"
        selectedCard={{ label: 'Step', onClose: vi.fn(), render: () => <p>Fields</p> }}
        onOpen={vi.fn()}
        compact
      />,
    )
    await act(async () => {})
    expect(screen.getByRole('dialog', { name: 'Step' })).toHaveAttribute('data-grows')
    const css = readFileSync(join(__dirname, 'FlowDiagram.css'), 'utf8')
    const rule = (selector: string) => {
      const at = css.indexOf(`${selector} {`)
      expect(at).toBeGreaterThanOrEqual(0)
      return css.slice(at, css.indexOf('}', at))
    }
    expect(rule('.flow-diagram__card[data-grows]')).toMatch(/max-height:\s*none/)
    expect(rule('.flow-diagram__card[data-grows]')).toMatch(/overflow:\s*visible/)
    expect(rule('.flow-diagram__card[data-grows] [data-card-footer]')).toMatch(/position:\s*static/)
  })
})
