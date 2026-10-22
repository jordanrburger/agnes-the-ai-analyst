import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState, type ReactElement } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { FacetSelection } from './facets'
import { ConfirmAction } from './ConfirmAction'
import { IndexPage } from './IndexPage'
import { PageHeader } from './PageHeader'
import { PaneHostContext } from './PaneHost'
import { SectionTabs } from './SectionTabs'
import type { QueryLike } from './IndexPage'

interface Row {
  id: string
  name: string
}

const ROWS: Row[] = [
  { id: '1', name: 'alpha' },
  { id: '2', name: 'beta' },
]

const COLUMNS = [{ id: 'name', header: 'Name', cell: (r: Row) => r.name }]

const MESSAGES = {
  loading: 'Loading rows…',
  empty: 'No rows yet',
  nothingFound: 'No matches',
  failed: 'Failed to load',
}

function baseProps(query: QueryLike<Row[]>) {
  return {
    header: { title: 'Rows' },
    query,
    body: { columns: COLUMNS, rowKey: (r: Row) => r.id, messages: MESSAGES },
  }
}

describe('IndexPage — state derivation', () => {
  it('renders only the loading message while the query is pending', () => {
    render(<IndexPage {...baseProps({ isPending: true, isError: false })} />)
    expect(screen.getByText('Loading rows…')).toBeInTheDocument()
    expect(screen.queryByText('No rows yet')).not.toBeInTheDocument()
    expect(screen.queryByText('alpha')).not.toBeInTheDocument()
  })

  it('renders only the failed message when the query errors', () => {
    render(<IndexPage {...baseProps({ isPending: false, isError: true })} />)
    expect(screen.getByText('Failed to load')).toBeInTheDocument()
    expect(screen.queryByText('Loading rows…')).not.toBeInTheDocument()
    expect(screen.queryByText('No rows yet')).not.toBeInTheDocument()
  })

  it('renders only the empty message when the query returns no rows', () => {
    render(<IndexPage {...baseProps({ isPending: false, isError: false, data: [] })} />)
    expect(screen.getByText('No rows yet')).toBeInTheDocument()
    expect(screen.queryByText('Loading rows…')).not.toBeInTheDocument()
    expect(screen.queryByText('Failed to load')).not.toBeInTheDocument()
  })

  it('renders only the ready rows once data is present and there is no search', () => {
    render(<IndexPage {...baseProps({ isPending: false, isError: false, data: ROWS })} />)
    expect(screen.getByText('alpha')).toBeInTheDocument()
    expect(screen.getByText('beta')).toBeInTheDocument()
    expect(screen.queryByText('No rows yet')).not.toBeInTheDocument()
    expect(screen.queryByText('No matches')).not.toBeInTheDocument()
  })

  it('renders only the nothing-found message when a search term matches no row', () => {
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        search={{
          label: 'Filter',
          value: 'zzz',
          onChange: () => {},
          searchText: (row: Row) => row.name,
        }}
      />,
    )
    expect(screen.getByText('No matches')).toBeInTheDocument()
    expect(screen.queryByText('alpha')).not.toBeInTheDocument()
    expect(screen.queryByText('No rows yet')).not.toBeInTheDocument()
  })
})

