import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { EditorPage } from './EditorPage'

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useRouteContext: () => ({
    bootstrap: {
      instance: { brand_short: 'Agnes' },
      artifacts: { edit_prompt: 'Edit "{title}" ({url})' },
    },
  }),
}))

const calls: string[] = []

function respond(revision: number) {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    calls.push(`${req.method} ${new URL(req.url).pathname}`)
    if (req.method === 'DELETE') return new Response(null, { status: 204 })
    return new Response(
      JSON.stringify({
        id: 'wc1',
        title: 'Page',
        markdown: 'Text with a &copy; code\n',
        mode: 'document',
        revision,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    )
  })
}

function open() {
  const client = createApiClient('csrf', 'http://localhost')
  const queryClient = new QueryClient()
  render(
    <QueryClientProvider client={queryClient}>
      <EditorPage client={client} workingCopyId="wc1" userId="u1" />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  calls.length = 0
})
afterEach(() => vi.unstubAllGlobals())

describe('a refused working copy', () => {
  it('is deleted when it was never saved', async () => {
    respond(1)
    open()
    await screen.findByText(/Edit it with Agnes instead/)
    await waitFor(() => expect(calls).toContain('DELETE /api/artifacts/working-copies/wc1'))
  })

  it('is kept when it has saved edits', async () => {
    respond(3)
    open()
    await screen.findByText(/Edit it with Agnes instead/)
    expect(calls.some((c) => c.startsWith('DELETE'))).toBe(false)
  })
})
