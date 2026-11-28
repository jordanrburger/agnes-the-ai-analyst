import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ChatConnectionsClient, ConnectionCard } from './api'
import { ConnectionOfferCard } from './ConnectionOfferCard'

const base: ConnectionCard = {
  kind: 'connect',
  name: 'Google Calendar',
  source_id: 'gcal',
  agent_id: 'a1',
  agent_name: 'Agnes',
  session_id: 's1',
  href: '/api/mcp/sources/gcal/oauth/authorize?origin=chat&session=s1',
  redirect: true,
  attach: false,
  admin: false,
  owner: false,
}

afterEach(() => window.history.replaceState(null, '', '/'))

describe('ConnectionOfferCard', () => {
  it('shows the connection as connected after the sign-in returns', async () => {
    window.history.replaceState(null, '', '/agents?open=a1&connected=gcal')
    const card = vi
      .fn()
      .mockResolvedValueOnce(base)
      .mockResolvedValue({ ...base, kind: 'ready', href: null, redirect: false })
    const client = { card } as unknown as ChatConnectionsClient
    const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 60_000 } } })
    render(
      <QueryClientProvider client={queryClient}>
        <ConnectionOfferCard card={base} client={client} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Google Calendar is connected')).toBeTruthy()
  })
})
