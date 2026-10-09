import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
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
    expect(link).toHaveClass('related-chips__chip')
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
})
