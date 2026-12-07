import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import {
  ExclusiveFacetFilter,
  FacetChips,
  FacetFilter,
  FacetToggle,
  FilterTabs,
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
  it('names the trigger by how many filters apply, never by a zero', () => {
    const { unmount } = render(<Harness />)
    expect(screen.queryByRole('button', { name: /\d/ })).toBeNull()
    unmount()
    render(<Harness initial={{ shared: ['Shared'], cat: ['Finance'] }} />)
    expect(screen.getByRole('button', { name: /\b2\b/ })).toBeTruthy()
  })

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
    expect(screen.getByRole('button', { name: 'Clear all' })).toHaveClass('fbar-chips__clear')
  })

  it('opens the menu in single-category mode when a chip is edited', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Sharing: Shared' }))
    const menu = screen.getByRole('menu')
    expect(menu.classList.contains('fbar-menu--single')).toBe(true)
    expect(menu.getAttribute('data-single-cat')).toBe('shared')
    expect(menu.querySelector('.fbar-cat.is-single')?.getAttribute('data-cat')).toBe('shared')
    expect(menu.querySelectorAll('.fbar-cat.is-single')).toHaveLength(1)
    expect(document.activeElement).toBe(menu.querySelector('.fbar-cat.is-single [role=checkbox]'))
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

  it('list-quick-filter: gives a category of six options no search field', () => {
    render(<Harness data={manyRows.slice(0, 6)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    expect(screen.queryByRole('searchbox', { name: 'Search Category options' })).toBeNull()
  })

  it('list-quick-filter: gives a category of seven options a search field', () => {
    render(<Harness data={manyRows.slice(0, 7)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    expect(screen.getByRole('searchbox', { name: 'Search Category options' })).toBeTruthy()
  })

  it('list-quick-filter: matches options ignoring accents and requiring every word', () => {
    const accented = [...manyRows.slice(0, 6), { shared: 'Shared', cat: 'Zoë Novák' }]
    render(<Harness data={accented} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    const field = screen.getByRole('searchbox', { name: 'Search Category options' })
    fireEvent.change(field, { target: { value: 'novak zoe' } })
    expect(document.querySelectorAll('.fbar-menu__opt--miss')).toHaveLength(6)
    fireEvent.change(field, { target: { value: 'novak ada' } })
    expect(document.querySelectorAll('.fbar-menu__opt--miss')).toHaveLength(7)
  })

  it('searches the options of a category with more than six, never the rows', () => {
    render(<Harness data={manyRows} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    const field = screen.getByRole('searchbox', { name: 'Search Category options' })
    expect(field.closest('.fbar-cat__search')).not.toBeNull()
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

describe('FacetFilter — icon trigger', () => {
  function IconHarness({ initial = {} }: { initial?: FacetSelection }) {
    const [sel, setSel] = useState<FacetSelection>(initial)
    return (
      <FacetFilter
        label="Filter the Inbox"
        facets={facets}
        rows={rows}
        selection={sel}
        onChange={setSel}
        trigger="icon"
      />
    )
  }

  it('is an icon named Filter that opens the same menu', () => {
    render(<IconHarness />)
    const button = screen.getByRole('button', { name: 'Filter' })
    expect(button.textContent).toBe('')
    fireEvent.click(button)
    expect(screen.getByRole('menu', { name: 'Filter the Inbox' })).toBeTruthy()
  })

  it('says how many filters are applied', () => {
    render(<IconHarness initial={{ shared: ['Shared'] }} />)
    const button = screen.getByRole('button', { name: 'Filter, 1 applied' })
    expect(button.className).toContain('is-active')
  })
})

describe('FacetFilter — one facet', () => {
  function OneFacet({ trigger }: { trigger: 'filter' | 'icon' | 'add' }) {
    const [sel, setSel] = useState<FacetSelection>({})
    return (
      <FacetFilter
        label="Filter data packages"
        facets={[facets[0]!]}
        rows={rows}
        selection={sel}
        onChange={setSel}
        trigger={trigger}
      />
    )
  }

  it.each(['filter', 'icon', 'add'] as const)(
    "the %s trigger opens that facet's options directly, with no category step",
    (trigger) => {
      render(<OneFacet trigger={trigger} />)
      const button = screen.getByRole('button', {
        name: trigger === 'filter' ? /Filter/ : /Filter|Add filter/,
      })
      fireEvent.click(button)
      expect(screen.getByRole('menu', { name: 'Filter data packages' }).className).toContain(
        'fbar-menu--single',
      )
      expect(screen.getByText('Not shared')).toBeTruthy()
      fireEvent.click(button)
      expect(screen.queryByRole('menu')).toBeNull()
    },
  )
})

describe('FacetFilter — add trigger', () => {
  function AddHarness({ initial = {} }: { initial?: FacetSelection }) {
    const [sel, setSel] = useState<FacetSelection>(initial)
    const menu = useFacetMenu()
    return (
      <>
        <FacetChips
          facets={facets}
          selection={sel}
          onChange={setSel}
          onEdit={menu.openAt}
          clearAll={false}
        />
        <FacetFilter
          label="Filter data packages"
          facets={facets}
          rows={rows}
          selection={sel}
          onChange={setSel}
          menu={menu}
          trigger="add"
        />
      </>
    )
  }

  it('reads "Add filter" with nothing applied and opens the same menu', () => {
    render(<AddHarness />)
    const add = screen.getByRole('button', { name: 'Add filter' })
    expect(add.textContent).toContain('Add filter')
    fireEvent.click(add)
    expect(screen.getByRole('menu', { name: 'Filter data packages' })).toBeTruthy()
  })

  it('shrinks to an icon with no count once a filter is applied', () => {
    render(<AddHarness initial={{ shared: ['Shared'] }} />)
    const add = screen.getByRole('button', { name: 'Add filter' })
    expect(add.textContent).toBe('')
    expect(screen.queryByRole('button', { name: 'Filter' })).toBeNull()
  })

  it('leaves Clear all out when the chips ask for it', () => {
    render(<AddHarness initial={{ shared: ['Shared'] }} />)
    expect(screen.queryByRole('button', { name: 'Clear all' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Clear Sharing filter/ }))
    expect(screen.queryByRole('button', { name: /Edit filter/ })).toBeNull()
  })
})

describe('FacetFilter — fixed vocabulary and single choice', () => {
  type Doc = { state: string; age: string[] }
  const docs: Doc[] = [
    { state: 'Draft', age: ['Today', 'This week'] },
    { state: 'Draft', age: ['This week'] },
  ]
  const fixed: Facet<Doc>[] = [
    { key: 'state', label: 'Status', values: (d) => [d.state], options: ['Draft', 'Final'] },
    {
      key: 'age',
      label: 'Edited',
      values: (d) => d.age,
      options: ['Today', 'This week', 'Older'],
      single: true,
    },
  ]
  function FixedHarness({ onChange }: { onChange?: (next: FacetSelection) => void }) {
    const [sel, setSel] = useState<FacetSelection>({})
    return (
      <FacetFilter
        label="Filter docs"
        facets={fixed}
        rows={docs}
        selection={sel}
        onChange={(next) => {
          setSel(next)
          onChange?.(next)
        }}
        counts
      />
    )
  }

  it('offers every fixed value, a zero one muted but still pickable', () => {
    const changes: FacetSelection[] = []
    render(<FixedHarness onChange={(next) => changes.push(next)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Status/ }))
    const final = screen.getByRole('checkbox', { name: /Final/ })
    expect(final.closest('label')?.className).toContain('fbar-menu__opt--empty')
    fireEvent.click(final)
    expect(changes.at(-1)).toEqual({ state: ['Final'] })
  })

  it('keeps one value of a single-choice facet and clears it on a second click', () => {
    const changes: FacetSelection[] = []
    render(<FixedHarness onChange={(next) => changes.push(next)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Edited/ }))
    expect(screen.getAllByRole('radio')).toHaveLength(3)
    fireEvent.click(screen.getByRole('radio', { name: /Today/ }))
    fireEvent.click(screen.getByRole('radio', { name: /This week/ }))
    expect(changes.at(-1)).toEqual({ age: ['This week'] })
    fireEvent.click(screen.getByRole('radio', { name: /This week/ }))
    expect(changes.at(-1)).toEqual({})
  })

  it('reaches a single-choice facet by keyboard without picking, then picks with the arrows', async () => {
    const user = userEvent.setup()
    const changes: FacetSelection[] = []
    render(<FixedHarness onChange={(next) => changes.push(next)} />)
    await user.click(screen.getByRole('button', { name: 'Filter' }))
    await user.keyboard('{ArrowDown}{ArrowRight}')
    const [first, second] = screen.getAllByRole('radio')
    expect(document.activeElement).toBe(first)
    expect(changes).toEqual([])
    await user.keyboard('{ArrowDown>}')
    await waitFor(() => expect(document.activeElement).toBe(second))
    await user.keyboard('{/ArrowDown}')
    expect(changes.at(-1)).toEqual({ age: ['This week'] })
    await user.keyboard('{ArrowLeft}')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /^Edited/ }))
  })

  it('keeps the picked value when the arrows land on its radio', async () => {
    const user = userEvent.setup()
    const changes: FacetSelection[] = []
    render(<FixedHarness onChange={(next) => changes.push(next)} />)
    await user.click(screen.getByRole('button', { name: 'Filter' }))
    await user.click(screen.getByRole('button', { name: /^Edited/ }))
    await user.click(screen.getByRole('radio', { name: /Today/ }))
    await user.keyboard('{ArrowLeft}{ArrowRight}')
    const today = screen.getByRole('radio', { name: /Today/ })
    expect(document.activeElement).not.toBe(today)
    const from = document.activeElement
    await user.keyboard('{ArrowUp>}')
    await waitFor(() => expect(document.activeElement).not.toBe(from))
    await user.keyboard('{/ArrowUp}')
    expect(document.activeElement).toBe(today)
    expect(changes).toEqual([{ age: ['Today'] }])
  })
})

describe('FacetFilter — counts from the server', () => {
  type Event = { user: string }
  const page: Event[] = [{ user: 'ada' }]
  const served: Facet<Event>[] = [
    {
      key: 'user',
      label: 'User',
      values: (e) => [e.user],
      counts: { ada: 120, bo: 4, cy: 0 },
    },
  ]

  it('offers every value the server knows, not only the loaded page, and hides a zero', () => {
    render(
      <FacetFilter
        label="Filter events"
        facets={served}
        rows={page}
        selection={{}}
        onChange={() => {}}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    expect(screen.getByRole('checkbox', { name: /ada/ })).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: /bo/ })).toBeTruthy()
    expect(screen.queryByRole('checkbox', { name: /cy/ })).toBeNull()
  })
})

describe('FacetFilter — on/off row', () => {
  const parked: Facet<Row> = {
    key: 'parked',
    label: 'Parked',
    description: 'What parked means',
    values: () => [],
    options: ['parked'],
    counts: { parked: 2 },
    toggle: true,
  }

  it('names the row by its label, describes it and applies its one value', () => {
    const onChange = vi.fn()
    render(
      <FacetFilter
        label="Filter reports"
        facets={[parked]}
        rows={rows}
        selection={{}}
        onChange={onChange}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    const box = screen.getByRole('checkbox', { name: parked.label })
    expect(box).toHaveAccessibleDescription(parked.description!)
    fireEvent.click(box)
    expect(onChange).toHaveBeenCalledWith({ parked: ['parked'] })
  })

  function Menu({ order }: { order: Facet<Row>[] }) {
    const [sel, setSel] = useState<FacetSelection>({})
    return (
      <FacetFilter
        label="Filter reports"
        facets={order}
        rows={rows}
        selection={sel}
        onChange={setSel}
      />
    )
  }

  it('is a stop for the arrow keys in its place, and ArrowRight opens nothing on it', async () => {
    const user = userEvent.setup()
    render(<Menu order={[facets[0]!, parked, facets[1]!]} />)
    await user.click(screen.getByRole('button', { name: 'Filter' }))
    const sharing = screen.getByRole('button', { name: /^Sharing/ })
    const box = screen.getByRole('checkbox', { name: parked.label })
    const category = screen.getByRole('button', { name: /^Category/ })
    await user.keyboard('{ArrowDown}')
    expect(box).toHaveFocus()
    await user.keyboard('{ArrowRight}')
    expect(box).toHaveFocus()
    expect(sharing).toHaveAttribute('aria-expanded', 'false')
    expect(category).toHaveAttribute('aria-expanded', 'false')
    await user.keyboard('{ArrowDown}')
    expect(category).toHaveFocus()
    await user.keyboard('{ArrowUp}{ArrowUp}{ArrowUp}')
    expect(category).toHaveFocus()
  })

  it('takes focus first when it is the first row, and Space and Enter both switch it', async () => {
    const user = userEvent.setup()
    render(<Menu order={[parked, ...facets]} />)
    await user.click(screen.getByRole('button', { name: 'Filter' }))
    const box = screen.getByRole('checkbox', { name: parked.label })
    expect(box).toHaveFocus()
    await user.keyboard(' ')
    expect(box).toBeChecked()
    await user.keyboard('{Enter}')
    expect(box).not.toBeChecked()
    expect(box).toHaveFocus()
    expect(screen.getByRole('menu')).toBeInTheDocument()
  })

  it('takes focus when its chip reopens it, so Space clears it', () => {
    const onChange = vi.fn()
    function Reopen() {
      const menu = useFacetMenu()
      const all = [...facets, parked]
      const selection = { parked: ['parked'] }
      return (
        <>
          <FacetFilter
            label="Filter reports"
            facets={all}
            rows={rows}
            selection={selection}
            onChange={onChange}
            menu={menu}
          />
          <FacetChips facets={all} selection={selection} onChange={onChange} onEdit={menu.openAt} />
        </>
      )
    }
    render(<Reopen />)
    fireEvent.click(screen.getByRole('button', { name: /Edit filter/ }))
    const box = screen.getByRole('checkbox', { name: parked.label })
    expect(box).toHaveFocus()
    fireEvent.click(box)
    expect(onChange).toHaveBeenCalledWith({})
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

  it('renders one radio per option, selecting the default on load', () => {
    render(<Harness />)
    const radios = screen.getAllByRole('radio')
    expect(radios.map((t) => t.textContent)).toEqual(['Pending', 'Approved', 'Rejected'])
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('radio', { name: 'Approved' })).toHaveAttribute('aria-checked', 'false')
    expect(screen.getByRole('radio', { name: 'Rejected' })).toHaveAttribute('aria-checked', 'false')
  })

  it.each([
    ['unset', ''],
    ['stale', 'archived'],
  ])('falls back to the default option when the value is %s', (_, initial) => {
    render(<Harness initial={initial} />)
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
  })

  it('reports the fallback to the parent, so the value matches the shown option', () => {
    const onChange = vi.fn()
    render(<ExclusiveFacetFilter facet={facet} value="archived" onChange={onChange} />)
    expect(onChange).toHaveBeenCalledWith('pending')
  })

  it('does not report anything while the value is a valid option', () => {
    const onChange = vi.fn()
    render(<ExclusiveFacetFilter facet={facet} value="approved" onChange={onChange} />)
    expect(onChange).not.toHaveBeenCalled()
  })

  it('switches selection on click', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('radio', { name: 'Approved' }))
    expect(screen.getByRole('radio', { name: 'Approved' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'false')
  })

  it('cannot be cleared — clicking the already-selected option leaves it selected', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('radio', { name: 'Pending' }))
    expect(screen.getByRole('radio', { name: 'Pending' })).toHaveAttribute('aria-checked', 'true')
  })

  it('exposes one aria-controls target shared by every option', () => {
    render(<Harness />)
    for (const radio of screen.getAllByRole('radio')) {
      expect(radio).toHaveAttribute('aria-controls', 'sug-list')
    }
  })

  it('shows the count on an option when given', () => {
    const withCounts: ExclusiveFacet = {
      ...facet,
      options: [
        { value: 'pending', label: 'Pending', count: 3 },
        { value: 'approved', label: 'Approved' },
        { value: 'rejected', label: 'Rejected' },
      ],
    }
    render(<ExclusiveFacetFilter facet={withCounts} value="pending" onChange={vi.fn()} />)
    expect(screen.getByRole('radio', { name: 'Pending3' })).toBeInTheDocument()
  })

  it('disables an option and refuses the click', async () => {
    const disabledFacet: ExclusiveFacet = {
      ...facet,
      options: [
        { value: 'pending', label: 'Pending' },
        { value: 'approved', label: 'Approved', disabled: true },
        { value: 'rejected', label: 'Rejected' },
      ],
    }
    const onChange = vi.fn()
    const user = userEvent.setup()
    render(<ExclusiveFacetFilter facet={disabledFacet} value="pending" onChange={onChange} />)
    const approved = screen.getByRole('radio', { name: 'Approved' })
    expect(approved).toBeDisabled()
    await user.click(approved)
    expect(onChange).not.toHaveBeenCalled()
  })
})

describe('ExclusiveFacetFilter — cards variant', () => {
  const facet: ExclusiveFacet = {
    key: 'status',
    label: 'Token counts',
    options: [
      { value: 'all', label: 'Total', count: 7 },
      { value: 'active', label: 'Active', count: 5, tone: 'success' },
      { value: 'expired', label: 'Expired', count: 0, disabled: true },
    ],
    defaultValue: 'all',
  }

  function Harness({ initial = 'all' }: { initial?: string }) {
    const [value, setValue] = useState(initial)
    return <ExclusiveFacetFilter facet={facet} value={value} onChange={setValue} variant="cards" />
  }

  it('renders each option as a tile with its count', () => {
    render(<Harness />)
    expect(screen.getByRole('radio', { name: '7 Total' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: '5 Active' })).toBeInTheDocument()
  })

  it('disables an empty option', () => {
    render(<Harness />)
    expect(screen.getByRole('radio', { name: '0 Expired' })).toBeDisabled()
  })

  it('selects the clicked card', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('radio', { name: '5 Active' }))
    expect(screen.getByRole('radio', { name: '5 Active' })).toHaveAttribute('aria-checked', 'true')
  })

  it('returns to defaultValue on a second click of the active card', async () => {
    const user = userEvent.setup()
    render(<Harness initial="active" />)
    await user.click(screen.getByRole('radio', { name: '5 Active' }))
    expect(screen.getByRole('radio', { name: '7 Total' })).toHaveAttribute('aria-checked', 'true')
  })
})

