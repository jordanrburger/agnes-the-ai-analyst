import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DataAppDetail } from '../data-app-detail/types'
import { DraftJobs } from './DraftJobs'

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const draft = {
  slug: 'demo--zs',
  parent_slug: 'demo',
  is_draft: true,
  can_edit: true,
  owner_email: 'owner@example.com',
  owner_name: 'Olga Owner',
} as unknown as DataAppDetail

const live = {
  slug: 'demo',
  service_account: { id: 'sa1', name: 'Sync bot', active: true },
} as unknown as DataAppDetail

const run = {
  id: 'r1',
  job: 'sync',
  status: 'failed',
  started_at: '2026-11-20T10:00:00Z',
  finished_at: '2026-11-20T10:00:05Z',
  exit_code: 3,
  summary: 'no rows',
  triggered_by: 'u1',
  triggered_by_email: 'owner@example.com',
  deployment_id: null,
  timeout_s: 600,
}

function stubServer(posted: string[], last: unknown = null, params?: unknown, bodies?: unknown[]) {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const { pathname } = new URL(request.url)
    if (request.method === 'POST' && pathname === '/api/data-apps/demo--zs/jobs/sync/runs') {
      posted.push(pathname)
      bodies?.push(await request.json())
      return json({ ...run, status: 'running', exit_code: null, summary: '' }, 202)
    }
    if (pathname === '/api/data-apps/demo--zs/jobs/sync/runs/r1')
      return json({ ...run, log_tail: 'Traceback\nValueError: no rows\n', container_name: 'c' })
    if (pathname === '/api/data-apps/demo--zs/jobs')
      return json({
        enabled: true,
        has_more: false,
        data: [
          {
            name: 'sync',
            command: 'python sync.py',
            schedule: 'every 15m',
            schedule_words: 'Every 15 minutes',
            timeout_s: 600,
            applies_after_publish: true,
            last_run: last,
            ...(params ? { params } : {}),
          },
        ],
      })
    return json({}, 404)
  })
}

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <DraftJobs api={createApiClient('csrf', 'http://localhost')} app={draft} liveApp={live} />
    </QueryClientProvider>,
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('DraftJobs', () => {
  it('asks before a draft run and shows its result', async () => {
    const posted: string[] = []
    stubServer(posted, run)
    mount()
    expect(
      await screen.findByText(
        "Preview reads data as Olga Owner, the app's owner. Live runs as Sync bot.",
      ),
    ).toBeTruthy()
    expect(await screen.findByText('Exit code 3')).toBeTruthy()
    expect(await screen.findByText(/ValueError: no rows/)).toBeTruthy()
    expect(screen.getByText('The schedule applies after you publish.')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Run in draft' }))
    expect(await screen.findByText('Run sync in the draft?')).toBeTruthy()
    expect(screen.getByText('Anything it sends outside Agnes happens for real.')).toBeTruthy()
    expect(posted).toEqual([])
    await userEvent.click(screen.getAllByRole('button', { name: 'Run in draft' }).at(-1)!)
    await waitFor(() => expect(posted).toEqual(['/api/data-apps/demo--zs/jobs/sync/runs']))
  })

  it('asks for the params of a job that takes them and sends them', async () => {
    const posted: string[] = []
    const bodies: unknown[] = []
    const schema = { type: 'object', properties: { day: { type: 'string' } }, required: ['day'] }
    stubServer(posted, null, schema, bodies)
    mount()
    await userEvent.click(await screen.findByRole('button', { name: 'Run in draft' }))
    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByText(/Anything it sends outside Agnes happens for real\./),
    ).toBeTruthy()
    await userEvent.type(within(dialog).getByRole('textbox'), 'monday')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Run in draft' }))
    await waitFor(() => expect(bodies).toEqual([{ params: { day: 'monday' } }]))
  })

  it('does nothing when Cancel is pressed', async () => {
    const posted: string[] = []
    stubServer(posted)
    mount()
    await userEvent.click(await screen.findByRole('button', { name: 'Run in draft' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(posted).toEqual([])
  })
})
