import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DataAppDetail } from '../data-app-detail/types'
import { CopyFromLiveNote, SECRETS_WARNING } from './CopyFromLiveDialog'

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
  env: JSON.stringify({ MODE: 'draft' }),
} as unknown as DataAppDetail

function stubServer(posted: unknown[], redeploy = false) {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const { pathname } = new URL(request.url)
    if (request.method === 'POST' && pathname.endsWith('/secrets/copy-from-live')) {
      posted.push(await request.json())
      return json({
        copied_variables: ['REGION'],
        copied_secrets: ['API_KEY'],
        skipped: [],
        redeploy_required: redeploy,
      })
    }
    if (request.method === 'POST' && pathname === '/api/data-apps/demo--zs/deploy') {
      posted.push({ deploy: await request.json() })
      return json({})
    }
    if (pathname === '/api/data-apps/demo/secrets')
      return json({
        secrets: [
          { name: 'API_KEY', updated_at: '2026-11-19T10:00:00Z' },
          { name: 'DB_PASS', updated_at: null },
        ],
      })
    if (pathname === '/api/data-apps/demo--zs/secrets')
      return json({ secrets: [{ name: 'DB_PASS', updated_at: null }] })
    if (pathname === '/api/data-apps/demo')
      return json({
        slug: 'demo',
        env: JSON.stringify({ MODE: 'live', REGION: 'eu' }),
      })
    return json({}, 404)
  })
}

afterEach(() => vi.unstubAllGlobals())

function mount(onRestart = () => undefined) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <CopyFromLiveNote
        api={createApiClient('csrf', 'http://localhost')}
        app={draft}
        onRestart={onRestart}
      />
    </QueryClientProvider>,
  )
}

describe('CopyFromLiveNote', () => {
  it('counts what the draft lacks and copies the ticked names', async () => {
    const posted: unknown[] = []
    stubServer(posted)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <CopyFromLiveNote api={createApiClient('csrf', 'http://localhost')} app={draft} />
      </QueryClientProvider>,
    )
    expect(
      await screen.findByText("The live app has 1 variables and 1 secrets this draft doesn't."),
    ).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Copy from live' }))
    expect(await screen.findByText(SECRETS_WARNING)).toBeTruthy()
    await userEvent.click(screen.getAllByRole('button', { name: 'Copy from live' }).at(-1)!)
    await waitFor(() => expect(posted).toEqual([{ variables: ['REGION'], secrets: ['API_KEY'] }]))
  })

  it('offers to restart the draft when the copy needs it', async () => {
    const posted: unknown[] = []
    stubServer(posted, true)
    const onRestart = vi.fn()
    mount(onRestart)
    await userEvent.click(await screen.findByRole('button', { name: 'Copy from live' }))
    await userEvent.click(
      (await screen.findAllByRole('button', { name: 'Copy from live' })).at(-1)!,
    )
    expect(await screen.findByText('Copied. The draft uses them after it restarts.')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Restart the draft' }))
    await waitFor(() => expect(posted.at(-1)).toEqual({ deploy: { mode: 'dev' } }))
    expect(onRestart).toHaveBeenCalled()
  })
})