describe('ExclusiveFacetFilter — an option whose value is empty', () => {
  const facet: ExclusiveFacet = {
    key: 'status',
    label: 'Status',
    options: [
      { value: '', label: 'All' },
      { value: 'approved', label: 'Approved' },
    ],
    defaultValue: '',
  }

  function Harness({ variant }: { variant: 'segmented' | 'cards' }) {
    const [value, setValue] = useState('')
    return (
      <>
        <ExclusiveFacetFilter facet={facet} value={value} onChange={setValue} variant={variant} />
        <output data-testid="value">{JSON.stringify(value)}</output>
      </>
    )
  }

  it.each(['segmented', 'cards'] as const)(
    '%s: selects All on load and returns to it',
    async (variant) => {
      const user = userEvent.setup()
      render(<Harness variant={variant} />)
      const all = screen.getByRole('radio', { name: 'All' })
      const approved = screen.getByRole('radio', { name: 'Approved' })
      expect(all).toHaveAttribute('aria-checked', 'true')
      await user.click(approved)
      expect(screen.getByTestId('value')).toHaveTextContent('"approved"')
      await user.click(all)
      expect(all).toHaveAttribute('aria-checked', 'true')
      expect(screen.getByTestId('value')).toHaveTextContent('""')
    },
  )
})