describe('IndexPage — search', () => {
  it('list-quick-filter: filters rows through the supplied searchText', () => {
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        search={{
          label: 'Filter',
          value: 'alp',
          onChange: () => {},
          searchText: (row: Row) => row.name,
        }}
      />,
    )
    expect(screen.getByText('alpha')).toBeInTheDocument()
    expect(screen.queryByText('beta')).not.toBeInTheDocument()
  })

  it('list-quick-filter: ignores case and accents and requires every word', () => {
    const rows: Row[] = [
      { id: '1', name: 'Skupina sdílených dat' },
      { id: '2', name: 'Skupina soukromých dat' },
    ]
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: rows })}
        search={{
          label: 'Filter',
          value: ' SDILENYCH  skupina ',
          onChange: () => {},
          searchText: (row: Row) => row.name,
        }}
      />,
    )
    expect(screen.getByText('Skupina sdílených dat')).toBeInTheDocument()
    expect(screen.queryByText('Skupina soukromých dat')).not.toBeInTheDocument()
  })

  it('list-quick-filter: searches every field a row names', () => {
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        search={{
          label: 'Filter',
          value: 'alpha 1',
          onChange: () => {},
          searchText: (row: Row) => [row.name, row.id],
        }}
      />,
    )
    expect(screen.getByText('alpha')).toBeInTheDocument()
    expect(screen.queryByText('beta')).not.toBeInTheDocument()
  })

  it('list-quick-filter: shows every row again once the term is cleared', () => {
    function Harness() {
      const [value, setValue] = useState('zzz')
      return (
        <IndexPage
          {...baseProps({ isPending: false, isError: false, data: ROWS })}
          search={{ label: 'Filter', value, onChange: setValue, searchText: (r: Row) => r.name }}
        />
      )
    }
    render(<Harness />)
    const state = screen.getByText('No matches').closest('[data-state-kind]') as HTMLElement
    fireEvent.click(within(state).getByRole('button', { name: 'Clear search' }))
    expect(screen.getByText('alpha')).toBeInTheDocument()
    expect(screen.getByText('beta')).toBeInTheDocument()
  })

  it('list-quick-filter: leaves a server-searched collection to the query', () => {
    render(
      <IndexPage
        header={{ title: 'Rows' }}
        query={{ isPending: false, isError: false, data: ROWS }}
        body={{ columns: COLUMNS, rowKey: (r) => r.id, messages: MESSAGES }}
        search={{ label: 'Filter', value: 'zzz', onChange: () => {}, server: true as const }}
      />,
    )
    expect(screen.getByText('alpha')).toBeInTheDocument()
    expect(screen.getByText('beta')).toBeInTheDocument()
    expect(screen.queryByText('No matches')).not.toBeInTheDocument()
  })

  it('calls onChange as the search field is typed into', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        search={{ label: 'Filter', value: '', onChange, searchText: (row: Row) => row.name }}
      />,
    )
    await user.type(screen.getByRole('searchbox', { name: 'Filter' }), 'a')
    expect(onChange).toHaveBeenCalledWith('a')
  })
})

describe('IndexPage — primary action', () => {
  it('renders a button when the primary action carries onClick', async () => {
    const user = userEvent.setup()
    const onClick = vi.fn()
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        primaryAction={{ label: 'New row', onClick }}
      />,
    )
    await user.click(screen.getByRole('button', { name: 'New row' }))
    expect(onClick).toHaveBeenCalledTimes(1)
  })

  it('renders a link when the primary action carries href', () => {
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        primaryAction={{ label: 'New row', href: '/admin/rows/new' }}
      />,
    )
    const link = screen.getByRole('link', { name: 'New row' })
    expect(link).toHaveAttribute('href', '/admin/rows/new')
  })

  it('empty-state-next-step: an empty collection offers the primary action', () => {
    const onClick = vi.fn()
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: [] })}
        primaryAction={{ label: 'New row', onClick }}
      />,
    )
    fireEvent.click(screen.getAllByRole('button', { name: 'New row' }).at(-1)!)
    expect(onClick).toHaveBeenCalledOnce()
  })

  it('empty-state-next-step: nothing found offers clearing the search', () => {
    function Harness() {
      const [value, setValue] = useState('zzz')
      return (
        <IndexPage
          {...baseProps({ isPending: false, isError: false, data: ROWS })}
          search={{ label: 'Filter', value, onChange: setValue, searchText: (r: Row) => r.name }}
        />
      )
    }
    render(<Harness />)
    fireEvent.click(screen.getAllByRole('button', { name: /clear/i }).at(-1)!)
    expect(screen.getByText('alpha')).toBeInTheDocument()
  })

  it('empty-state-next-step: a server search with no results offers clearing it', () => {
    function Harness() {
      const [value, setValue] = useState('zzz')
      return (
        <IndexPage
          {...baseProps({ isPending: false, isError: false, data: value ? [] : ROWS })}
          search={{ label: 'Filter', value, onChange: setValue, server: true as const }}
        />
      )
    }
    render(<Harness />)
    fireEvent.click(screen.getAllByRole('button', { name: /clear/i }).at(-1)!)
    expect(screen.getByText('alpha')).toBeInTheDocument()
  })
})

describe('IndexPage — filter slot', () => {
  it('renders the filter in the toolbar', () => {
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        filter={<span>status facet</span>}
      />,
    )
    expect(screen.getByText('status facet').closest('.index-toolbar')).not.toBeNull()
  })
})

