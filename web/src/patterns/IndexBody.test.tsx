import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { IndexBody, type Column, type IndexBodyProps } from './IndexBody'

interface Row {
  id: string
  name: string
  owner: string
}

const ROWS: Row[] = [
  { id: 'a', name: 'Alpha', owner: 'Dana' },
  { id: 'b', name: 'Beta', owner: 'Olga' },
]

const COLUMNS: Column<Row>[] = [
  { id: 'name', header: 'Name', cell: (r) => r.name },
  { id: 'owner', header: 'Owner', cell: (r) => r.owner, compact: 'hide' },
]

function body(props: Partial<IndexBodyProps<Row>> = {}) {
  return (
    <IndexBody<Row>
      columns={COLUMNS}
      rows={ROWS}
      rowKey={(r) => r.id}
      state="ready"
      messages={{ loading: 'Loading', empty: 'None' }}
      {...props}
    />
  )
}

describe('IndexBody row actions', () => {
  it('keeps the function form: a visible Actions header and the caller content', () => {
    render(body({ rowActions: (r) => <button>Open {r.name}</button> }))
    expect(screen.getByRole('columnheader', { name: 'Actions' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open Alpha' })).toBeInTheDocument()
  })

  it('renders the quiet form as quick actions plus an overflow menu, under a screen-reader-only header', async () => {
    const onSelect = vi.fn()
    render(
      body({
        rowActions: {
          label: (r) => `Actions for ${r.name}`,
          quick: (r) => <button>Preview {r.name}</button>,
          menu: () => [{ label: 'Details', onSelect }],
        },
      }),
    )
    const header = screen.getByRole('columnheader', { name: 'Actions' })
    expect(within(header).getByText('Actions')).toHaveClass('tw:sr-only')
    expect(screen.getByRole('button', { name: 'Preview Beta' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Actions for Alpha' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Details' }))
    expect(onSelect).toHaveBeenCalledTimes(1)
  })

  it('renders the quiet form without an overflow menu when it has no menu', () => {
    render(body({ rowActions: { quick: (r) => <button>Pin {r.name}</button> } }))
    expect(screen.getByRole('button', { name: 'Pin Alpha' })).toBeInTheDocument()
    expect(screen.queryAllByRole('button', { expanded: false })).toHaveLength(0)
  })

  it('puts the same quiet actions in the card footer', () => {
    render(
      body({
        view: 'cards',
        card: (r) => <strong>{r.name}</strong>,
        rowActions: { label: (r) => `Actions for ${r.name}`, menu: () => [{ label: 'Details' }] },
      }),
    )
    expect(screen.getByRole('button', { name: 'Actions for Alpha' })).toBeInTheDocument()
  })
})

describe('IndexBody card actions', () => {
  const rowActions = {
    label: (r: Row) => `Actions for ${r.name}`,
    quick: (r: Row, view: string) => <button>{`${view} pin ${r.name}`}</button>,
    menu: () => [{ label: 'Details' }],
  }

  it('hands quiet actions to a card that declares them, with no footer', () => {
    const { container } = render(
      body({
        view: 'cards',
        card: (r, { actions }) => (
          <div data-testid={`card-${r.id}`}>
            {r.name}
            {actions}
          </div>
        ),
        rowActions,
      }),
    )
    const card = screen.getByTestId('card-a')
    expect(within(card).getByRole('button', { name: 'cards pin Alpha' })).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Actions for Alpha' })).toBeInTheDocument()
    expect(container.querySelector('.index-card__actions')).toBeNull()
  })

  it('keeps the footer for a card that ignores them', () => {
    const { container } = render(
      body({ view: 'cards', card: (r) => <strong>{r.name}</strong>, rowActions }),
    )
    expect(container.querySelectorAll('.index-card__actions')).toHaveLength(2)
  })

  it('tells the table its own view', () => {
    render(body({ rowActions }))
    expect(screen.getByRole('button', { name: 'table pin Alpha' })).toBeInTheDocument()
  })
})

describe('IndexBody layout', () => {
  it('drops columns marked compact: hide when compact', () => {
    const { rerender } = render(body())
    expect(screen.getByRole('columnheader', { name: 'Owner' })).toBeInTheDocument()
    rerender(body({ compact: true }))
    expect(screen.queryByRole('columnheader', { name: 'Owner' })).toBeNull()
    expect(screen.queryByText('Dana')).toBeNull()
  })

  it('shows a group end slot and honours a controlled collapsed set', async () => {
    function Controlled() {
      const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set(['g']))
      return body({
        rows: undefined,
        groups: [
          {
            key: 'g',
            label: 'Group',
            rows: ROWS,
            hint: 'Muted hint',
            end: <button>Group end</button>,
            anchorId: 'group-g',
          },
        ],
        collapsed,
        onCollapsedChange: setCollapsed,
      })
    }
    const { container } = render(<Controlled />)
    expect(container.querySelector('#group-g')).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Group end' })).toBeInTheDocument()
    expect(screen.getByText('Muted hint')).toBeInTheDocument()
    expect(screen.queryByText('Alpha')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /^Group, 2/ }))
    expect(screen.getByText('Alpha')).toBeInTheDocument()
  })

  it('announces group rows at the level the host gives them', () => {
    const groups = [{ key: 'g', label: 'Group', rows: ROWS }]
    const { rerender } = render(body({ rows: undefined, groups }))
    expect(screen.getByRole('heading', { name: /^Group/ })).toHaveAttribute('aria-level', '2')
    rerender(body({ rows: undefined, groups, groupHeadingLevel: 4 }))
    expect(screen.getByRole('heading', { level: 4, name: /^Group/ })).toBeInTheDocument()
  })
})

describe('IndexBody selection slot', () => {
  it('hands a card its checkbox instead of drawing one when cardSelect is slot', async () => {
    const onChange = vi.fn()
    render(
      body({
        view: 'cards',
        card: (r, { select, anySelected }) => (
          <div>
            {r.name}
            <span data-testid={`slot-${r.id}`}>{select}</span>
            {anySelected && <em>some selected</em>}
          </div>
        ),
        selection: {
          selected: new Set(['b']),
          onChange,
          label: (r) => `Select ${r.name}`,
          cardSelect: 'slot',
        },
      }),
    )
    const slot = screen.getByTestId('slot-a')
    await userEvent.click(within(slot).getByRole('checkbox', { name: 'Select Alpha' }))
    expect(onChange).toHaveBeenCalledWith(new Set(['b', 'a']))
    expect(screen.getAllByRole('checkbox')).toHaveLength(2)
    expect(screen.getAllByText('some selected')).toHaveLength(2)
  })
})

describe('IndexBody lone header', () => {
  it('hides the header row when the name is the only column shown', () => {
    render(body({ hideLoneHeader: true, compact: true }))
    expect(screen.queryByRole('columnheader', { name: 'Name' })).toBeNull()
    expect(screen.getByText('Alpha')).toBeInTheDocument()
  })

  it.each<[string, Partial<IndexBodyProps<Row>>, string]>([
    ['once another column is on', {}, 'Owner'],
    [
      'when it carries select all',
      {
        compact: true,
        selection: { selected: new Set(), onChange: () => {}, label: (r) => `Select ${r.name}` },
      },
      'Name',
    ],
  ])('keeps the header row %s', (_case, props, header) => {
    render(body({ hideLoneHeader: true, ...props }))
    expect(screen.getByRole('columnheader', { name: header })).toBeInTheDocument()
  })
})
