import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'

const PATH = '/admin/artifact-data-approvals'

const approval = (id: string, name: string, extra: object) => ({
  id,
  artifact_id: 'a1',
  artifact_title: 'Revenue board',
  person: { user_id: id, name, email: `${id}@example.com` },
  account: { user_id: 'svc', name: 'Reporting account', email: null },
  tables: [{ id: 't1', name: 'sales' }],
  state: 'valid',
  reason: null,
  can_revoke: true,
  decided_by: 'Ada',
  decided_at: '2026-11-20T10:00:00Z',
  ends_at: null,
  ...extra,
})

afterEach(() => vi.unstubAllGlobals())

function mount() {
  const bootstrap: Bootstrap = {
    user: { id: '1', email: 'admin@example.com', name: 'Ada', is_admin: true },
    csrf_token: 'csrf-test',
    instance: { name: 'Acme Analyst', brand: 'Agnes' },
    route: PATH,
    routes: [{ path: PATH, spa: true, section_tabs: [] }],
  }
  const api = createApiClient('csrf-test', 'http://localhost')
  const router = createAppRouter(bootstrap, api, createMemoryHistory({ initialEntries: [PATH] }))
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
}

it('lists approvals with why one no longer holds, and revokes one', async () => {
  const posts: { path: string; body: unknown }[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const { pathname } = new URL(req.url)
    if (req.method === 'POST') posts.push({ path: pathname, body: await req.json() })
    const body =
      req.method === 'POST'
        ? { id: 'ada_1', changed: true }
        : {
            data: [
              approval('ada_1', 'Carol', {}),
              approval('ada_2', 'Dave', {
                state: 'not_valid',
                reason: 'owner_changed',
                can_revoke: false,
                artifact_title: null,
              }),
            ],
            has_more: false,
            next_cursor: null,
          }
    return new Response(JSON.stringify(body), {
      headers: { 'Content-Type': 'application/json' },
    })
  })
  mount()
  await screen.findByText('Carol')
  expect(screen.getByText('The artifact has a new owner')).toBeVisible()
  expect(screen.getByText('Not shared with you')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Actions for Carol' }))
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Revoke…' }))
  const dialog = within(await screen.findByRole('dialog'))
  await userEvent.type(dialog.getByRole('textbox'), 'left the project')
  await userEvent.click(dialog.getByRole('button', { name: 'Revoke approval' }))
  await waitFor(() =>
    expect(posts).toEqual([
      { path: `/api${PATH}/ada_1/revoke`, body: { reason: 'left the project' } },
    ]),
  )
})

it('reaches the next page, after a page with nothing in it too', async () => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const cursor = new URL(new Request(input, init).url).searchParams.get('cursor')
    const page =
      cursor === 'c2'
        ? { data: [approval('ada_2', 'Dave', { ends_at: '2026-11-25T12:30:00Z' })] }
        : cursor === 'c1'
          ? { data: [approval('ada_1', 'Carol', {})], next_cursor: 'c2' }
          : { data: [], next_cursor: 'c1' }
    return new Response(
      JSON.stringify({ next_cursor: null, ...page, has_more: 'next_cursor' in page }),
      { headers: { 'Content-Type': 'application/json' } },
    )
  })
  mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Load more' }))
  await screen.findByText('Carol')
  await userEvent.click(await screen.findByRole('button', { name: 'Load more' }))
  expect(await screen.findByText('Dave')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull()
  expect(screen.getByText(/^Until /).tagName).toBe('TIME')
})
