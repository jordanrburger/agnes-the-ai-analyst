import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { KindGlyph } from './KindGlyph'
import { RelatedList } from './RelatedList'

describe('RelatedList', () => {
  it('renders each related record as a link row with its kind line', () => {
    render(
      <RelatedList
        label="Belongs to"
        items={[{ href: '/catalog/p/crm', label: 'CRM', kind: 'data', meta: 'Data package' }]}
      />,
    )
    const list = screen.getByRole('list', { name: 'Belongs to' })
    const link = within(list).getByRole('link', { name: /CRM/ })
    expect(link).toHaveAttribute('href', '/catalog/p/crm')
    expect(within(link).getByText('Data package')).toBeInTheDocument()
  })

  it('renders a compact run of chips in the chips variant', () => {
    render(
      <RelatedList
        label="Touches tables"
        variant="chips"
        items={[{ href: '/catalog/t/orders', label: 'orders', kind: 'data', meta: 'Table' }]}
      />,
    )
    const link = within(screen.getByRole('list', { name: 'Touches tables' })).getByRole('link', {
      name: 'orders',
    })
    expect(link).toHaveAttribute('href', '/catalog/t/orders')
    expect(link).toHaveClass('resource-chip')
    expect(link).toHaveAttribute('data-kind', 'data')
  })

  it('renders an inline sentence of links in the inline variant, with the rest behind a button', () => {
    render(
      <RelatedList
        label="Uses tables"
        variant="inline"
        lead="Uses"
        limit={2}
        items={['a', 'b', 'c', 'd'].map((n) => ({
          href: `/t/${n}`,
          label: n,
          kind: 'table' as const,
        }))}
      />,
    )
    const line = screen.getByLabelText('Uses tables')
    expect(line).toHaveTextContent('Uses a, b and 2 more')
    within(line).getByRole('button', { name: '2 more' }).click()
  })

  it('hands a plain click to onSelect but leaves a modified click to the browser', () => {
    const onSelect = vi.fn()
    render(
      <RelatedList
        label="Touches tables"
        variant="chips"
        onSelect={onSelect}
        items={[{ href: '/catalog/t/orders', label: 'orders', kind: 'table' }]}
      />,
    )
    const link = screen.getByRole('link', { name: 'orders' })
    expect(fireEvent.click(link)).toBe(false)
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ label: 'orders' }))
    expect(fireEvent.click(link, { metaKey: true })).toBe(true)
    expect(onSelect).toHaveBeenCalledTimes(1)
  })

  it('draws its chips with the shared resource chip and folds the rest behind More', async () => {
    render(
      <RelatedList
        label="Touches tables"
        variant="chips"
        limit={1}
        items={[
          { href: '/catalog/t/orders', label: 'orders', kind: 'table' },
          { href: '/catalog/t/refunds', label: 'refunds', kind: 'table' },
        ]}
      />,
    )
    const list = screen.getByRole('list', { name: 'Touches tables' })
    expect(within(list).getByRole('link', { name: 'orders' })).toHaveAttribute('data-kind', 'table')
    expect(within(list).queryByRole('link', { name: 'refunds' })).toBeNull()
    fireEvent.click(within(list).getByRole('button', { name: '+1 more' }))
    expect(within(list).getByRole('link', { name: 'refunds' })).toBeInTheDocument()
    expect(within(list).getByRole('button', { name: 'Show fewer' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('keeps each item’s own glyph in the chips variant', () => {
    const glyph = (kind: 'group' | 'recipe' | 'data') =>
      render(<KindGlyph kind={kind} />).container.innerHTML
    const { container } = render(
      <RelatedList
        label="Related"
        variant="chips"
        items={[
          { href: '/groups/finance', label: 'Finance', kind: 'group' },
          { href: '/recipes/close', label: 'Quarter close', kind: 'recipe' },
        ]}
      />,
    )
    const marks = container.querySelectorAll('.related-chips .resource-chip__glyph')
    expect(marks[0]!.innerHTML).toBe(glyph('group'))
    expect(marks[1]!.innerHTML).toBe(glyph('recipe'))
    expect(marks[0]!.innerHTML).not.toBe(glyph('data'))
  })
})
