import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { ArtifactShareDialog } from './ArtifactShareDialog'
import { artifactDetailApi, type ArtifactDetail, type PageContext } from './api'

const json = (body: unknown, status = 200) => Response.json(body, { status })
const artifact = {
  id: 'a1',
  title: 'Board',
  visibility: 'instance',
  instance_audience: 'shared',
  share_generation: 1,
  url: 'https://reader.example.test/a1',
} as ArtifactDetail
const context = {
  level: 'admin',
  is_page_admin: true,
  public_links: true,
  owner_label: 'Olga',
  reach: { who: { text: '' } },
} as unknown as PageContext
const ANN = { user_id: 'u1', email: 'ann@example.test', name: 'Ann', level: 'read' }
const BO = { user_id: 'u2', email: 'bo@example.test', name: 'Bo', level: 'read' }

let allowed: string[]
let tables: { tables: { id: string; name: string }[]; fingerprint: string } | null
let writes: { path: string; body: Record<string, unknown> }[]
let refuse: Response | null

beforeEach(() => {
  allowed = []
  tables = { tables: [{ id: 't1', name: 'sales' }], fingerprint: 'fp1' }
  writes = []
  refuse = null
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const path = new URL(req.url).pathname
    const users = [ANN, BO].map((u) => ({
      ...u,
      data_approval: allowed.includes(u.user_id) ? { id: `ap-${u.user_id}` } : null,
    }))
    if (path.endsWith('/outcome'))
      return json({
        shared_data: true,
        refused: null,
        blockers: [],
        data_tables: tables,
        people: users.map((u) => ({
          user_id: u.user_id,
          email: u.email,
          disposition: 'unchanged',
          effective_level: 'read',
          data: allowed.includes(u.user_id) ? 'will_see_data' : 'needs_data_approval',
          approved_by: allowed.includes(u.user_id) ? 'Alice' : null,
        })),
      })
    if (req.method !== 'GET') {
      const body = (await req.json()) as Record<string, unknown>
      writes.push({ path, body })
      if (refuse) return refuse
      if (path.endsWith('/revoke')) allowed = []
      else
        allowed = ((body.approve_data ?? []) as { user_id: string }[]).map((entry) => entry.user_id)
      return json({ resource_type: 'artifact', resource_id: 'a1', users, share_generation: 1 })
    }
    if (path === '/api/artifacts/a1') return json(artifact)
    if (path.endsWith('/page-context')) return json(context)
    if (path === '/api/sharing/groups') return json([])
    if (path === '/api/sharing/artifact/a1')
      return json({
        resource_type: 'artifact',
        resource_id: 'a1',
        group_ids: [],
        users,
        share_generation: 1,
      })
    return json({ detail: 'unhandled' }, 500)
  })
})
afterEach(() => vi.unstubAllGlobals())

function mount() {
  const api = createApiClient('csrf', 'http://localhost')
  const onClose = vi.fn()
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ArtifactShareDialog
        open
        api={api}
        client={artifactDetailApi(api)}
        artifact={artifact}
        context={context}
        brand="Agnes"
        requests={[]}
        onClose={onClose}
        onMoreOptions={() => undefined}
      />
    </QueryClientProvider>,
  )
  return onClose
}

it('lets an admin allow one waiting person without other changes, then revoke it', async () => {
  const onClose = mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Allow data…' }))
  expect(await screen.findByText(/reads from 1 table: sales/)).toBeVisible()
  await userEvent.click(screen.getByRole('checkbox', { name: 'Bo' }))
  await userEvent.click(screen.getByRole('button', { name: 'Allow data' }))
  expect(await screen.findByText('1 person can now see the numbers.')).toBeVisible()
  expect(writes[0]?.body).toMatchObject({
    approve_data: [{ user_id: 'u2', ends_at: null }],
    expected_tables: 'fp1',
    expected_share_generation: 1,
    users: [
      { email: 'ann@example.test', level: 'read' },
      { email: 'bo@example.test', level: 'read' },
    ],
  })
  await userEvent.click(
    await screen.findByRole('button', { name: 'Revoke the data approval of Bo' }),
  )
  await userEvent.click(await screen.findByRole('button', { name: 'Revoke approval' }))
  await waitFor(() => expect(screen.queryByText(/Data allowed by/)).toBeNull())
  expect(writes[1]?.path).toBe('/api/admin/artifact-data-approvals/ap-u2/revoke')
  expect(onClose).not.toHaveBeenCalled()
})

it('keeps Share open when the decision is dismissed or refused', async () => {
  const onClose = mount()
  await userEvent.click(await screen.findByRole('button', { name: 'Allow data…' }))
  await userEvent.keyboard('{Escape}')
  await waitFor(() => expect(screen.queryByText('Allow the live data?')).toBeNull())
  refuse = json({ detail: { error: 'data_tables_changed', message: 'raw' } }, 409)
  await userEvent.click(await screen.findByRole('button', { name: 'Allow data…' }))
  await userEvent.click(screen.getByRole('checkbox', { name: 'Ann' }))
  await userEvent.click(screen.getByRole('button', { name: 'Allow data' }))
  expect(await screen.findByText(/changed while you decided/)).toBeVisible()
  expect(onClose).not.toHaveBeenCalled()
})

it('offers nothing to a person who may not decide', async () => {
  tables = null
  mount()
  const dialog = within(await screen.findByRole('dialog'))
  expect((await dialog.findAllByText('Needs data approval')).length).toBe(2)
  expect(dialog.queryByRole('button', { name: 'Allow data…' })).toBeNull()
})
