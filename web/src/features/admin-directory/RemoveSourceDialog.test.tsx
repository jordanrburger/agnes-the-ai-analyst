import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { toast } from '../../patterns/toast'
import { RemoveSourceDialog } from './RemoveSourceDialog'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('RemoveSourceDialog', () => {
  it('says how many leave, then names who left', async () => {
    const calls: { method: string; path: string }[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({
        method: init?.method ?? 'GET',
        path: new URL(String(input), 'http://localhost').pathname,
      })
      return new Response(
        JSON.stringify({
          source: 'lms',
          plan_id: 'p1',
          removed_count: 3,
          removed_emails: ['a@x.io', 'b@x.io', 'c@x.io'],
          removed_truncated: false,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      )
    })
    const success = vi.spyOn(toast, 'success').mockImplementation(() => undefined as never)
    const onClose = vi.fn()
    const queryClient = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <RemoveSourceDialog source="lms" people={3} onClose={onClose} />
      </QueryClientProvider>,
    )
    expect(screen.getByText(/3 people depart with the grace period/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Remove lms' }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(calls[0]).toMatchObject({ method: 'DELETE', path: '/api/admin/directory/sources/lms' })
    expect(String(success.mock.calls[0]?.[0])).toContain('a@x.io, b@x.io, c@x.io')
  })

  it('says a SCIM source drops its token and cannot be reverted from History', () => {
    const queryClient = new QueryClient()
    render(
      <QueryClientProvider client={queryClient}>
        <RemoveSourceDialog source="idp" people={2} scim onClose={vi.fn()} />
      </QueryClientProvider>,
    )
    expect(screen.getByText(/2 people depart with the grace period/)).toBeInTheDocument()
    expect(screen.getByText(/its token/)).toBeInTheDocument()
    expect(screen.getByText(/cannot be reverted from History/)).toBeInTheDocument()
  })
})