it('keeps every option distinct whatever string its value is', async () => {
  const user = userEvent.setup()
  const facet: ExclusiveFacet = {
    key: 'k',
    label: 'K',
    options: [
      { value: '', label: 'All' },
      { value: '\u0000empty', label: 'Other' },
      { value: '0', label: 'Zero' },
    ],
    defaultValue: '',
  }
  function Harness() {
    const [value, setValue] = useState('')
    return (
      <>
        <ExclusiveFacetFilter facet={facet} value={value} onChange={setValue} />
        <output data-testid="value">{JSON.stringify(value)}</output>
      </>
    )
  }
  render(<Harness />)
  const checked = () =>
    screen
      .getAllByRole('radio')
      .filter((r) => r.getAttribute('aria-checked') === 'true')
      .map((r) => r.textContent)
  await user.click(screen.getByRole('radio', { name: 'Other' }))
  expect(screen.getByTestId('value')).toHaveTextContent(JSON.stringify('\u0000empty'))
  expect(checked()).toEqual(['Other'])
  await user.click(screen.getByRole('radio', { name: 'Zero' }))
  expect(screen.getByTestId('value')).toHaveTextContent('"0"')
  expect(checked()).toEqual(['Zero'])
})

describe('ExclusiveFacetFilter — keyboard', () => {
  const facet: ExclusiveFacet = {
    key: 'status',
    label: 'Status',
    options: [
      { value: 'open', label: 'Open' },
      { value: 'resolved', label: 'Resolved' },
      { value: 'all', label: 'All' },
    ],
    defaultValue: 'open',
  }
  function Harness({ variant }: { variant?: 'segmented' | 'cards' }) {
    const [value, setValue] = useState('open')
    return (
      <>
        <ExclusiveFacetFilter facet={facet} value={value} onChange={setValue} variant={variant} />
        <output data-testid="value">{value}</output>
      </>
    )
  }

  it('segmented: arrow keys select the option they move to, wrapping at the ends', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.tab()
    expect(screen.getByRole('radio', { name: 'Open' })).toHaveFocus()
    await user.keyboard('{ArrowRight}')
    expect(screen.getByTestId('value')).toHaveTextContent('resolved')
    expect(screen.getByRole('radio', { name: 'Resolved' })).toHaveAttribute('aria-checked', 'true')
    await user.keyboard('{ArrowLeft}{ArrowLeft}')
    expect(screen.getByTestId('value')).toHaveTextContent('all')
  })

  it('cards: arrow keys only move focus', async () => {
    const user = userEvent.setup()
    render(<Harness variant="cards" />)
    await user.tab()
    await user.keyboard('{ArrowRight}')
    expect(screen.getByTestId('value')).toHaveTextContent('open')
  })
})

