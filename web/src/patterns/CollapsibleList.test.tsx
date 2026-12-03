import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { CollapsibleList, type CollapsibleListItem } from './CollapsibleList'

const ITEMS: CollapsibleListItem[] = Array.from({ length: 7 }, (_, index) => ({
  id: `item-${index + 1}`,
  summary: `Item ${index + 1}`,
  detail: index % 2 === 0 ? `Detail of item ${index + 1}` : undefined,
}))

function list() {
  return screen.getByRole('list', { name: 'Releases' })
}

describe('CollapsibleList', () => {
  it('shows the first N items and a control naming how many are hidden', () => {
    render(<CollapsibleList label="Releases" items={ITEMS} initialCount={3} />)
    expect(within(list()).getAllByRole('listitem')).toHaveLength(3)
    const more = screen.getByRole('button', { name: 'Show 4 more' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    expect(more).toHaveAttribute('aria-controls', list().id)
  })

  it('reveals the rest, moves focus to the first revealed item, and collapses again', async () => {
    const user = userEvent.setup()
    render(<CollapsibleList label="Releases" items={ITEMS} initialCount={3} />)
    await user.click(screen.getByRole('button', { name: 'Show 4 more' }))
    const items = within(list()).getAllByRole('listitem')
    expect(items).toHaveLength(7)
    expect(items[3]).toHaveFocus()
    const fewer = screen.getByRole('button', { name: 'Show fewer' })
    expect(fewer).toHaveAttribute('aria-expanded', 'true')
    await user.click(fewer)
    expect(within(list()).getAllByRole('listitem')).toHaveLength(3)
    expect(screen.getByRole('button', { name: 'Show 4 more' })).toHaveFocus()
  })

  it('keeps a row action outside the toggle', async () => {
    const user = userEvent.setup()
    const items = [{ ...ITEMS[0]!, action: <button type="button">Open</button> }]
    render(<CollapsibleList label="Releases" items={items} />)
    await user.click(screen.getByRole('button', { name: 'Open' }))
    expect(screen.queryByText('Detail of item 1')).not.toBeInTheDocument()
  })

  it('draws no control when every item fits', () => {
    render(<CollapsibleList label="Releases" items={ITEMS.slice(0, 2)} initialCount={3} />)
    expect(within(list()).getAllByRole('listitem')).toHaveLength(2)
    expect(screen.queryByRole('button', { name: /more|fewer/ })).not.toBeInTheDocument()
  })

  it('expands an item from its summary to its detail with a disclosure button', async () => {
    const user = userEvent.setup()
    render(<CollapsibleList label="Releases" items={ITEMS} />)
    const toggle = screen.getByRole('button', { name: 'Item 1' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Detail of item 1')).not.toBeInTheDocument()
    await user.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const detail = screen.getByText('Detail of item 1')
    expect(toggle).toHaveAttribute('aria-controls', detail.closest('[id]')?.id)
    await user.keyboard('{Enter}')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
  })

  it('renders an item without detail as plain text, not a button', () => {
    render(<CollapsibleList label="Releases" items={ITEMS} />)
    expect(within(list()).getByText('Item 2')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Item 2' })).not.toBeInTheDocument()
  })

  it('indents plain items only when the list has an expandable one', () => {
    const { container, rerender } = render(<CollapsibleList label="Releases" items={ITEMS} />)
    expect(container.firstChild).toHaveClass('collapsible-list--expandable')
    rerender(
      <CollapsibleList
        label="Releases"
        items={ITEMS.map(({ id, summary }) => ({ id, summary }))}
      />,
    )
    expect(container.firstChild).not.toHaveClass('collapsible-list--expandable')
  })

  it('rounds a fractional or negative count down to a whole, non-negative one', async () => {
    const user = userEvent.setup()
    const { unmount } = render(
      <CollapsibleList label="Releases" items={ITEMS} initialCount={2.5} />,
    )
    expect(within(list()).getAllByRole('listitem')).toHaveLength(2)
    await user.click(screen.getByRole('button', { name: 'Show 5 more' }))
    expect(within(list()).getAllByRole('listitem')[2]).toHaveFocus()
    unmount()
    render(<CollapsibleList label="Releases" items={ITEMS} initialCount={-1} />)
    expect(within(list()).queryAllByRole('listitem')).toHaveLength(0)
    expect(screen.getByRole('button', { name: 'Show 7 more' })).toBeInTheDocument()
  })

  it('treats a zero detail as detail, not as a missing one', async () => {
    const user = userEvent.setup()
    render(<CollapsibleList label="Releases" items={[{ id: 'a', summary: 'Errors', detail: 0 }]} />)
    await user.click(screen.getByRole('button', { name: 'Errors' }))
    expect(within(list()).getByText('0')).toBeVisible()
  })

  it('renders an item whose detail is false or empty as plain text', () => {
    render(
      <CollapsibleList
        label="Releases"
        items={[
          { id: 'a', summary: 'Status', detail: false },
          { id: 'b', summary: 'Notes', detail: '' },
        ]}
      />,
    )
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(within(list()).getAllByRole('listitem')).toHaveLength(2)
  })

  it('starts a group wherever the group changes, keyed or not', () => {
    const shared = <strong>Security</strong>
    render(
      <CollapsibleList
        label="Changes"
        initialCount={10}
        items={[
          { id: 'a', summary: 'One', group: 'Added' },
          { id: 'b', summary: 'Two', group: 'Added' },
          { id: 'c', summary: 'Three' },
          { id: 'd', summary: 'Four', group: <strong>Fixed</strong> },
          { id: 'e', summary: 'Five', group: <strong>Removed</strong> },
          { id: 'f', summary: 'Six', group: <strong>Removed</strong>, groupKey: 'removed' },
          { id: 'g', summary: 'Seven', group: <strong>Removed</strong>, groupKey: 'removed' },
          { id: 'h', summary: 'Eight', group: shared },
          { id: 'i', summary: 'Nine', group: shared },
        ]}
      />,
    )
    expect(screen.getAllByRole('heading')).toHaveLength(5)
  })

  it('wraps long summaries instead of truncating when asked', () => {
    const { container } = render(
      <CollapsibleList label="Notes" wrap items={[{ id: 'a', summary: 'A long note' }]} />,
    )
    expect(container.firstChild).toHaveClass('collapsible-list--wrap')
  })
})
