import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { EditorPage } from './EditorPage'

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useBlocker: () => ({ status: 'idle' }),
  useRouteContext: () => ({
    bootstrap: { instance: { brand_short: 'Agnes' }, artifacts: { edit_prompt: 'Edit' } },
  }),
}))

const assign = vi.fn()

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })

const stamp = '2026-01-01T00:00:00Z'

const copy = {
  id: 'wc1',
  title: 'Doc',
  markdown: '# Doc\n',
  mode: 'document',
  revision: 3,
  created_at: stamp,
  updated_at: stamp,
}

beforeEach(() => {
  assign.mockReset()
  vi.stubGlobal('location', { ...window.location, assign })
})
afterEach(() => vi.unstubAllGlobals())

describe('the editor after the server was updated', () => {
  it.each([{ baselineFails: false }, { baselineFails: true }])(
    'offers a reload to the new version once a save that waited goes through (starting build unreadable: $baselineFails)',
    async ({ baselineFails }) => {
      let versionCalls = 0
      let saves = 0
      const requests: string[] = []
      vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = new Request(input, init)
        const path = new URL(req.url).pathname
        requests.push(`${req.method} ${path}`)
        if (path === '/api/version') {
          versionCalls += 1
          if (baselineFails && versionCalls === 1) return json({ detail: 'down' }, 503)
          return json({
            version: '1',
            build_tag: versionCalls > 1 ? 'b2' : 'b1',
            deployed_at: `${stamp}${versionCalls}`,
          })
        }
        if (req.method === 'PUT') {
          saves += 1
          if (saves === 1)
            return json(
              { error: 'server_upgrading', detail: 'Agnes is upgrading.', retry_after: 1 },
              503,
            )
          return json({ ...copy, revision: 4 })
        }
        if (path === '/api/artifacts/working-copies/wc1') return json(copy)
        return json({ detail: { error: 'not_found' } }, 404)
      })
      const client = createApiClient('csrf', 'http://localhost')
      render(
        <QueryClientProvider client={new QueryClient()}>
          <EditorPage client={client} workingCopyId="wc1" userId="u1" />
        </QueryClientProvider>,
      )
      const title = await screen.findByLabelText('Title')
      await waitFor(() => expect((title as HTMLInputElement).disabled).toBe(false))
      expect(screen.queryByRole('button', { name: 'Reload' })).toBeNull()
      await userEvent.type(title, 'x')
      const reload = await screen.findByRole('button', { name: 'Reload' }, { timeout: 8000 })
      expect(saves).toBe(2)
      await userEvent.click(reload)
      await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/edit/wc1'))
      expect(requests.filter((r) => r === 'PUT /api/artifacts/working-copies/wc1').length).toBe(2)
    },
    20000,
  )
})

describe('the starting build when the editor could not read it', () => {
  afterEach(() => vi.useRealTimers())

  it('does not take a build read after saving was interrupted as the starting build', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    let versionCalls = 0
    let saves = 0
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      const path = new URL(req.url).pathname
      if (path === '/api/version') {
        versionCalls += 1
        if (versionCalls === 1) return json({ detail: 'down' }, 503)
        return json({ version: '1', build_tag: 'b2', deployed_at: stamp })
      }
      if (req.method === 'PUT') {
        saves += 1
        if (saves === 1)
          return json(
            { error: 'server_upgrading', detail: 'Agnes is upgrading.', retry_after: 30 },
            503,
          )
        return json({ ...copy, revision: 4 })
      }
      if (path === '/api/artifacts/working-copies/wc1') return json(copy)
      return json({ detail: { error: 'not_found' } }, 404)
    })
    const advance = (ms: number) =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(ms)
      })
    const client = createApiClient('csrf', 'http://localhost')
    render(
      <QueryClientProvider client={new QueryClient()}>
        <EditorPage client={client} workingCopyId="wc1" userId="u1" />
      </QueryClientProvider>,
    )
    await advance(300)
    await advance(300)
    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Docx' } })
    await advance(1_600)
    expect(saves).toBe(1)
    await advance(16_000)
    expect(versionCalls).toBe(1)
    await advance(20_000)
    expect(saves).toBe(2)
    await advance(100)
    expect(versionCalls).toBe(2)
    expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy()
  }, 20000)
})
