import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  KnowledgeMap,
  boxesOverlap,
  ringLayout,
  type KnowledgeMapGroup,
  type KnowledgeMapNode,
} from './KnowledgeMap'

const GROUPS: KnowledgeMapGroup[] = [
  { key: 'center', label: 'This artifact', count: 1 },
  { key: 'artifact', label: 'Artifacts', count: 6 },
  { key: 'decision', label: 'Decisions', count: 22 },
]

const NODES: KnowledgeMapNode[] = [
  { id: 'c', label: 'Centre', group: 'center' },
  ...Array.from({ length: 6 }, (_, i) => ({
    id: `a${i}`,
    label: `Artifact ${i}`,
    group: 'artifact',
  })),
  ...Array.from({ length: 22 }, (_, i) => ({
    id: `d${i}`,
    label: `Decision ${i}`,
    group: 'decision',
  })),
]

const NODE_RADIUS = 10

describe('KnowledgeMap rings layout', () => {
  it('keeps every node of a 29-node map clear of every other', () => {
    const points = ringLayout(NODES, GROUPS, 90, 1.5)
    expect(points.size).toBe(NODES.length)
    const boxes = [...points.values()].map(
      ({ x, y }) =>
        [x - NODE_RADIUS, y - NODE_RADIUS, 2 * NODE_RADIUS, 2 * NODE_RADIUS] as [
          number,
          number,
          number,
          number,
        ],
    )
    boxes.forEach((box, i) =>
      boxes.slice(i + 1).forEach((other) => expect(boxesOverlap(box, other)).toBe(false)),
    )
  })

  it('puts the first group in the middle and later groups further out', () => {
    const points = ringLayout(NODES, GROUPS, 90)
    const distance = (id: string) => Math.hypot(points.get(id)!.x, points.get(id)!.y)
    expect(distance('c')).toBe(0)
    expect(distance('d0')).toBeGreaterThan(distance('a0'))
  })
})

describe('KnowledgeMap bare', () => {
  it('shows the legend with each type and its count', () => {
    render(
      <KnowledgeMap bare legend label="Knowledge map" nodes={NODES} links={[]} groups={GROUPS} />,
    )
    const legend = screen.getByRole('list', { name: 'Show or hide a type on the map' })
    expect(within(legend).getByRole('button', { name: /22\s*Decisions/ })).toBeInTheDocument()
  })

  it('leaves a type with no nodes out of the legend, and hiding the last type shows them all again', async () => {
    const nodes = NODES.filter((node) => node.group !== 'artifact')
    const groups = [GROUPS[0]!, { ...GROUPS[1]!, count: 0 }, GROUPS[2]!]
    render(
      <KnowledgeMap bare legend label="Knowledge map" nodes={nodes} links={[]} groups={groups} />,
    )
    const legend = screen.getByRole('list', { name: 'Show or hide a type on the map' })
    expect(within(legend).queryByRole('button', { name: /Artifacts/ })).toBeNull()
    const centre = within(legend).getByRole('button', { name: /This artifact/ })
    const decisions = within(legend).getByRole('button', { name: /Decisions/ })
    fireEvent.click(centre)
    await waitFor(() => expect(centre).toHaveAttribute('aria-pressed', 'false'))
    fireEvent.click(decisions)
    await waitFor(() => expect(centre).toHaveAttribute('aria-pressed', 'true'))
    expect(decisions).toHaveAttribute('aria-pressed', 'true')
  })

  it('shows only one type on a double-click', async () => {
    const nodes = NODES.filter((node) => node.group !== 'artifact')
    const groups = [GROUPS[0]!, { ...GROUPS[1]!, count: 0 }, GROUPS[2]!]
    render(
      <KnowledgeMap bare legend label="Knowledge map" nodes={nodes} links={[]} groups={groups} />,
    )
    const legend = screen.getByRole('list', { name: 'Show or hide a type on the map' })
    const centre = within(legend).getByRole('button', { name: /This artifact/ })
    const decisions = within(legend).getByRole('button', { name: /Decisions/ })
    fireEvent.click(decisions)
    fireEvent.click(decisions)
    fireEvent.doubleClick(decisions)
    await waitFor(() => expect(centre).toHaveAttribute('aria-pressed', 'false'))
    expect(decisions).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(within(legend).getByRole('button', { name: 'Show all' }))
    expect(centre).toHaveAttribute('aria-pressed', 'true')
  })
})

