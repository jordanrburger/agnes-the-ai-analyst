import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import type { ReactElement } from 'react'
import { afterEach, beforeEach, expect, vi } from 'vitest'

type Handler = (req: Request) => Response | Promise<Response>

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function fieldRefusal(field: string, msg: string): Response {
  return json({ detail: [{ type: 'string_too_long', loc: ['body', field], msg, input: 'x' }] }, 422)
}

export function stubRoutes(): Map<string, Handler> {
  const handlers = new Map<string, Handler>()
  beforeEach(() => {
    handlers.clear()
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
      if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
      return handler(req)
    })
  })
  afterEach(() => vi.unstubAllGlobals())
  return handlers
}

export function renderWithQuery(ui: ReactElement) {
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {ui}
    </QueryClientProvider>,
  )
}

export async function expectAtField(control: HTMLElement, text: string | RegExp) {
  const message = await screen.findByText(text)
  expect(message.parentElement).toContainElement(control)
}
