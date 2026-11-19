import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AskAppBar } from './AskAppBar'

const base = { brand: 'Agnes', value: '', onChange: vi.fn(), busy: false, onStop: vi.fn() }

describe('AskAppBar', () => {
  it('stays visible but disabled, says why and links to the settings', () => {
    render(
      <AskAppBar
        {...base}
        onSubmit={vi.fn()}
        availability={{
          enabled: false,
          reason: 'Allow agents to read this app in the app settings first.',
          link: { href: '/apps/detail/sales', label: 'App settings' },
        }}
      />,
    )
    expect(screen.getByRole('textbox', { name: /ask agnes about this app/i })).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent('Allow agents to read this app')
    expect(screen.getByRole('link', { name: 'App settings' })).toHaveAttribute(
      'href',
      '/apps/detail/sales',
    )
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
