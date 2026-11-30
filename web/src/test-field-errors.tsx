import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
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

const RAW_SERVER_TEXT = /[{}[\]]|"detail"|\bloc\b/

const CONTROLS = 'input:not([type="hidden"]), textarea, select'

function isFieldAlert(alert: HTMLElement, control: HTMLElement): boolean {
  const group = alert.parentElement
  return group !== null && group.contains(control) && group.querySelectorAll(CONTROLS).length === 1
}

function isUnderAnyField(alert: HTMLElement): boolean {
  return alert.parentElement?.querySelectorAll(CONTROLS).length === 1
}

export function alertsAt(control: HTMLElement): HTMLElement[] {
  return screen.queryAllByRole('alert').filter((alert) => isFieldAlert(alert, control))
}

function readable(alert: HTMLElement) {
  expect(alert.textContent?.trim()).not.toBe('')
  expect(alert.textContent).not.toMatch(RAW_SERVER_TEXT)
}

export async function expectAtField(control: HTMLElement) {
  const [alert] = await waitFor(() => {
    const found = alertsAt(control)
    expect(found).toHaveLength(1)
    return found
  })
  if (alert) readable(alert)
}

export async function expectFormLevel() {
  const alert = await waitFor(() => {
    const found = screen.queryAllByRole('alert').find((el) => !isUnderAnyField(el))
    expect(found).toBeDefined()
    return found
  })
  if (alert) readable(alert)
  expect(screen.queryAllByRole('alert').filter(isUnderAnyField)).toEqual([])
}
