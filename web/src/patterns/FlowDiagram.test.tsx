import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FlowEdgeSpec, FlowLayout, FlowNodeSpec } from './flowLayout'

vi.mock('./flowLayout', async (original) => {
  const actual = await original<typeof import('./flowLayout')>()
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
          group: node.shape === 'group',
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

import { FlowDiagram } from './FlowDiagram'

const spec = (id: string): FlowNodeSpec => ({
  id,
  shape: 'card',
  tone: 'action',
  glyph: 'action',
  title: `Step ${id}`,
})

const slot = (id: string, title: string): FlowNodeSpec => ({
  id,
  shape: 'slot',
  tone: 'flow',
  glyph: 'add',
  title,
})

const fan: FlowNodeSpec = { ...spec('g'), shape: 'group', glyph: 'fork', title: 'Fan out' }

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

  it('describes no node moves or deletes, which the diagram does not offer', async () => {
    render(
      <FlowDiagram
        label="Flow"
        nodes={[{ ...spec('a'), openable: true }, spec('b')]}
        edges={[{ from: 'a', to: 'b' }]}
        onOpen={() => {}}
      />,
    )
    await act(async () => {})
    expect(screen.getByRole('button', { name: 'Step a' })).toBeTruthy()
    const described = Array.from(document.querySelectorAll('[aria-describedby]'))
      .flatMap((element) => (element.getAttribute('aria-describedby') ?? '').split(' '))
      .map((id) => document.getElementById(id)?.textContent ?? '')
      .join(' ')
    expect(described).not.toMatch(/arrow keys|delete|remove/i)
    expect(document.querySelector('[aria-live="assertive"]')).toBeNull()
    expect(document.body.textContent).not.toMatch(/press enter or space|delete|remove it/i)
  })

  it('draws no edit controls without the edit props', async () => {
    render(
      <FlowDiagram
        label="Flow"
        nodes={[{ ...spec('a'), openable: true }, fan]}
        edges={[]}
        onOpen={() => {}}
      />,
    )
    await act(async () => {})
    expect(screen.queryByRole('button', { name: /^More for/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Fan out' })).toBeNull()
    expect(document.querySelector('.flow-diagram__problem')).toBeNull()
  })

  it('puts the + of a connector and the card menus in the tab order in reading order', async () => {
    const onOpen = vi.fn()
    const onInsert = vi.fn()
    const remove = vi.fn()
    render(
      <FlowDiagram
        label="Flow"
        nodes={[
          { ...spec('a'), openable: true },
          { ...spec('b'), openable: true },
        ]}
        edges={[{ from: 'a', to: 'b', insert: { id: 's1', label: 'Add a step after “Step a”' } }]}
        onOpen={onOpen}
        onInsert={onInsert}
        cardMenu={(id) => [
          { label: 'Move earlier', disabled: true, disabledReason: 'It is already first' },
          { label: 'Delete', danger: true, onSelect: () => remove(id) },
        ]}
        problems={{ b: { count: 2, label: '2 problems' } }}
      />,
    )
    await act(async () => {})
    const order: (string | null)[] = []
    for (let i = 0; i < 5; i++) {
      await userEvent.tab()
      order.push(document.activeElement?.getAttribute('aria-label') ?? null)
    }
    expect(order).toEqual([
      'Step a',
      'More for Step a',
      'Add a step after “Step a”',
      'Step b, 2 problems',
      'More for Step b',
    ])
    await userEvent.click(screen.getByRole('button', { name: 'Add a step after “Step a”' }))
    expect(onInsert).toHaveBeenCalledWith('s1')
    await userEvent.click(screen.getByRole('button', { name: 'More for Step b' }))
    expect(await screen.findByText('It is already first')).toBeTruthy()
    await userEvent.click(screen.getByText('Delete'))
    expect(remove).toHaveBeenCalledWith('b')
    expect(onOpen).not.toHaveBeenCalled()
  })

  it('colours a card by its lane and names the lanes in use above the diagram', async () => {
    render(
      <FlowDiagram
        label="Flow"
        nodes={[
          { ...spec('a'), lane: 'agents' },
          { ...spec('b'), lane: 'people' },
        ]}
        edges={[]}
        lanes={[
          { id: 'people', label: 'People', color: 'violet' },
          { id: 'agents', label: 'Agents', color: 'navy' },
          { id: 'checks', label: 'Checks', color: 'amber' },
        ]}
      />,
    )
    await act(async () => {})
    const legend = document.querySelector('.flow-diagram__legend')
    expect(legend?.textContent).toBe('PeopleAgents')
    const card = screen.getByRole('group', { name: 'Step a, in Agents' })
    expect(card.getAttribute('data-lane')).toBe('agents')
    expect(card.getAttribute('style')).toContain('--lane-main')
  })

  it('opens a card note’s own target when the note is clicked, and the card otherwise', async () => {
    const onOpen = vi.fn()
    render(
      <FlowDiagram
        label="Flow"
        nodes={[{ ...spec('a'), openable: true, note: 'Approved by: Sender', noteTarget: 'a~ok' }]}
        edges={[]}
        onOpen={onOpen}
      />,
    )
    await act(async () => {})
    fireEvent.click(screen.getByText('Approved by: Sender'))
    expect(onOpen).toHaveBeenLastCalledWith('a~ok')
    fireEvent.click(screen.getByText('Step a'))
    expect(onOpen).toHaveBeenLastCalledWith('a')
  })

  it('lets a group be selected and opens the kind menu behind a +', async () => {
    const onOpen = vi.fn()
    const pick = vi.fn()
    render(
      <FlowDiagram
        label="Flow"
        nodes={[
          { ...fan, openable: true },
          { ...slot('s1', 'Add a step at the start of “Fan out”'), parent: 'g' },
        ]}
        edges={[]}
        selectedId="g"
        onOpen={onOpen}
        insertMenu={(id) => [{ label: 'Agent', onSelect: () => pick(id) }]}
      />,
    )
    await act(async () => {})
    const head = screen.getByRole('button', { name: 'Fan out' })
    expect(head.getAttribute('aria-pressed')).toBe('true')
    await userEvent.click(head)
    expect(onOpen).toHaveBeenCalledWith('g')
    await userEvent.click(
      screen.getByRole('button', { name: 'Add a step at the start of “Fan out”' }),
    )
    await userEvent.click(await screen.findByText('Agent'))
    expect(pick).toHaveBeenCalledWith('s1')
  })

  it('moves a card dragged onto an allowed connector, and Escape cancels a drag', async () => {
    vi.stubGlobal('matchMedia', (media: string) => ({
      matches: true,
      media,
      addEventListener() {},
      removeEventListener() {},
    }))
    const onMove = vi.fn()
    const onOpen = vi.fn()
    render(
      <FlowDiagram
        label="Flow"
        nodes={[spec('a'), spec('b'), { ...spec('c'), openable: true }]}
        edges={[
          { from: 'a', to: 'b', insert: { id: 's1', label: 'Add a step after “Step a”' } },
          { from: 'b', to: 'c', insert: { id: 's2', label: 'Add a step after “Step b”' } },
        ]}
        onOpen={onOpen}
        onInsert={() => {}}
        cardMenu={() => [{ label: 'Move to…', onSelect: () => {} }]}
        moveTargets={(id) => (id === 'c' ? ['s1'] : [])}
        onMove={onMove}
      />,
    )
    await act(async () => {})
    const card = screen.getByRole('button', { name: 'Step c' })
    expect(card.getAttribute('data-movable')).toBe('true')
    expect(document.querySelectorAll('[data-movable]')).toHaveLength(1)
    const viewport = document.querySelector<HTMLElement>('.react-flow__viewport')
    const [tx, ty, zoom] = (viewport?.style.transform.match(/-?[\d.]+/g) ?? ['0', '0', '1']).map(
      Number,
    ) as [number, number, number]
    const at = (x: number, y: number) => ({ clientX: x * zoom + tx, clientY: y * zoom + ty })
    const drag = () => {
      fireEvent.pointerDown(card, {
        button: 0,
        pointerType: 'mouse',
        pointerId: 1,
        ...at(100, 240),
      })
      fireEvent.pointerMove(card, { pointerId: 1, ...at(100, 90) })
    }

    drag()
    expect(document.querySelector('.flow-diagram__ghost')).toBeTruthy()
    expect(card.getAttribute('data-dragged')).toBe('true')
    const marks = [...document.querySelectorAll('.flow-diagram__insert')].map((element) =>
      element.getAttribute('data-drop'),
    )
    expect(marks).toEqual(['active', 'off'])
    fireEvent.pointerUp(card, { pointerId: 1 })
    expect(onMove).toHaveBeenCalledWith('c', 's1')
    fireEvent.click(card)
    expect(onOpen).not.toHaveBeenCalled()
    expect(document.querySelector('.flow-diagram__ghost')).toBeNull()

    drag()
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.querySelector('.flow-diagram__ghost')).toBeNull()
    fireEvent.pointerUp(card, { pointerId: 1 })
    expect(onMove).toHaveBeenCalledTimes(1)
  })

  it('shows the selected step card and closes it on Escape', async () => {
    const onClose = vi.fn()
    const nodes = [{ ...spec('a'), openable: true }, spec('b')]
    render(
      <FlowDiagram
        label="Flow"
        nodes={nodes}
        edges={[]}
        selectedId="a"
        onOpen={vi.fn()}
        selectedCard={{ label: 'Step details', onClose, render: () => <p>Details body</p> }}
      />,
    )
    await act(async () => {})
    expect(screen.getByRole('dialog', { name: 'Step details' })).toBeTruthy()
    expect(screen.getByText('Details body')).toBeTruthy()
    await userEvent.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
