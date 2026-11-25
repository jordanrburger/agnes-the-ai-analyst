import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { PeopleEditor } from '../share-dialog/ShareDialog'
import { AccessExtras } from './AccessExtras'
import { artifactDetailApi, type ArtifactDetail } from './api'

const requests: string[] = []

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  requests.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const path = new URL(req.url).pathname
    requests.push(`${req.method} ${path}`)
    if (req.method === 'GET' && path === '/api/artifacts/a1/guests')
      return json({
        data: [],
        has_more: false,
        next_cursor: null,
        invite_unavailable: null,
        update_unavailable: null,
        comments_visible: true,
        default_days: 30,
        max_days: 365,
      })
    return json({})
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
})

const people: PeopleEditor = {
  people: [],
  add: () => undefined,
  setLevel: () => undefined,
  setEnds: () => undefined,
  remove: () => undefined,
  registerSave: () => undefined,
  dirty: false,
}

const artifact = { id: 'a1', visibility: 'private', content_kind: 'document' } as ArtifactDetail

function mount(guests: boolean, onGuestDraftChange: (dirty: boolean) => void = () => undefined) {
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <AccessExtras
        client={artifactDetailApi(createApiClient('csrf-test', 'http://localhost'))}
        artifact={artifact}
        brand="Agnes"
        publicLinks
        people={people}
        onDirtyChange={() => undefined}
        guests={guests}
        onGuestDraftChange={onGuestDraftChange}
      />
    </QueryClientProvider>,
  )
}

describe('AccessExtras guests', () => {
  it('shows the Guests section for an Editor while guests are on, and an unsaved invite counts as unsaved', async () => {
    const onGuestDraftChange = vi.fn()
    mount(true, onGuestDraftChange)
    expect(await screen.findByText('Invite a guest')).toBeVisible()
    expect(screen.getByText('Guests')).toBeVisible()
    await userEvent.type(screen.getByRole('textbox', { name: 'Email' }), 'ada@example.org')
    await waitFor(() => expect(onGuestDraftChange).toHaveBeenLastCalledWith(true))
  })

  it('hides the Guests section and never asks for guests otherwise', async () => {
    mount(false)
    await waitFor(() => expect(screen.queryByText('Guests')).toBeNull())
    expect(requests).not.toContain('GET /api/artifacts/a1/guests')
  })
})
