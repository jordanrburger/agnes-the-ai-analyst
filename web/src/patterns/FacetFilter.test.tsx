import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import {
  ExclusiveFacetFilter,
  FacetChips,
  FacetFilter,
  menuMaxHeight,
  submenuPosition,
  useFacetMenu,
} from './FacetFilter'
import type { ExclusiveFacet, Facet, FacetSelection } from './facets'

interface Row {
  shared: string
  cat: string
}
const rows: Row[] = [
  { shared: 'Shared', cat: 'Finance' },
  { shared: 'Not shared', cat: '' },
]
const facets: Facet<Row>[] = [
  { key: 'shared', label: 'Sharing', values: (r) => [r.shared] },
  { key: 'cat', label: 'Category', values: (r) => (r.cat ? [r.cat] : []) },
  { key: 'empty', label: 'Never offered', values: () => [] },
]

// Eleven owners — one past the point where a category grows a search field.
const OWNERS = ['Ada', 'Bo', 'Cy', 'Di', 'Ed', 'Fay', 'Gus', 'Hal', 'Ivy', 'Jo', 'Kim']
const manyRows = OWNERS.map((o) => ({ shared: 'Shared', cat: o }))

function Harness({ initial = {}, data = rows }: { initial?: FacetSelection; data?: Row[] }) {
  const [sel, setSel] = useState<FacetSelection>(initial)
  const menu = useFacetMenu()
  return (
    <>
      <FacetFilter
        label="Filter data packages"
        facets={facets}
        rows={data}
        selection={sel}
        onChange={setSel}
        menu={menu}
      />
      <FacetChips facets={facets} selection={sel} onChange={setSel} onEdit={menu.openAt} />
    </>
  )
}

