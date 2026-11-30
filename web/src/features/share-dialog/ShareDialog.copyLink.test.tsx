import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { copyText } from '../../patterns/useCopy'
import { ShareDialog } from './ShareDialog'

vi.mock('../../patterns/useCopy', async (original) => ({
  ...(await original<typeof import('../../patterns/useCopy')>()),
  copyText: vi.fn(async () => true),
}))

const GROUPS = [
  { id: 'everyone', name: 'Everyone (workspace)', is_everyone: true },
  { id: 'g_fin', name: 'Finance', is_everyone: false },
  { id: 'g_ops', name: 'Sales Ops', is_everyone: false },
]

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })

beforeEach(() => {
  vi.mocked(copyText).mockClear()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const { pathname } = new URL(new Request(input, init).url)
    if (pathname === '/api/sharing/groups') return json(GROUPS)
    if (pathname === '/api/sharing/data_app/sales')
      return json({ resource_type: 'data_app', resource_id: 'sales', group_ids: ['g_fin'] })
    return new Response('{}', { status: 404 })
  })
})

afterEach(() => vi.unstubAllGlobals())

const mount = () =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <ShareDialog
        api={createApiClient('', 'http://localhost')}
        request={{
          resourceType: 'data_app',
          resourceId: 'sales',
          title: 'Sales',
          linkUrl: 'http://localhost/apps/sales',
          instanceName: 'Agnes',
        }}
        onClose={() => undefined}
        onSaved={() => undefined}
        onDeclinesSeen={() => undefined}
      />
    </QueryClientProvider>,
  )

const copiedMessage = () => vi.mocked(copyText).mock.calls.at(-1)?.[1]?.copied

describe('Copy link in the share dialog', () => {
  it('names the saved audience', async () => {
    mount()
    await screen.findByText('Finance')
    await userEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(copiedMessage()).toBe('Link copied. Current access: You and Finance.')
  })

  it('keeps naming the saved audience and says the draft is not saved', async () => {
    mount()
    await screen.findByText('Finance')
    await userEvent.click(await screen.findByRole('combobox'))
    await userEvent.click(await screen.findByRole('option', { name: 'Sales Ops' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
    await userEvent.click(screen.getByRole('button', { name: 'Copy link' }))
    expect(copiedMessage()).toBe(
      'Link copied. Current access: You and Finance. Your sharing changes are not saved.',
    )
  })
})
