import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AskAppBar } from './AskAppBar'

const base = { brand: 'Agnes', value: '', onChange: vi.fn(), busy: false, onStop: vi.fn() }

describe('AskAppBar', () => {
  it('stays visible but disabled, says why and links to the settings', () => {
    const link = { href: '/apps/detail/sales', label: 'Settings link' }
    const reason = 'Why it is off.'
    render(
      <AskAppBar {...base} onSubmit={vi.fn()} availability={{ enabled: false, reason, link }} />,
    )
    expect(screen.getByRole('textbox')).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent(reason)
    expect(screen.getByRole('link', { name: link.label })).toHaveAttribute('href', link.href)
  })

  it('sends the typed question when enabled', async () => {
    const onSubmit = vi.fn()
    render(
      <AskAppBar
        {...base}
        value="Why is revenue down?"
        onSubmit={onSubmit}
        availability={{ enabled: true }}
      />,
    )
    await userEvent.type(screen.getByRole('textbox'), '{Enter}')
    expect(onSubmit).toHaveBeenCalledWith('Why is revenue down?')
    expect(screen.queryByRole('status')).toBeNull()
  })
})