describe('KnowledgeMap legend without a mouse', () => {
  const setup = () => {
    const nodes = NODES.filter((node) => node.group !== 'artifact')
    const groups = [GROUPS[0]!, { ...GROUPS[1]!, count: 0 }, GROUPS[2]!]
    render(
      <KnowledgeMap bare legend label="Knowledge map" nodes={nodes} links={[]} groups={groups} />,
    )
    const legend = screen.getByRole('list', { name: 'Show or hide a type on the map' })
    return {
      centre: within(legend).getByRole('button', { name: /This artifact/ }),
      decisions: within(legend).getByRole('button', { name: /Decisions/ }),
    }
  }

  it('shows only the focused type on Shift+Enter', () => {
    const { centre, decisions } = setup()
    expect(decisions).toHaveAttribute('aria-keyshortcuts', 'Shift+Enter')
    decisions.focus()
    fireEvent.keyDown(decisions, { key: 'Enter', shiftKey: true })
    expect(centre).toHaveAttribute('aria-pressed', 'false')
    expect(decisions).toHaveAttribute('aria-pressed', 'true')
  })

  it('shows only the held type on a long press and does not also toggle it', () => {
    vi.useFakeTimers()
    try {
      const { centre, decisions } = setup()
      fireEvent.pointerDown(decisions, { pointerType: 'touch' })
      act(() => vi.advanceTimersByTime(600))
      fireEvent.pointerUp(decisions, { pointerType: 'touch' })
      fireEvent.click(decisions)
      act(() => vi.advanceTimersByTime(600))
      expect(centre).toHaveAttribute('aria-pressed', 'false')
      expect(decisions).toHaveAttribute('aria-pressed', 'true')
    } finally {
      vi.useRealTimers()
    }
  })

  it('treats a short tap as a plain toggle', () => {
    vi.useFakeTimers()
    try {
      const { centre, decisions } = setup()
      fireEvent.pointerDown(decisions, { pointerType: 'touch' })
      act(() => vi.advanceTimersByTime(100))
      fireEvent.pointerUp(decisions, { pointerType: 'touch' })
      fireEvent.click(decisions)
      act(() => vi.advanceTimersByTime(600))
      expect(decisions).toHaveAttribute('aria-pressed', 'false')
      expect(centre).toHaveAttribute('aria-pressed', 'true')
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('KnowledgeMap view switch', () => {
  const card = (onViewChange: (view: '2d' | '3d') => void) => (
    <KnowledgeMap
      title="What Agnes knows"
      label="Knowledge map"
      nodes={NODES}
      links={[]}
      groups={GROUPS}
      view="2d"
      onViewChange={onViewChange}
    />
  )

  afterEach(() => {
    delete document.documentElement.dataset.look
    vi.restoreAllMocks()
  })

  it('is hidden where 3D cannot run', () => {
    render(card(vi.fn()))
    expect(screen.queryByRole('group', { name: 'Map view' })).toBeNull()
  })

  it('offers 3D in the new look with WebGL', () => {
    document.documentElement.dataset.look = 'next'
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      {} as unknown as ImageBitmapRenderingContext,
    )
    const onViewChange = vi.fn()
    render(card(onViewChange))
    fireEvent.click(screen.getByRole('radio', { name: '3D' }))
    expect(onViewChange).toHaveBeenCalledWith('3d')
  })
})
