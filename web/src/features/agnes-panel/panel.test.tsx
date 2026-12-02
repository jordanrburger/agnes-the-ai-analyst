import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { useAgnesPanel, type AgnesPanelOptions } from './panel'

afterEach(() => vi.unstubAllGlobals())

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })

function setup() {
  const asked: string[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const url = new URL(request.url)
    if (url.pathname === '/api/chat/sessions' && request.method === 'GET') return json([])
    if (url.pathname === '/api/chat/sessions') {
      asked.push(request.method)
      return json({ id: 'new', ws_url: 'ws://127.0.0.1:9/new?ticket=first' })
    }
    return json({})
  })
  const options: AgnesPanelOptions = {
    id: 'a1',
    on: true,
    active: true,
    brand: 'Agnes',
    ideas: [],
    version: 3,
    editing: true,
    copyBase: null,
    passage: null,
    onClearPassage: vi.fn(),
    held: true,
  }
  const api = createApiClient('csrf', 'http://localhost')
  const hook = renderHook((props: AgnesPanelOptions) => useAgnesPanel(api, props), {
    initialProps: options,
  })
  return { hook, options, asked }
}

it('keeps a message sent while Agnes is still changing the page and sends it when she is done', async () => {
  const { hook, options, asked } = setup()
  let accepted = false
  await act(async () => {
    accepted = await hook.result.current.send('Change “8%” to “9%”')
  })
  expect(accepted).toBe(true)
  render(<>{hook.result.current.panel?.footer}</>)
  expect(
    screen.getByText(/Agnes is still making the last change. Your message is sent when it’s done./),
  ).toBeTruthy()
  expect(asked).toEqual([])
  hook.rerender({ ...options, held: false })
  await waitFor(() => expect(asked).toEqual(['POST']))
})