describe('IndexPage — the page header carries the primary action', () => {
  it('puts it in the header, not the toolbar', () => {
    render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        search={{ label: 'Filter', value: '', onChange: () => {}, server: true as const }}
        primaryAction={{ label: 'New row', onClick: () => {} }}
      />,
    )
    const button = screen.getByRole('button', { name: 'New row' })
    expect(button.closest('.page-header__actions')).not.toBeNull()
    expect(button.closest('.index-toolbar')).toBeNull()
  })

  it('repeats it in the empty state unless the body sets emptyAction to null', () => {
    const query = { isPending: false, isError: false, data: [] }
    const { unmount } = render(
      <IndexPage {...baseProps(query)} primaryAction={{ label: 'New row', onClick: () => {} }} />,
    )
    expect(screen.getAllByRole('button', { name: 'New row' })).toHaveLength(2)
    unmount()
    const props = baseProps(query)
    render(
      <IndexPage
        {...props}
        body={{ ...props.body, emptyAction: null }}
        primaryAction={{ label: 'New row', onClick: () => {} }}
      />,
    )
    expect(screen.getAllByRole('button', { name: 'New row' })).toHaveLength(1)
  })

  it('draws no toolbar when the page has only a primary action', () => {
    const { container } = render(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        primaryAction={{ label: 'New row', onClick: () => {} }}
      />,
    )
    expect(container.querySelector('.index-toolbar')).toBeNull()
  })
})

