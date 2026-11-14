import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { artifactDetailApi } from '../artifact-detail/api'
import { GuestsDialog } from './GuestsDialog'

beforeEach(() => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    if (req.method === 'GET' && new URL(req.url).pathname === '/api/artifacts/a1/guests')
      return new Response(
        JSON.stringify({
          data: [],
          has_more: false,
          next_cursor: null,
          invite_unavailable: null,
          update_unavailable: null,
          comments_visible: true,
          default_days: 30,
          max_days: 365,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 })
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
})

describe('GuestsDialog', () => {
  it('lets an Editor who is not the owner invite guests, with no sharing controls', async () => {
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <GuestsDialog
          client={artifactDetailApi(createApiClient('csrf-test', 'http://localhost'))}
          artifactId="a1"
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Invite a guest')).toBeVisible()
    expect(screen.getByText('Guests')).toBeVisible()
    expect(screen.queryByText('General access')).toBeNull()
    expect(screen.queryByText('Add a group')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
  })
})
