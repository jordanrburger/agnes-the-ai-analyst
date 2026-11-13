import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { artifactDetailApi } from './api'
import { GuestsSection } from './GuestsSection'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const ADA = {
  id: 'agu_1',
  name: 'Ada Lovelace',
  email: 'ada@example.org',
  role: 'read',
  status: 'live',
  invited_by: { id: 'u1', name: 'Owner' },
  created_at: '2026-11-01T10:00:00Z',
  expires_at: '2026-12-01T10:00:00Z',
  removed_at: null,
  last_sign_in_at: null,
}

function listing(overrides: Record<string, unknown> = {}) {
  return {
    guests: [ADA],
    invite_unavailable: null,
    update_unavailable: null,
    comments_visible: true,
    default_days: 30,
    max_days: 365,
    ...overrides,
  }
}

beforeEach(() => {
  handlers.clear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
})

function mount() {
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <GuestsSection
        client={artifactDetailApi(createApiClient('csrf-test', 'http://localhost'))}
        artifactId="a1"
      />
    </QueryClientProvider>,
  )
}

describe('GuestsSection', () => {
  it('lists guests and warns in the invite form that guests see the discussion and reads are recorded', async () => {
    handlers.set('GET /api/artifacts/a1/guests', () => json(listing()))
    mount()
    expect(await screen.findByText(/Ada Lovelace/)).toBeTruthy()
    expect(screen.getByText(/including earlier and resolved threads/)).toBeTruthy()
    expect(screen.getByText(/the read is recorded under their name/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Invite guest' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Guests' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Invite a guest' })).toBeTruthy()
  })

  it('keeps an ended invitation quiet: no status mark, the end said in its line', async () => {
    handlers.set('GET /api/artifacts/a1/guests', () =>
      json(listing({ guests: [{ ...ADA, status: 'expired' }] })),
    )
    mount()
    expect(await screen.findByText(/access ended/)).toBeTruthy()
    expect(screen.queryByText('Expired')).toBeNull()
    expect(screen.queryByText('Removed')).toBeNull()
  })

  it('disables role and extend with the reason while changes are refused, but still lets you remove', async () => {
    const reason = 'An artifact with live data cannot have guests.'
    handlers.set('GET /api/artifacts/a1/guests', () =>
      json(
        listing({
          invite_unavailable: { code: 'artifact_live_data', message: reason },
          update_unavailable: { code: 'artifact_live_data', message: reason },
        }),
      ),
    )
    mount()
    const extend = await screen.findByRole('button', { name: /Extend 30 days/ })
    expect(extend.hasAttribute('disabled') || extend.getAttribute('aria-disabled') === 'true').toBe(
      true,
    )
    expect(screen.getAllByText(new RegExp(reason)).length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: 'Remove' })).toBeTruthy()
  })

  it('without email only inviting is unavailable: role and extend stay usable', async () => {
    handlers.set('GET /api/artifacts/a1/guests', () =>
      json(
        listing({
          invite_unavailable: {
            code: 'smtp_not_configured',
            message: 'This instance cannot send email, so it cannot invite guests.',
          },
        }),
      ),
    )
    mount()
    const extend = await screen.findByRole('button', { name: /Extend 30 days/ })
    expect(extend.hasAttribute('disabled')).toBe(false)
    expect(screen.queryByRole('button', { name: 'Invite guest' })).toBeNull()
  })

  it('hides the invite form and says why when inviting is unavailable', async () => {
    handlers.set('GET /api/artifacts/a1/guests', () =>
      json(
        listing({
          guests: [],
          invite_unavailable: {
            code: 'smtp_not_configured',
            message: 'This instance cannot send email, so it cannot invite guests.',
          },
        }),
      ),
    )
    mount()
    expect(await screen.findByText(/cannot send email/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Invite guest' })).toBeNull()
    expect(screen.getByText('No guests yet.')).toBeTruthy()
  })

  it('shows a failed state with Try again when the list cannot load', async () => {
    handlers.set('GET /api/artifacts/a1/guests', () =>
      json({ detail: { error: 'boom', message: 'Down' } }, 500),
    )
    mount()
    expect(await screen.findByRole('button', { name: 'Try again' })).toBeTruthy()
  })

  it('asks before removing a guest and removes only after the confirm', async () => {
    const user = userEvent.setup()
    const removed = vi.fn()
    handlers.set('GET /api/artifacts/a1/guests', () => json(listing()))
    handlers.set('DELETE /api/artifacts/a1/guests/agu_1', () => {
      removed()
      return new Response(null, { status: 204 })
    })
    mount()
    await user.click(await screen.findByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('Remove Ada Lovelace?')).toBeTruthy()
    expect(removed).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Remove guest' }))
    await waitFor(() => expect(removed).toHaveBeenCalledTimes(1))
  })

  it('shows a refused invitation email at the email field', async () => {
    const user = userEvent.setup()
    handlers.set('GET /api/artifacts/a1/guests', () => json(listing({ guests: [] })))
    handlers.set('POST /api/artifacts/a1/guests', () =>
      json({ detail: { error: 'invalid_email', message: 'enter a valid email address' } }, 422),
    )
    mount()
    await user.type(await screen.findByLabelText('Email'), 'not-an-email')
    await user.type(screen.getByLabelText('Name'), 'Bob')
    await user.click(screen.getByRole('button', { name: 'Invite guest' }))
    expect(await screen.findByRole('alert')).toBeTruthy()
  })
})
