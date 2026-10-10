import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { RowActions, type RowAction } from './RowActions'

describe('RowActions', () => {
  it('renders buttons and links with their accessible names', () => {
    const onDelete = vi.fn()
    render(
      <RowActions
        actions={[
          { label: 'Detail', href: '/admin/mcp-sources/a', tone: 'primary' },
          { label: 'Delete', tone: 'danger', onClick: onDelete },
        ]}
      />,
    )
    expect(screen.getByRole('link', { name: 'Detail' })).toHaveAttribute(
      'href',
      '/admin/mcp-sources/a',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(onDelete).toHaveBeenCalledOnce()
  })

  it('names an icon action by its aria-label and keeps the icon out of the name', () => {
    render(
      <RowActions
        actions={[
          {
            label: 'Revoke',
            icon: <svg data-testid="icon" />,
            ariaLabel: 'Revoke token ci owned by a@example.com',
            onClick: () => {},
          },
        ]}
      />,
    )
    expect(
      screen.getByRole('button', { name: 'Revoke token ci owned by a@example.com' }),
    ).toBeInTheDocument()
    expect(screen.getByTestId('icon').parentElement).toHaveAttribute('aria-hidden', 'true')
  })

  it('disables a button action and renders a disabled link action as a disabled button', () => {
    const onToggle = vi.fn()
    render(
      <RowActions
        actions={[
          { label: 'Disable', disabled: true, onClick: onToggle },
          { label: 'Open', href: '/x', disabled: true },
        ]}
      />,
    )
    const toggle = screen.getByRole('button', { name: 'Disable' })
    expect(toggle).toBeDisabled()
    fireEvent.click(toggle)
    expect(onToggle).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Open' })).toBeDisabled()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('refuses an action with neither a target nor a handler, or with both', () => {
    // @ts-expect-error an action needs an href or an onClick
    const inert: RowAction = { label: 'Delete' }
    // @ts-expect-error an action is a link or a button, never both
    const both: RowAction = { label: 'Open', href: '/x', onClick: () => {} }
    expect([inert, both]).toHaveLength(2)
  })
})
