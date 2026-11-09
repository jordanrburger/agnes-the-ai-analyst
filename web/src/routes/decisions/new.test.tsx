import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

let recorded: Record<string, unknown>[]
let searched: string[]

beforeEach(() => {
  recorded = []
  searched = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const asked = new Request(input, init)
    const url = new URL(asked.url)
    if (url.pathname === '/api/decisions' && asked.method === 'GET')
      return json({ items: [], has_more: false, decision_domain_ids: null, decision_domains: null })
    if (url.pathname === '/api/memory/domains') return json({ domains: [] })
    if (url.pathname === '/api/decisions/people') {
      searched.push(`${url.searchParams.get('q') ?? ''}|${url.searchParams.get('domain_id') ?? ''}`)
      return json({
        people: [{ id: 'u-tomas', name: 'Tomas Berg', email: 'tomas@example.com' }],
      })
    }
    if (url.pathname === '/api/decisions' && asked.method === 'POST') {
      recorded.push((await asked.json()) as Record<string, unknown>)
      return json({ id: 'd9', status: 'pending', decided_by_name: 'Tomas Berg' }, 201)
    }
    return json({ detail: `unhandled ${url.pathname}` }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const api = createApiClient('csrf-test', 'http://localhost')
  const bootstrap: Bootstrap = {
    user: { id: 'u-admin', email: 'admin@example.com', name: 'Ada Admin', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: path,
    routes: [{ path, spa: true }],
    switches: { plugins_destination: true, agents_inbox_next: false, knowledge: true },
  }
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [path] }))
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

describe('Record a decision', () => {
  it('defaults the decider to you and lets you pick someone else by name', async () => {
    mount('/decisions/new')
    const decider = await screen.findByRole('combobox', { name: 'Decided by' })
    expect(decider).toHaveValue('Ada Admin')
    expect(screen.queryByText(/user id/i)).not.toBeInTheDocument()

    await userEvent.type(screen.getByRole('textbox', { name: /Title/ }), 'Discount rule')
    await userEvent.type(screen.getByRole('textbox', { name: /Statement/ }), 'Deal desk approves.')
    await userEvent.clear(decider)
    await userEvent.type(decider, 'tom')
    await userEvent.click(await screen.findByRole('option', { name: /Tomas Berg/ }))
    await waitFor(() => expect(searched).toContain('tom|'))
    await userEvent.click(screen.getByRole('button', { name: 'Record decision' }))
    const dialog = await screen.findByRole('dialog', {
      name: 'Record this decision for someone else?',
    })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Record' }))
    await waitFor(() => expect(recorded).toHaveLength(1))
    expect(recorded[0]).toMatchObject({ decided_by_user_id: 'u-tomas', title: 'Discount rule' })
  })

  it('records it as yours without a second thought when you stay the decider', async () => {
    mount('/decisions/new')
    await screen.findByRole('combobox', { name: 'Decided by' })
    await userEvent.type(screen.getByRole('textbox', { name: /Title/ }), 'Fiscal year')
    await userEvent.type(screen.getByRole('textbox', { name: /Statement/ }), 'Starts in February.')
    await userEvent.click(screen.getByRole('button', { name: 'Record decision' }))
    expect(await screen.findByRole('dialog', { name: 'Record this decision?' })).toBeInTheDocument()
  })
})