describe('IndexPage — views, filter menu and display', () => {
  const FACETS = [{ key: 'name', label: 'Name', values: (r: Row) => [r.name] }]

  function Harness({ initial = {} as FacetSelection, display = false }) {
    const [selection, setSelection] = useState<FacetSelection>(initial)
    return (
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        views={<nav aria-label="Views">tabs</nav>}
        facets={{
          label: 'Filter rows',
          list: FACETS,
          selection,
          onChange: setSelection,
          noun: 'row',
        }}
        display={display ? <button type="button">Display</button> : undefined}
        cards={{ card: (r: Row) => <strong>{r.name} card</strong>, storageKey: 'toolbar-test' }}
      />
    )
  }

  it('renders the views row ahead of the toolbar', () => {
    render(<Harness />)
    const views = screen.getByRole('navigation', { name: 'Views' })
    const toolbar = document.querySelector('.index-toolbar') as HTMLElement
    expect(views.compareDocumentPosition(toolbar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('narrows the rows by the applied facets and shows chips with the count', () => {
    render(<Harness initial={{ name: ['alpha'] }} />)
    expect(screen.getAllByRole('row')).toHaveLength(2)
    expect(screen.getByRole('cell', { name: 'alpha' })).toBeInTheDocument()
    expect(screen.queryByRole('cell', { name: 'beta' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Clear all' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('1 of 2 rows')
  })

  it('clears the facets from the chip row', async () => {
    render(<Harness initial={{ name: ['alpha'] }} />)
    await userEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    expect(screen.getByRole('cell', { name: 'beta' })).toBeInTheDocument()
  })

  it('keeps the cards toggle without a display menu and drops it with one', () => {
    const { rerender } = render(<Harness />)
    expect(screen.getByRole('radio', { name: 'Cards view' })).toBeInTheDocument()
    rerender(<Harness display />)
    expect(screen.queryByRole('radio', { name: 'Cards view' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Display' }).closest('.index-toolbar')).not.toBeNull()
  })
})

describe('IndexPage — controlled layout with a display menu', () => {
  function Controlled() {
    const [view, setView] = useState<'table' | 'cards'>('table')
    return (
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        display={
          <button type="button" onClick={() => setView(view === 'table' ? 'cards' : 'table')}>
            Layout
          </button>
        }
        cards={{
          card: (r: Row) => <strong>{r.name} card</strong>,
          view,
          onViewChange: setView,
        }}
      />
    )
  }

  it('lets the display menu drive table and cards, with no toggle of its own', async () => {
    render(<Controlled />)
    expect(screen.queryByRole('radio', { name: 'Cards view' })).not.toBeInTheDocument()
    expect(screen.queryByText('alpha card')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Layout' }))
    expect(screen.getByText('alpha card')).toBeInTheDocument()
  })
})

describe('IndexPage — hosted in a pane', () => {
  const hosted = (ui: ReactElement) =>
    render(<PaneHostContext.Provider value={{ element: null }}>{ui}</PaneHostContext.Provider>)

  it('drops the hero and its intro but keeps the page notice and the header actions', () => {
    hosted(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        header={{
          title: 'Studio suggestions',
          subtitle: 'Hero line',
          actions: <button type="button">Act</button>,
        }}
        intro={<p>Hero intro</p>}
        notice={<p>Setup callout</p>}
      />,
    )
    expect(screen.queryByRole('heading', { name: 'Studio suggestions' })).toBeNull()
    expect(screen.queryByText('Hero line')).toBeNull()
    expect(screen.queryByText('Hero intro')).toBeNull()
    expect(screen.getByText('Setup callout')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Act' })).toBeInTheDocument()
  })

  it('opens in the cards layout when the page offers one', () => {
    window.localStorage.clear()
    hosted(
      <IndexPage
        {...baseProps({ isPending: false, isError: false, data: ROWS })}
        cards={{ card: (r: Row) => <strong>{r.name} card</strong>, storageKey: 'rows-test' }}
      />,
    )
    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.getByText('alpha card')).toBeInTheDocument()
  })
})

describe('IndexPage — view switch', () => {
  const cardProps = () => ({
    ...baseProps({ isPending: false, isError: false, data: ROWS }),
    cards: { card: (r: Row) => <strong>{r.name} card</strong>, storageKey: 'rows-test' },
  })

  it('offers no switch when the page declares no card', () => {
    render(<IndexPage {...baseProps({ isPending: false, isError: false, data: ROWS })} />)
    expect(screen.queryByRole('group', { name: 'View' })).toBeNull()
  })

  it('starts on the table and switches to one card per row', async () => {
    window.localStorage.clear()
    const user = userEvent.setup()
    render(<IndexPage {...cardProps()} />)
    expect(screen.getByRole('radio', { name: 'Table view' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(screen.getByRole('table')).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'Cards view' }))
    expect(screen.queryByRole('table')).toBeNull()
    expect(screen.getByText('alpha card').closest('article')).toHaveClass('index-card')
    expect(screen.getByText('beta card')).toBeInTheDocument()
    expect(window.localStorage.getItem('agnes.indexView:rows-test')).toBe('cards')
  })

  it('renders row actions inside each card', async () => {
    window.localStorage.clear()
    const user = userEvent.setup()
    render(
      <IndexPage
        {...cardProps()}
        body={{ ...cardProps().body, rowActions: (r: Row) => <button>Open {r.name}</button> }}
      />,
    )
    await user.click(screen.getByRole('radio', { name: 'Cards view' }))
    const card = screen.getByText('alpha card').closest('article') as HTMLElement
    expect(within(card).getByRole('button', { name: 'Open alpha' })).toBeInTheDocument()
  })

  it('keeps the body footer below the cards', async () => {
    window.localStorage.clear()
    const user = userEvent.setup()
    render(
      <IndexPage
        {...cardProps()}
        body={{ ...cardProps().body, footer: <button>Next page</button> }}
      />,
    )
    await user.click(screen.getByRole('radio', { name: 'Cards view' }))
    expect(screen.getByText('alpha card')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next page' })).toBeInTheDocument()
  })

  it('restores the remembered view on the next mount', () => {
    window.localStorage.setItem('agnes.indexView:rows-test', 'cards')
    render(<IndexPage {...cardProps()} />)
    expect(screen.getByRole('radio', { name: 'Cards view' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(screen.queryByRole('table')).toBeNull()
    window.localStorage.clear()
  })

  it('opens on the declared default view until the viewer picks one', () => {
    window.localStorage.clear()
    const props = cardProps()
    render(<IndexPage {...props} cards={{ ...props.cards, defaultView: 'cards' as const }} />)
    expect(screen.getByRole('radio', { name: 'Cards view' })).toHaveAttribute(
      'aria-checked',
      'true',
    )
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('lets a remembered choice outrank the default view', () => {
    window.localStorage.setItem('agnes.indexView:rows-test', 'table')
    const props = cardProps()
    render(<IndexPage {...props} cards={{ ...props.cards, defaultView: 'cards' as const }} />)
    expect(screen.getByRole('table')).toBeInTheDocument()
    window.localStorage.clear()
  })

  it('falls back to the default view when the remembered value is unknown', () => {
    window.localStorage.setItem('agnes.indexView:rows-test', 'grid')
    const props = cardProps()
    render(<IndexPage {...props} cards={{ ...props.cards, defaultView: 'cards' as const }} />)
    expect(screen.queryByRole('table')).toBeNull()
    window.localStorage.clear()
  })

  it('adds the row class to each table row and each card', async () => {
    window.localStorage.clear()
    const user = userEvent.setup()
    const props = cardProps()
    const rowClassName = (r: Row) => (r.name === 'beta' ? 'is-revoked' : undefined)
    render(<IndexPage {...props} body={{ ...props.body, rowClassName }} />)
    expect(screen.getByText('beta').closest('tr')).toHaveClass('is-revoked')
    expect(screen.getByText('alpha').closest('tr')).not.toHaveAttribute('class', 'is-revoked')
    await user.click(screen.getByRole('radio', { name: 'Cards view' }))
    expect(screen.getByText('beta card').closest('article')).toHaveClass('index-card', 'is-revoked')
    expect(screen.getByText('alpha card').closest('article')).toHaveAttribute('class', 'index-card')
  })

  it('shows the state message instead of cards while loading', () => {
    window.localStorage.setItem('agnes.indexView:rows-test', 'cards')
    render(<IndexPage {...cardProps()} query={{ isPending: true, isError: false }} />)
    expect(screen.getByText('Loading rows…')).toBeInTheDocument()
    expect(screen.queryByText('alpha card')).toBeNull()
    window.localStorage.clear()
  })
})

describe('IndexPage — row activation', () => {
  const columnsWithLink = [
    {
      id: 'name',
      header: 'Name',
      cell: (r: Row) => <a href={`/rows/${r.id}`}>{r.name}</a>,
    },
  ]

  function activationProps(onRowActivate: (row: Row) => void) {
    return {
      header: { title: 'Rows' },
      query: { isPending: false, isError: false, data: ROWS } as QueryLike<Row[]>,
      body: {
        columns: columnsWithLink,
        rowKey: (r: Row) => r.id,
        messages: MESSAGES,
        onRowActivate,
        rowActions: (r: Row) => <button>Open {r.name}</button>,
      },
    }
  }

  it('activates the row on a click that lands on the row itself, not just its link', async () => {
    const user = userEvent.setup()
    const onRowActivate = vi.fn()
    render(<IndexPage {...activationProps(onRowActivate)} />)
    const row = screen.getByText('alpha').closest('tr') as HTMLElement
    await user.click(row)
    expect(onRowActivate).toHaveBeenCalledTimes(1)
    expect(onRowActivate).toHaveBeenCalledWith(ROWS[0])
  })

  it('does not double-fire when the click lands on the primary link', async () => {
    const user = userEvent.setup()
    const onRowActivate = vi.fn()
    render(<IndexPage {...activationProps(onRowActivate)} />)
    await user.click(screen.getByRole('link', { name: 'alpha' }))
    expect(onRowActivate).not.toHaveBeenCalled()
  })

  it('does not fire when the click lands on a row action button', async () => {
    const user = userEvent.setup()
    const onRowActivate = vi.fn()
    render(<IndexPage {...activationProps(onRowActivate)} />)
    await user.click(screen.getByRole('button', { name: 'Open alpha' }))
    expect(onRowActivate).not.toHaveBeenCalled()
  })

  it('activates the row via a keyboard Enter on the primary link, not via the row handler', async () => {
    const user = userEvent.setup()
    const onRowActivate = vi.fn()
    const onLinkClick = vi.fn()
    render(
      <IndexPage
        {...activationProps(onRowActivate)}
        body={{
          ...activationProps(onRowActivate).body,
          columns: [
            {
              id: 'name',
              header: 'Name',
              cell: (r: Row) => (
                <a href={`/rows/${r.id}`} onClick={onLinkClick}>
                  {r.name}
                </a>
              ),
            },
          ],
        }}
      />,
    )
    await user.tab()
    expect(screen.getByRole('link', { name: 'alpha' })).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(onLinkClick).toHaveBeenCalledTimes(1)
    expect(onRowActivate).not.toHaveBeenCalled()
  })

  it('does not activate when the click ends a text-selection drag', () => {
    const onRowActivate = vi.fn()
    const selection = { toString: () => 'alpha' } as unknown as Selection
    const spy = vi.spyOn(window, 'getSelection').mockReturnValue(selection)
    render(<IndexPage {...activationProps(onRowActivate)} />)
    const row = screen.getByText('alpha').closest('tr') as HTMLElement
    fireEvent.mouseDown(row, { clientX: 0, clientY: 0 })
    fireEvent.click(row, { clientX: 40, clientY: 0 })
    expect(onRowActivate).not.toHaveBeenCalled()
    spy.mockRestore()
  })

  it('still activates on a plain click while an unrelated selection lingers', () => {
    const onRowActivate = vi.fn()
    const selection = { toString: () => 'elsewhere' } as unknown as Selection
    const spy = vi.spyOn(window, 'getSelection').mockReturnValue(selection)
    render(<IndexPage {...activationProps(onRowActivate)} />)
    const row = screen.getByText('alpha').closest('tr') as HTMLElement
    fireEvent.mouseDown(row, { clientX: 10, clientY: 10 })
    fireEvent.click(row, { clientX: 11, clientY: 10 })
    expect(onRowActivate).toHaveBeenCalledTimes(1)
    spy.mockRestore()
  })

  it.each([
    ['ctrl', { ctrlKey: true }],
    ['meta', { metaKey: true }],
    ['shift', { shiftKey: true }],
    ['alt', { altKey: true }],
    ['middle button', { button: 1 }],
  ])('ignores a %s click on the row', (_label, init) => {
    const onRowActivate = vi.fn()
    render(<IndexPage {...activationProps(onRowActivate)} />)
    const row = screen.getByText('alpha').closest('tr') as HTMLElement
    fireEvent.click(row, init)
    expect(onRowActivate).not.toHaveBeenCalled()
  })

  it('ignores a click inside a caller-marked or ARIA-interactive element', async () => {
    const user = userEvent.setup()
    const onRowActivate = vi.fn()
    render(
      <IndexPage
        {...activationProps(onRowActivate)}
        body={{
          ...activationProps(onRowActivate).body,
          columns: [
            {
              id: 'name',
              header: 'Name',
              cell: (r: Row) => (
                <>
                  <span role="checkbox" aria-checked="false" aria-label={`Select ${r.name}`} />
                  <span data-row-activate-ignore>{r.name} note</span>
                </>
              ),
            },
          ],
        }}
      />,
    )
    await user.click(screen.getByRole('checkbox', { name: 'Select alpha' }))
    await user.click(screen.getByText('alpha note'))
    expect(onRowActivate).not.toHaveBeenCalled()
  })

  it('moves focus to the row link before activating, so a panel can hand focus back to it', async () => {
    const user = userEvent.setup()
    const onRowActivate = vi.fn()
    render(<IndexPage {...activationProps(onRowActivate)} />)
    const row = screen.getByText('alpha').closest('tr') as HTMLElement
    await user.click(row)
    expect(screen.getByRole('link', { name: 'alpha' })).toHaveFocus()
    expect(onRowActivate).toHaveBeenCalledTimes(1)
  })

  it('adds no activation class without the prop — the plain row is untouched', () => {
    render(<IndexPage {...baseProps({ isPending: false, isError: false, data: ROWS })} />)
    const row = screen.getByText('alpha').closest('tr') as HTMLElement
    expect(row.className).not.toContain('index-row--activatable')
    expect(row.className).not.toMatch(/\s$/)
  })

  it('activates a card in cards view the same way', async () => {
    const user = userEvent.setup()
    const onRowActivate = vi.fn()
    render(
      <IndexPage
        {...activationProps(onRowActivate)}
        cards={{ card: (r: Row) => <strong>{r.name} card</strong>, storageKey: 'row-activation' }}
      />,
    )
    await user.click(screen.getByRole('radio', { name: 'Cards view' }))
    await user.click(screen.getByText('alpha card'))
    expect(onRowActivate).toHaveBeenCalledTimes(1)
    expect(onRowActivate).toHaveBeenCalledWith(ROWS[0])
    window.localStorage.clear()
  })

  it('does not fire when a card click lands on its row action button', async () => {
    const user = userEvent.setup()
    const onRowActivate = vi.fn()
    render(
      <IndexPage
        {...activationProps(onRowActivate)}
        cards={{ card: (r: Row) => <strong>{r.name} card</strong>, storageKey: 'row-activation-2' }}
      />,
    )
    await user.click(screen.getByRole('radio', { name: 'Cards view' }))
    await user.click(screen.getByRole('button', { name: 'Open alpha' }))
    expect(onRowActivate).not.toHaveBeenCalled()
    window.localStorage.clear()
  })
})

describe('PageHeader', () => {
  it('renders back as a link above the title', () => {
    render(<PageHeader title="Rows" back={{ href: '/admin', label: 'Back to admin' }} />)
    const back = screen.getByRole('link', { name: 'Back to admin' })
    const title = screen.getByRole('heading', { name: 'Rows' })
    expect(back).toBeInTheDocument()
    expect(title).toBeInTheDocument()
    expect(back.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('renders no back link when none is given', () => {
    render(<PageHeader title="Rows" />)
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })
})

describe('ConfirmAction', () => {
  it('calls onCancel on Escape', async () => {
    const user = userEvent.setup()
    const onCancel = vi.fn()
    render(
      <ConfirmAction
        open
        title="Delete row?"
        confirmLabel="Delete"
        busy={false}
        onCancel={onCancel}
        onConfirm={() => {}}
      />,
    )
    await user.keyboard('{Escape}')
    expect(onCancel).toHaveBeenCalledTimes(1)
  })

  it('calls onCancel when the cancel button is clicked', async () => {
    const user = userEvent.setup()
    const onCancel = vi.fn()
    render(
      <ConfirmAction
        open
        title="Delete row?"
        confirmLabel="Delete"
        busy={false}
        onCancel={onCancel}
        onConfirm={() => {}}
      />,
    )
    const dialog = screen.getByRole('dialog', { name: 'Delete row?' })
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(onCancel).toHaveBeenCalledTimes(1)
  })

  it('disables the confirm button while busy', () => {
    render(
      <ConfirmAction
        open
        title="Delete row?"
        confirmLabel="Delete"
        busyLabel="Deleting…"
        busy
        onCancel={() => {}}
        onConfirm={() => {}}
      />,
    )
    const dialog = screen.getByRole('dialog', { name: 'Delete row?' })
    expect(within(dialog).getByRole('button', { name: 'Deleting…' })).toBeDisabled()
  })

  it('calls onConfirm when confirm is clicked and not busy', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn()
    render(
      <ConfirmAction
        open
        title="Delete row?"
        confirmLabel="Delete"
        busy={false}
        onCancel={() => {}}
        onConfirm={onConfirm}
      />,
    )
    const dialog = screen.getByRole('dialog', { name: 'Delete row?' })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })
})

describe('IndexPage with sections', () => {
  it('renders the notice before the sections and no page toolbar', () => {
    const { container } = render(
      <IndexPage
        header={{ title: 'Data Packages & Memory Domains' }}
        notice={<div className="apg-strip">2 tables in no package</div>}
        sections={
          <>
            <section className="index-section">
              <h2>Data Packages</h2>
            </section>
            <section className="index-section">
              <h2>Memory Domains</h2>
            </section>
          </>
        }
      />,
    )
    const notice = container.querySelector('.apg-strip')!
    const firstSection = container.querySelector('.index-section')!
    expect(
      notice.compareDocumentPosition(firstSection) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(container.querySelector('.index-toolbar')).toBeNull()
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(2)
  })

  it('stays in sections mode while sections is undefined', () => {
    const { container } = render(
      <IndexPage header={{ title: 'Data Packages & Memory Domains' }} sections={undefined} />,
    )
    expect(screen.getByRole('heading', { level: 1 })).toBeTruthy()
    expect(container.querySelector('.data-table-wrap')).toBeNull()
  })
})

describe('IndexPage — tabs', () => {
  it('renders the section tab strip as the header’s next sibling', () => {
    const TABS = [
      { label: 'Sources', href: '/admin/data-sources', active: false, chain: true },
      { label: 'Data packages', href: '/admin/data-packages', active: true, chain: true },
    ]
    const { container } = render(
      <IndexPage
        header={{ title: 'Data Packages & Memory Domains' }}
        tabs={<SectionTabs items={TABS} />}
        sections={<section className="index-section" />}
      />,
    )
    const header = container.querySelector('section.page-header')!
    const tabs = container.querySelector('.admin-tabs')!
    expect(header.nextElementSibling).toBe(tabs)
  })
})