describe('FacetFilter', () => {
  it('keeps the menu out of the DOM until opened', () => {
    render(<Harness />)
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    expect(screen.getByRole('menu', { name: 'Filter data packages' })).toBeTruthy()
  })

  it('omits a facet with no options', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    expect(screen.queryByText('Never offered')).toBeNull()
  })

  it('selects a value, badges the button and grows one chip per facet', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Sharing/ }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Shared' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Not shared' }))
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('menu')).toBeNull()
    expect(screen.getByRole('button', { name: /^Filter/ }).textContent).toContain('2')
    expect(screen.getByText('Sharing:')).toBeTruthy()
    expect(screen.getByText('Shared, Not shared')).toBeTruthy()
  })

  it('labels the chip controls as filter_toolbar.js does', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    expect(screen.getByRole('button', { name: 'Edit filter — Sharing: Shared' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Clear Sharing filter' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Clear all' }).className).toBe('fbar-chips__clear')
  })

  it('opens the menu in single-category mode when a chip is edited', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Sharing: Shared' }))
    const menu = screen.getByRole('menu')
    expect(menu.classList.contains('fbar-menu--single')).toBe(true)
    expect(menu.getAttribute('data-single-cat')).toBe('shared')
    expect(menu.querySelector('.fbar-cat.is-single')?.getAttribute('data-cat')).toBe('shared')
    expect(menu.querySelectorAll('.fbar-cat.is-single')).toHaveLength(1)
    expect(document.activeElement).toBe(menu.querySelector('.fbar-cat.is-single input'))
  })

  it('keeps a selected value its rows no longer carry, so the chip still edits it', () => {
    render(<Harness initial={{ cat: ['Gone'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Category: Gone' }))
    const menu = screen.getByRole('menu')
    expect(menu.querySelector('.fbar-cat.is-single')?.getAttribute('data-cat')).toBe('cat')
    const stale = screen.getByRole('checkbox', { name: 'Gone' })
    fireEvent.click(stale)
    expect(screen.queryByText('Category:')).toBeNull()
  })

  it('drops single mode on close, so the Filter button opens the full menu', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Sharing: Shared' }))
    fireEvent.keyDown(document, { key: 'Escape' })
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    const menu = screen.getByRole('menu')
    expect(menu.classList.contains('fbar-menu--single')).toBe(false)
    expect(menu.hasAttribute('data-single-cat')).toBe(false)
    expect(menu.querySelector('.is-single')).toBeNull()
  })

  it('clears one facet from its chip and everything from Clear all', () => {
    render(<Harness initial={{ shared: ['Shared'], cat: ['Finance'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Clear Sharing filter' }))
    expect(screen.queryByText('Sharing:')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    expect(screen.queryByText('Category:')).toBeNull()
  })

  it('Clear in the menu empties the selection but keeps the menu open', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.getByRole('menu')).toBeTruthy()
    expect(screen.queryByText('Sharing:')).toBeNull()
  })

  it('marks the Filter button is-active while anything is applied', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    const btn = screen.getByRole('button', { name: /^Filter/ })
    expect(btn.classList.contains('is-active')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    expect(btn.classList.contains('is-active')).toBe(false)
  })

  it('gives a category of ten options no search field', () => {
    render(<Harness data={manyRows.slice(0, 10)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    expect(screen.queryByRole('searchbox', { name: 'Search Category options' })).toBeNull()
  })

  it('searches the options of a category with more than ten, never the rows', () => {
    render(<Harness data={manyRows} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    const field = screen.getByRole('searchbox', { name: 'Search Category options' })
    expect(field.className).toBe('fbar-cat__searchinput')
    expect(field.parentElement?.className).toBe('fbar-cat__search')
    fireEvent.change(field, { target: { value: ' i ' } })
    const misses = document.querySelectorAll('.fbar-menu__opt--miss')
    // Di, Ivy and Kim contain an "i"; the other eight are marked, not removed.
    expect(misses).toHaveLength(8)
    expect(document.querySelectorAll('.fbar-menu__opt')).toHaveLength(11)
    expect(screen.getByRole('status', { hidden: true }).hidden).toBe(true)
    fireEvent.change(field, { target: { value: 'zz' } })
    expect(screen.getByRole('status').textContent).toBe('No matches')
  })

  it('clears the option search on Escape before closing the menu', () => {
    render(<Harness data={manyRows} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    const field = screen.getByRole('searchbox', { name: 'Search Category options' })
    fireEvent.change(field, { target: { value: 'zz' } })
    fireEvent.keyDown(field, { key: 'Escape' })
    expect(screen.getByRole('menu')).toBeTruthy()
    expect((field as HTMLInputElement).value).toBe('')
    expect(document.querySelectorAll('.fbar-menu__opt--miss')).toHaveLength(0)
    fireEvent.keyDown(field, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('focuses the search field, not the first option, when a chip opens a long category', () => {
    render(<Harness data={manyRows} initial={{ cat: ['Ada'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Category: Ada' }))
    expect(document.activeElement).toBe(
      screen.getByRole('searchbox', { name: 'Search Category options' }),
    )
  })

  it('re-measures the CSS cap on resize rather than reading back its own clamp', () => {
    const style = document.createElement('style')
    style.textContent = '.fbar-menu { max-height: 300px; }'
    document.head.append(style)
    const rect = vi
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue({ top: 300, left: 0, right: 0, bottom: 0 } as DOMRect)
    const setHeight = (h: number) => {
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: h })
      fireEvent(window, new Event('resize'))
    }
    try {
      setHeight(500)
      render(<Harness />)
      fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
      const menu = screen.getByRole('menu')
      expect(menu.style.maxHeight).toBe('192px')
      // 252px of room is still under the 300px cap, not the earlier 192px clamp.
      setHeight(560)
      expect(menu.style.maxHeight).toBe('252px')
    } finally {
      rect.mockRestore()
      style.remove()
      setHeight(768)
    }
  })

  it('closes on Escape and on a click outside', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('menu')).toBeNull()
  })
})

describe('menuMaxHeight', () => {
  it('leaves the CSS cap when the room below is larger', () => {
    expect(menuMaxHeight(100, 1000, 600)).toBeNull()
  })

  it('clamps to the room below the button, less the edge margin', () => {
    expect(menuMaxHeight(500, 800, 480)).toBe(292)
  })

  it('never clamps below the floor', () => {
    expect(menuMaxHeight(750, 800, 480)).toBe(160)
  })
})

describe('submenuPosition', () => {
  const viewport = { w: 1000, h: 800 }
  const size = { w: 232, h: 200 }

  it('sits right of the menu, level with its row', () => {
    const pos = submenuPosition(
      { top: 100, left: 300, right: 500 },
      { top: 150, left: 300, right: 500 },
      size,
      viewport,
    )
    expect(pos).toEqual({ left: 506, top: 144 })
  })

  it('flips left when the right side cannot hold it', () => {
    const pos = submenuPosition(
      { top: 100, left: 600, right: 900 },
      { top: 150, left: 600, right: 900 },
      size,
      viewport,
    )
    expect(pos.left).toBe(600 - 6 - 232)
  })

  it('clamps to the edge when neither side fits, and pulls up from the bottom', () => {
    const pos = submenuPosition(
      { top: 0, left: 100, right: 900 },
      { top: 750, left: 100, right: 900 },
      size,
      viewport,
    )
    expect(pos).toEqual({ left: 1000 - 8 - 232, top: 800 - 8 - 200 })
  })
})

describe('ExclusiveFacetFilter', () => {
  const facet: ExclusiveFacet = {
    key: 'status',
    label: 'Status',
    options: [
      { value: 'pending', label: 'Pending' },
      { value: 'approved', label: 'Approved' },
      { value: 'rejected', label: 'Rejected' },
    ],
    defaultValue: 'pending',
  }

  function Harness({ initial = 'pending' }: { initial?: string }) {
    const [value, setValue] = useState(initial)
    return (
      <ExclusiveFacetFilter facet={facet} value={value} onChange={setValue} controls="sug-list" />
    )
  }

  it('renders one tab per option, selecting the default on load', () => {
    render(<Harness />)
    const tabs = screen.getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['Pending', 'Approved', 'Rejected'])
    expect(screen.getByRole('tab', { name: 'Pending' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tab', { name: 'Approved' })).toHaveAttribute('aria-selected', 'false')
    expect(screen.getByRole('tab', { name: 'Rejected' })).toHaveAttribute('aria-selected', 'false')
  })

  it.each([
    ['unset', ''],
    ['stale', 'archived'],
  ])('falls back to the default option when the value is %s', (_, initial) => {
    render(<Harness initial={initial} />)
    const pending = screen.getByRole('tab', { name: 'Pending' })
    expect(pending).toHaveAttribute('aria-selected', 'true')
    expect(pending).toHaveAttribute('tabIndex', '0')
  })

  it('reports the fallback to the parent, so the value matches the shown tab', () => {
    const onChange = vi.fn()
    render(<ExclusiveFacetFilter facet={facet} value="archived" onChange={onChange} />)
    expect(onChange).toHaveBeenCalledWith('pending')
  })

  it('does not report anything while the value is a valid option', () => {
    const onChange = vi.fn()
    render(<ExclusiveFacetFilter facet={facet} value="approved" onChange={onChange} />)
    expect(onChange).not.toHaveBeenCalled()
  })

  it('switches selection on click', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('tab', { name: 'Approved' }))
    expect(screen.getByRole('tab', { name: 'Approved' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tab', { name: 'Pending' })).toHaveAttribute('aria-selected', 'false')
  })

  it('cannot be cleared — clicking the already-selected option leaves it selected', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('tab', { name: 'Pending' }))
    expect(screen.getByRole('tab', { name: 'Pending' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getAllByRole('tab').some((t) => t.getAttribute('aria-selected') === 'true')).toBe(
      true,
    )
  })

  it('exposes role=tablist and one aria-controls target shared by every tab', () => {
    render(<Harness />)
    expect(screen.getByRole('tablist')).toBeInTheDocument()
    for (const tab of screen.getAllByRole('tab')) {
      expect(tab).toHaveAttribute('aria-controls', 'sug-list')
    }
  })

  it('keeps only the selected option in tab order (roving tabIndex)', () => {
    render(<Harness />)
    expect(screen.getByRole('tab', { name: 'Pending' })).toHaveAttribute('tabIndex', '0')
    expect(screen.getByRole('tab', { name: 'Approved' })).toHaveAttribute('tabIndex', '-1')
    expect(screen.getByRole('tab', { name: 'Rejected' })).toHaveAttribute('tabIndex', '-1')
  })

  it('moves and selects the next option on ArrowRight, wrapping past the end', () => {
    render(<Harness initial="rejected" />)
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Rejected' }), { key: 'ArrowRight' })
    expect(screen.getByRole('tab', { name: 'Pending' })).toHaveAttribute('aria-selected', 'true')
  })

  it('moves and selects the previous option on ArrowLeft, wrapping before the start', () => {
    render(<Harness initial="pending" />)
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Pending' }), { key: 'ArrowLeft' })
    expect(screen.getByRole('tab', { name: 'Rejected' })).toHaveAttribute('aria-selected', 'true')
  })

  it('Home selects the first option and End selects the last', () => {
    render(<Harness initial="approved" />)
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Approved' }), { key: 'End' })
    expect(screen.getByRole('tab', { name: 'Rejected' })).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(screen.getByRole('tab', { name: 'Rejected' }), { key: 'Home' })
    expect(screen.getByRole('tab', { name: 'Pending' })).toHaveAttribute('aria-selected', 'true')
  })
})
