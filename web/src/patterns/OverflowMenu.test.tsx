import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { OverflowMenu } from './OverflowMenu'

async function open() {
  await userEvent.click(screen.getByRole('button', { name: 'More actions for Sales orders' }))
}

describe('OverflowMenu', () => {
  it('lists link items and action items behind the ⋯ button', async () => {
    const onSelect = vi.fn()
    render(
      <OverflowMenu
        label="More actions for Sales orders"
        items={[
          { label: 'Manage in Admin', href: '/admin/x' },
          { label: 'Copy link', onSelect },
        ]}
      />,
    )
    await open()
    expect((await screen.findByText('Manage in Admin')).closest('a')).toHaveAttribute(
      'href',
      '/admin/x',
    )
    await userEvent.click(screen.getByText('Copy link'))
    expect(onSelect).toHaveBeenCalled()
  })

  it('renders nothing without items', () => {
    const { container } = render(<OverflowMenu label="More" items={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('lists danger items last, after a separator, and keeps disabled items inert', async () => {
    const onDelete = vi.fn()
    const onArchive = vi.fn()
    render(
      <OverflowMenu
        label="More actions for Sales orders"
        items={[
          { label: 'Delete', onSelect: onDelete, danger: true },
          { label: 'Manage in Admin', href: '/admin/x' },
          { label: 'Archive', onSelect: onArchive, disabled: true },
        ]}
      />,
    )
    await open()
    const items = await screen.findAllByRole('menuitem')
    expect(items.map((i) => i.textContent)).toEqual(['Manage in Admin', 'Archive', 'Delete'])
    expect(screen.getByRole('separator')).toBeInTheDocument()
    expect(items[2]).toHaveClass('pattern-menu__item--danger')
    await userEvent.click(items[1]!)
    expect(onArchive).not.toHaveBeenCalled()
  })
})
