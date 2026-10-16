import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ConfirmationRequired, SetupSessionExpired, type FirstTimeSetupApi } from './api'
import { FirstTimeSetupWizard } from './FirstTimeSetupWizard'

function fakeClient(overrides: Partial<FirstTimeSetupApi> = {}): FirstTimeSetupApi {
  return {
    createAdmin: vi.fn().mockResolvedValue('tok-1'),
    configure: vi.fn().mockResolvedValue(undefined),
    startSync: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  }
}

function type(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

async function createAdmin() {
  type('Email', 'ada@example.com')
  type('Password', 'longenough')
  fireEvent.click(screen.getByRole('button', { name: 'Create Admin Account' }))
  await screen.findByRole('heading', { name: 'Data Source' })
}

function fillKeboola() {
  type('Keboola URL', 'https://connection.keboola.com')
  type('Storage API Token', 'sapi')
}

describe('FirstTimeSetupWizard', () => {
  it('refuses a short password without calling the API', () => {
    const client = fakeClient()
    render(<FirstTimeSetupWizard brand="Agnes" client={client} />)
    type('Email', 'ada@example.com')
    type('Password', 'short')
    fireEvent.click(screen.getByRole('button', { name: 'Create Admin Account' }))
    expect(client.createAdmin).not.toHaveBeenCalled()
    expect(screen.getByRole('heading', { name: 'Setup Agnes' })).toBeTruthy()
  })

  it('walks admin → source → tables → sync with the bootstrap token', async () => {
    const client = fakeClient()
    render(<FirstTimeSetupWizard brand="Agnes" client={client} />)
    await createAdmin()
    expect(client.createAdmin).toHaveBeenCalledWith('ada@example.com', 'longenough')

    fillKeboola()
    fireEvent.click(screen.getByRole('button', { name: 'Configure Data Source' }))
    await screen.findByRole('heading', { name: 'Discover Tables' })
    expect(client.configure).toHaveBeenCalledWith(
      'tok-1',
      expect.objectContaining({ dataSource: 'keboola', keboolaToken: 'sapi' }),
      [],
    )

    fireEvent.click(screen.getByRole('button', { name: 'Continue' }))
    fireEvent.click(screen.getByRole('button', { name: 'Start First Sync' }))
    const signIn = await screen.findByRole('link', { name: 'Sign in to Agnes' })
    expect(client.startSync).toHaveBeenCalledWith('tok-1')
    expect(signIn.getAttribute('href')).toBe('/login')
  })

  it('skipping the source goes straight to the sync step', async () => {
    const client = fakeClient()
    render(<FirstTimeSetupWizard brand="Agnes" client={client} />)
    await createAdmin()
    fireEvent.click(screen.getByRole('button', { name: 'Skip (configure later)' }))
    expect(screen.getByRole('heading', { name: 'Almost Done' })).toBeTruthy()
    expect(client.configure).not.toHaveBeenCalled()
  })

  it('resends the configuration with the flag the server asked to confirm', async () => {
    const configure = vi
      .fn()
      .mockRejectedValueOnce(
        new ConfirmationRequired('confirm_connection_change', 'Tables will move.'),
      )
      .mockResolvedValueOnce(undefined)
    render(<FirstTimeSetupWizard brand="Agnes" client={fakeClient({ configure })} />)
    await createAdmin()
    fillKeboola()
    fireEvent.click(screen.getByRole('button', { name: 'Configure Data Source' }))
    await screen.findByText('Tables will move.')
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await screen.findByRole('heading', { name: 'Discover Tables' })
    expect(configure).toHaveBeenLastCalledWith('tok-1', expect.anything(), [
      'confirm_connection_change',
    ])
  })

  it('tells the user to start over when the token expired', async () => {
    const configure = vi.fn().mockRejectedValue(new SetupSessionExpired())
    render(<FirstTimeSetupWizard brand="Agnes" client={fakeClient({ configure })} />)
    await createAdmin()
    fillKeboola()
    fireEvent.click(screen.getByRole('button', { name: 'Configure Data Source' }))
    expect(await screen.findByText(new SetupSessionExpired().message)).toBeTruthy()
  })
})
