import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { artifactDetailApi } from '../artifact-detail/api'
import { GuestsDialog } from './GuestsDialog'

vi.mock('../../patterns/toast', async (original) => ({
  ...(await original<typeof import('../../patterns/toast')>()),
  toast: { success: vi.fn(), error: vi.fn() },
}))

let sent: Record<string, unknown> | null
let bootstrap: HTMLScriptElement

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  sent = null
  bootstrap = document.createElement('script')
  bootstrap.id = 'agnes-bootstrap'
  bootstrap.type = 'application/json'
  bootstrap.textContent = JSON.stringify({ switches: { unsaved_changes_guard: true } })
  document.body.append(bootstrap)
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const path = new URL(req.url).pathname
    if (path !== '/api/artifacts/a1/guests') return json({ detail: 'Not found' }, 404)
    if (req.method === 'POST') {
      sent = (await req.json()) as Record<string, unknown>
      return json(
        {
          id: 'agu_2',
          name: 'Bob',
          email: 'bob@example.org',
          role: 'read',
          status: 'live',
          invited_by: { id: 'u1', name: 'Editor' },
          created_at: '2026-11-14T10:00:00Z',
          expires_at: '2026-12-14T10:00:00Z',
          removed_at: null,
          last_sign_in_at: null,
        },
        201,
      )
    }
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
  })
})
afterEach(() => {
  bootstrap.remove()
  vi.unstubAllGlobals()
})

function mount() {
  const onClose = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <GuestsDialog
        client={artifactDetailApi(createApiClient('csrf-test', 'http://localhost'))}
        artifactId="a1"
        onClose={onClose}
      />
    </QueryClientProvider>,
  )
  return onClose
}

describe('GuestsDialog', () => {
  it('lets an Editor who is not the owner invite a guest, with no sharing controls, and close without a prompt after sending', async () => {
    const user = userEvent.setup()
    const onClose = mount()
    await user.type(await screen.findByLabelText('Email'), 'bob@example.org')
    await user.type(screen.getByLabelText('Name'), 'Bob')
    expect(screen.queryByText('General access')).toBeNull()
    expect(screen.queryByText('Add a group')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    expect(screen.getAllByText('Guests')).toHaveLength(1)
    await user.click(screen.getByRole('button', { name: 'Invite guest' }))
    await waitFor(() => expect(sent).not.toBeNull())
    expect(sent).toMatchObject({ email: 'bob@example.org', name: 'Bob', role: 'read', days: 30 })
    await waitFor(() => expect(screen.getByLabelText('Email')).toHaveValue(''))
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: 'Discard unsaved changes?' })).toBeNull()
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('asks before Done drops an invitation that was typed but not sent', async () => {
    const user = userEvent.setup()
    const onClose = mount()
    await user.type(await screen.findByLabelText('Email'), 'bob@example.org')
    await user.click(screen.getByRole('button', { name: 'Done' }))
    expect(await screen.findByRole('dialog', { name: 'Discard unsaved changes?' })).toBeVisible()
    expect(onClose).not.toHaveBeenCalled()
  })
})