describe('FacetFilter options', () => {
  it('shows how many rows carry each option when asked, in the facet order', () => {
    const ordered: Facet<Row>[] = [
      {
        key: 'shared',
        label: 'Sharing',
        values: (r) => [r.shared],
        order: ['Shared', 'Not shared'],
      },
    ]
    render(
      <FacetFilter
        label="Filter"
        facets={ordered}
        rows={[...rows, { shared: 'Shared', cat: '' }]}
        selection={{}}
        onChange={() => undefined}
        counts
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    const labels = screen.getAllByRole('checkbox').map((c) => c.closest('label')?.textContent)
    expect(labels).toEqual(['Shared2', 'Not shared1'])
  })

  it('counts each option under the other filters and drops the ones that cannot match', () => {
    render(
      <FacetFilter
        label="Filter"
        facets={facets}
        rows={[
          { shared: 'Shared', cat: 'Finance' },
          { shared: 'Not shared', cat: 'Finance' },
          { shared: 'Not shared', cat: 'Sales' },
        ]}
        selection={{ shared: ['Shared'] }}
        onChange={() => undefined}
        counts
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    const labels = screen.getAllByRole('checkbox').map((c) => c.closest('label')?.textContent)
    expect(labels).toEqual(['Finance1'])
  })

  it('shows a value by its display text in the menu and the chip, and keeps the id selected', () => {
    const names: Record<string, string> = { u1: 'Ada Lovelace', u2: 'Bo Diddley' }
    const byUser: Facet<{ user: string }>[] = [
      { key: 'user', label: 'User', values: (r) => [r.user], display: (v) => names[v] ?? v },
    ]
    const onChange = vi.fn()
    render(
      <>
        <FacetFilter
          label="Filter"
          facets={byUser}
          rows={[{ user: 'u2' }, { user: 'u1' }]}
          selection={{}}
          onChange={onChange}
        />
        <FacetChips facets={byUser} selection={{ user: ['u1'] }} onChange={() => undefined} />
      </>,
    )
    expect(screen.getByRole('button', { name: /Edit filter — User: Ada Lovelace/ })).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    const labels = screen.getAllByRole('checkbox').map((c) => c.closest('label')?.textContent)
    expect(labels).toEqual(['Ada Lovelace', 'Bo Diddley'])
    fireEvent.click(screen.getByRole('checkbox', { name: 'Bo Diddley' }))
    expect(onChange).toHaveBeenCalledWith({ user: ['u2'] })
  })

  it.each([false, true])('displays duplicate labels with valueInTitle=%s', async (valueInTitle) => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const byUser: Facet<{ user: string }>[] = [
      {
        key: 'user',
        label: 'User',
        values: (r) => [r.user],
        display: () => 'Alex Smith',
        single: valueInTitle,
        valueInTitle,
      },
    ]
    render(
      <>
        <FacetFilter
          label="Filter"
          facets={byUser}
          rows={[{ user: 'u1' }, { user: 'u2' }]}
          selection={{}}
          onChange={onChange}
        />
        <FacetChips facets={byUser} selection={{ user: ['u1', 'u2'] }} onChange={() => undefined} />
      </>,
    )
    const labels = valueInTitle
      ? ['Alex Smith', 'Alex Smith']
      : ['Alex Smith (u1)', 'Alex Smith (u2)']
    const chip = screen.getByRole('button', { name: 'Edit filter — User: ' + labels.join(', ') })
    expect(chip).toBeVisible()
    if (valueInTitle) expect(chip).toHaveAttribute('title', 'User: Alex Smith, Alex Smith (u1, u2)')
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    const options = screen.getAllByRole(valueInTitle ? 'radio' : 'checkbox')
    if (valueInTitle) {
      expect(screen.getByTitle('u1')).toHaveTextContent('Alex Smith')
      expect(screen.getByTitle('u2')).toHaveTextContent('Alex Smith')
      expect(options[0]).toHaveAttribute('aria-description', 'u1')
      expect(options[1]).toHaveAttribute('aria-description', 'u2')
      const search = screen.getByRole('searchbox', { name: 'Search User options' })
      await user.type(search, 'u2')
      expect(screen.getByTitle('u1').closest('.fbar-menu__opt')).toHaveClass('fbar-menu__opt--miss')
      expect(screen.getByTitle('u2').closest('.fbar-menu__opt')).not.toHaveClass(
        'fbar-menu__opt--miss',
      )
      await user.click(screen.getByTitle('u2'))
      expect(onChange).toHaveBeenCalledWith({ user: ['u2'] })
    } else {
      expect(options.map((c) => c.closest('label')?.textContent)).toEqual(labels)
    }
  })

  it('moves focus into the menu when it opens and back to Filter when Escape closes it', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Filter' }))
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /^Sharing/ }))
    await user.keyboard('{Escape}')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Filter' }))
  })
})

