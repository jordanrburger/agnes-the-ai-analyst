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

const shell = (file: string) =>
  new Response(`<html><head><script type="module" src="${file}"></script></head></html>`, {
    status: 200,
    headers: { 'Content-Type': 'text/html' },
  })

describe('the editor after the server was updated', () => {
  let script: HTMLScriptElement

  beforeEach(() => {
    script = document.createElement('script')
    script.type = 'module'
    script.src = '/static/spa/assets/main-aaa.js'
    document.head.append(script)
  })
  afterEach(() => script.remove())

  function serve(servedFile: string) {
    const state = { saves: 0, shells: 0, puts: 0 }
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      if (input === '/') {
        state.shells += 1
        return shell(servedFile)
      }
      const req = new Request(input, init)
      const path = new URL(req.url).pathname
      if (req.method === 'PUT') {
        state.saves += 1
        state.puts += 1
        if (state.saves === 1)
          return json(
            { error: 'server_upgrading', detail: 'Agnes is upgrading.', retry_after: 1 },
            503,
          )
        return json({ ...copy, revision: 4 })
      }
      if (path === '/api/artifacts/working-copies/wc1') return json(copy)
      return json({ detail: { error: 'not_found' } }, 404)
    })
    return state
  }

  async function typeIntoTitle() {
    const client = createApiClient('csrf', 'http://localhost')
    render(
      <QueryClientProvider client={new QueryClient()}>
        <EditorPage client={client} workingCopyId="wc1" userId="u1" />
      </QueryClientProvider>,
    )
    const title = await screen.findByLabelText('Title')
    await waitFor(() => expect((title as HTMLInputElement).disabled).toBe(false))
    await userEvent.type(title, 'x')
  }

  it('offers a reload once a save that waited goes through and the page runs an older bundle', async () => {
    const state = serve('/static/spa/assets/main-bbb.js')
    await typeIntoTitle()
    const reload = await screen.findByRole('button', { name: 'Reload' }, { timeout: 8000 })
    expect(state.saves).toBe(2)
    await userEvent.click(reload)
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/artifacts/edit/wc1'))
    expect(state.puts).toBe(2)
  }, 20000)

  it('offers nothing when the server restarted but serves the same bundle', async () => {
    const state = serve('/static/spa/assets/main-aaa.js')
    await typeIntoTitle()
    await waitFor(() => expect(state.shells).toBe(1), { timeout: 8000 })
    expect(state.saves).toBe(2)
    expect(screen.queryByRole('button', { name: 'Reload' })).toBeNull()
  }, 20000)

  it('keeps checking the shell with a growing pause while it answers with a server error', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    let shells = 0
    let saves = 0
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      if (input === '/') {
        shells += 1
        return shells <= 2
          ? new Response('down', { status: 503 })
          : shell('/static/spa/assets/main-bbb.js')
      }
      const req = new Request(input, init)
      const path = new URL(req.url).pathname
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
    const advance = (ms: number) =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(ms)
      })
    try {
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
      await advance(1_100)
      expect(saves).toBe(2)
      expect(shells).toBe(1)
      expect(screen.queryByRole('button', { name: 'Reload' })).toBeNull()
      await advance(15_100)
      expect(shells).toBe(2)
      expect(screen.queryByRole('button', { name: 'Reload' })).toBeNull()
      await advance(30_100)
      expect(shells).toBe(3)
      expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy()
    } finally {
      vi.useRealTimers()
    }
  }, 20000)
})
