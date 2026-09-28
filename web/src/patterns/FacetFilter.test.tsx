import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { FacetChips, FacetFilter, submenuPosition, useFacetMenu } from './FacetFilter'
import type { Facet, FacetSelection } from './facets'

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

function Harness({ initial = {} }: { initial?: FacetSelection }) {
  const [sel, setSel] = useState<FacetSelection>(initial)
  const menu = useFacetMenu()
  return (
    <>
      <FacetFilter
        label="Filter data packages"
        facets={facets}
        rows={rows}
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