describe('FacetFilter pointer and keys', () => {
  it('opens a category on mouse hover, and a click right after keeps it open', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    const sharing = screen.getByRole('button', { name: /^Sharing/ })
    fireEvent.pointerEnter(sharing.closest('.fbar-cat') as Element, { pointerType: 'mouse' })
    expect(sharing).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(sharing)
    expect(sharing).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(sharing)
    expect(sharing).toHaveAttribute('aria-expanded', 'false')
  })

  it('moves between categories with the arrow keys and into the options with ArrowRight', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Filter' }))
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /^Sharing/ }))
    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /^Category/ }))
    await user.keyboard('{ArrowUp}{ArrowRight}')
    expect(document.activeElement).toBe(screen.getByRole('checkbox', { name: 'Not shared' }))
    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).toBe(screen.getByRole('checkbox', { name: 'Shared' }))
    await user.keyboard('{ArrowLeft}')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: /^Sharing/ }))
  })
})

describe('FacetFilter search field keys', () => {
  it('leaves the arrow keys to the caret inside a category search, and ArrowDown reaches the options', async () => {
    const user = userEvent.setup()
    render(<Harness data={manyRows} />)
    await user.click(screen.getByRole('button', { name: 'Filter' }))
    await user.click(screen.getByRole('button', { name: /^Category/ }))
    const field = screen.getByRole('searchbox', { name: 'Search Category options' })
    await user.click(field)
    await user.type(field, 'a{ArrowLeft}{ArrowLeft}')
    expect(screen.getByRole('menu')).toBeInTheDocument()
    expect(document.activeElement).toBe(field)
    await user.keyboard('{ArrowDown}')
    expect(document.activeElement).toBe(screen.getAllByRole('checkbox')[0])
  })
})

describe('FacetToggle', () => {
  it('reports its pressed state and flips it', () => {
    const onChange = vi.fn()
    render(<FacetToggle label="Live data" pressed={false} onChange={onChange} count={3} />)
    const toggle = screen.getByRole('button', { name: 'Live data 3' })
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(toggle)
    expect(onChange).toHaveBeenCalledWith(true)
  })
})

describe('FilterTabs', () => {
  function Tabs() {
    const [value, setValue] = useState('all')
    return (
      <FilterTabs
        label="Status"
        value={value}
        onChange={setValue}
        tabs={[
          { value: 'all', label: 'All', count: 3 },
          { value: 'final', label: 'Final', count: 1 },
        ]}
      />
    )
  }

  it('is one tab stop whose arrow keys move and select', async () => {
    const user = userEvent.setup()
    render(<Tabs />)
    const all = screen.getByRole('radio', { name: 'All 3' })
    expect(all).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByRole('radio', { name: 'Final 1' })).toHaveAttribute('tabindex', '-1')
    all.focus()
    await user.keyboard('{ArrowRight}')
    const final = screen.getByRole('radio', { name: 'Final 1' })
    expect(final).toHaveAttribute('aria-checked', 'true')
    expect(document.activeElement).toBe(final)
  })
})
