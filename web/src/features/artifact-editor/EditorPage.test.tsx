import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { EditorPage } from './EditorPage'

const navigate = vi.fn()
const switches: { artifact_agnes_panel?: boolean } = {}

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => navigate,
  useBlocker: () => ({ status: 'idle' }),
  useRouteContext: () => ({
    bootstrap: {
      instance: { brand: 'Agnes', brand_short: 'Agnes' },
      artifacts: { edit_prompt: 'Edit "{title}" ({url})' },
      switches,
    },
  }),
}))

const calls: string[] = []

function respond(revision: number, extra: Record<string, unknown> = {}) {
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
        ...extra,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } },
    )
  })
}

function open(stay = false) {
  const client = createApiClient('csrf', 'http://localhost')
  const queryClient = new QueryClient()
  render(
    <QueryClientProvider client={queryClient}>
      <EditorPage client={client} workingCopyId="wc1" userId="u1" stay={stay} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  calls.length = 0
  navigate.mockReset()
  delete switches.artifact_agnes_panel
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

describe('a whole-artifact draft with in-place editing on', () => {
  const whole = { markdown: 'Plain text\n', artifact_id: 'a1', page_id: null, draft_pages: [] }

  it('opens the artifact page to edit it there', async () => {
    switches.artifact_agnes_panel = true
    respond(2, whole)
    open()
    await waitFor(() =>
      expect(navigate).toHaveBeenCalledWith(
        expect.objectContaining({
          to: '/artifacts/$artifact_id',
          params: { artifact_id: 'a1' },
          search: { edit: true },
          replace: true,
        }),
      ),
    )
  })

  it('stays on the editor page when asked to', async () => {
    switches.artifact_agnes_panel = true
    respond(2, whole)
    open(true)
    await screen.findByRole('textbox', { name: 'Document' })
    expect(navigate).not.toHaveBeenCalled()
  })
})
