import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { AppSecretCard, SettingsChangesClient } from './api'
import { SecretOfferCard } from './SecretOfferCard'

const card: AppSecretCard = {
  kind: 'data_app_secret',
  app_slug: 'hr-sync',
  app_name: 'HR sync',
  name: 'KBC_TOKEN',
  label: 'KBC_TOKEN',
  stored: false,
  draft: false,
}

const renderCard = async (client: SettingsChangesClient) => {
  const rootRoute = createRootRoute({
    component: () => <SecretOfferCard card={card} client={client} />,
  })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  await screen.findByRole('button', { name: 'Open secure form' })
}

const fill = (owner: string, value: string) => {
  fireEvent.click(screen.getByRole('button', { name: 'Open secure form' }))
  fireEvent.change(screen.getByLabelText('Team or technical account that owns it'), {
    target: { value: owner },
  })
  fireEvent.change(screen.getByLabelText('KBC_TOKEN'), { target: { value } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
}

describe('AppSecretOfferCard', () => {
  it('saves a service token with its owner and then offers the redeploy', async () => {
    const client = {
      appSecrets: vi.fn().mockResolvedValue({ secrets: [] }),
      setAppSecret: vi.fn().mockResolvedValue({
        name: 'KBC_TOKEN',
        updated_at: '2026-11-20T08:00:00Z',
        redeploy_required: true,
      }),
      deployApp: vi.fn().mockResolvedValue({}),
    } as unknown as SettingsChangesClient
    await renderCard(client)
    fill('HR team', 'storage-token-1')
    await screen.findByRole('button', { name: 'Redeploy now' })
    expect(client.setAppSecret).toHaveBeenCalledWith(card, {
      value: 'storage-token-1',
      tokenKind: 'service',
      tokenOwner: 'HR team',
    })
    fireEvent.click(screen.getByRole('button', { name: 'Redeploy now' }))
    await waitFor(() => expect(client.deployApp).toHaveBeenCalledWith(card))
    expect(await screen.findByText(/Deploy started/)).toBeTruthy()
  })

  it('shows a refused owner at its field', async () => {
    const client = {
      appSecrets: vi.fn().mockResolvedValue({ secrets: [] }),
      setAppSecret: vi
        .fn()
        .mockRejectedValue(new ApiError('x', 422, [], 'token_owner_contains_secret')),
      deployApp: vi.fn(),
    } as unknown as SettingsChangesClient
    await renderCard(client)
    fill('storage-token-1', 'storage-token-1')
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'This field holds the token itself. Type who owns the token, such as a team or a technical account.',
    )
    expect(client.deployApp).not.toHaveBeenCalled()
  })
})
