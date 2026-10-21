import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ListPaneHeader, type ListPaneTab } from './ListPaneHeader'

const ITEMS: ListPaneTab[] = [
  { value: 'all', label: 'All' },
  { value: 'needs_you', label: 'Needs you', count: 120 },
  { value: 'mine', label: 'Mine' },
  { value: 'updates', label: 'Updates', unread: true },
]

function Harness({
  onChange = () => {},
}: {
  onChange?: (v: string, via: 'keyboard' | 'pointer') => void
}) {
  const [value, setValue] = useState('all')
  const [term, setTerm] = useState('')
  return (
    <ListPaneHeader
      title="Agents"
      fillViews
      search={{ label: 'Search agents', placeholder: 'Search…', value: term, onChange: setTerm }}
      actions={<button type="button">New agent</button>}
      tabs={{
        label: 'Show agents',
        items: ITEMS,
        value,
        onChange: (v, via) => {
          setValue(v)
          onChange(v, via)
        },
      }}
    />
  )
}

describe('ListPaneHeader', () => {
  it('names the list as a heading, with its actions and its views as one named group', () => {
    render(<Harness />)
    expect(screen.getByRole('heading', { level: 1, name: 'Agents' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'New agent' })).toBeInTheDocument()
    expect(screen.getByRole('radiogroup', { name: 'Show agents' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'All' })).toHaveAttribute('aria-checked', 'true')
  })

  it('caps a count at 99+ and says when a view has something unread', () => {
    render(<Harness />)
    expect(screen.getByRole('radio', { name: /Needs you/ })).toHaveTextContent('Needs you99+')
    expect(screen.getByRole('radio', { name: 'Updates, unread' })).toBeInTheDocument()
  })

  it('selects a view on click and ignores a click on the view already shown', async () => {
    const onChange = vi.fn()
    render(<Harness onChange={onChange} />)
    await userEvent.click(screen.getByRole('radio', { name: 'All' }))
    expect(onChange).not.toHaveBeenCalled()
    expect(screen.getByRole('radio', { name: 'All' })).toHaveAttribute('aria-checked', 'true')
    await userEvent.click(screen.getByRole('radio', { name: 'Mine' }))
    expect(onChange).toHaveBeenLastCalledWith('mine', 'pointer')
    expect(screen.getByRole('radio', { name: 'Mine' })).toHaveAttribute('aria-checked', 'true')
  })

  it('is one Tab stop before the search; arrow keys move between views and Space picks one', async () => {
    const onChange = vi.fn()
    render(<Harness onChange={onChange} />)
    await userEvent.tab()
    await userEvent.tab()
    expect(screen.getByRole('radio', { name: 'All' })).toHaveFocus()
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('radio', { name: /Needs you/ })).toHaveFocus()
    await userEvent.keyboard(' ')
    expect(onChange).toHaveBeenLastCalledWith('needs_you', 'keyboard')
    expect(screen.getByRole('radio', { name: /Needs you/ })).toHaveAttribute('aria-checked', 'true')
    await userEvent.tab()
    expect(screen.getByRole('searchbox', { name: 'Search agents' })).toHaveFocus()
  })

  it('shows only the title row when a list has one view and no search', () => {
    render(<ListPaneHeader title="Inbox" />)
    expect(screen.getByRole('heading', { name: 'Inbox' })).toBeInTheDocument()
    expect(screen.queryByRole('radiogroup')).toBeNull()
    expect(screen.queryByRole('searchbox')).toBeNull()
  })

  it('puts the search under the views and clears it', async () => {
    function Finder() {
      const [value, setValue] = useState('')
      return (
        <ListPaneHeader
          title="Agents"
          tabs={{ label: 'Show agents', items: ITEMS, value: 'all', onChange: () => {} }}
          search={{
            label: 'Search agents',
            placeholder: 'Search agents…',
            value,
            onChange: setValue,
          }}
        />
      )
    }
    render(<Finder />)
    const box = screen.getByRole('searchbox', { name: 'Search agents' })
    expect(
      screen.getByRole('radiogroup').compareDocumentPosition(box) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    await userEvent.type(box, 'pipe')
    expect(box).toHaveValue('pipe')
    await userEvent.click(screen.getByRole('button', { name: /clear/i }))
    expect(screen.getByRole('searchbox', { name: 'Search agents' })).toHaveValue('')
  })
})
