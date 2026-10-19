import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ConfirmationRequired, SetupSessionExpired, type FirstTimeSetupApi } from './api'
import type { AdminTablesClient } from '../admin-tables/api'
import { FirstTimeSetupWizard } from './FirstTimeSetupWizard'

function fakeClient(overrides: Partial<FirstTimeSetupApi> = {}): FirstTimeSetupApi {
  return {
    createAdmin: vi.fn().mockResolvedValue('tok-1'),
    configure: vi.fn().mockResolvedValue(undefined),
    startSync: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  }
}

async function renderWizard(client: FirstTimeSetupApi) {
  const rootRoute = createRootRoute({
    component: () => (
      <FirstTimeSetupWizard
        brand="Agnes"
        client={client}
        tablesClient={() => ({}) as AdminTablesClient}
      />
    ),
  })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/first-time-setup'] }),
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  await screen.findByRole('heading', { name: 'Setup Agnes' })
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
  it('refuses a short password without calling the API', async () => {
    const client = fakeClient()
    await renderWizard(client)
    type('Email', 'ada@example.com')
    type('Password', 'short')
    fireEvent.click(screen.getByRole('button', { name: 'Create Admin Account' }))
    expect(client.createAdmin).not.toHaveBeenCalled()
    expect(screen.getByRole('heading', { name: 'Setup Agnes' })).toBeTruthy()
  })

  it('walks admin → source → tables → sync with the bootstrap token', async () => {
    const client = fakeClient()
    await renderWizard(client)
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

    expect(screen.getByRole('button', { name: 'Browse tables' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Skip (register tables later)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Start First Sync' }))
    const signIn = await screen.findByRole('link', { name: 'Sign in to Agnes' })
    expect(client.startSync).toHaveBeenCalledWith('tok-1')
    expect(signIn.getAttribute('href')).toBe('/login')
  })

  it('skipping the source goes straight to the sync step', async () => {
    const client = fakeClient()
    await renderWizard(client)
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
    await renderWizard(fakeClient({ configure }))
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
    await renderWizard(fakeClient({ configure }))
    await createAdmin()
    fillKeboola()
    fireEvent.click(screen.getByRole('button', { name: 'Configure Data Source' }))
    expect(await screen.findByText(new SetupSessionExpired().message)).toBeTruthy()
  })
})
