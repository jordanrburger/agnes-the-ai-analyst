import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { chatApi } from './api'
import { intentOf } from './discussLink'
import { DATA_APP_START_FALLBACK } from './errorCopy'
import { useDiscussStart } from './useDiscussStart'

const toastMock = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
}))
vi.mock('../../patterns/toast', () => ({ toast: toastMock }))

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })

const start = (createStatus: number, created: Record<string, unknown> = { id: 'chat-9' }) => {
  const posts: unknown[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    if (req.method === 'POST') {
      posts.push(await req.json())
      return createStatus === 200
        ? json(created)
        : json({ detail: 'could not create it' }, createStatus)
    }
    return json([])
  })
  const api = createApiClient('csrf', 'http://localhost')
  const onOpen = vi.fn()
  const onClearLink = vi.fn()
  const intent = intentOf({ data_app: 'sales' })
  const queryClient = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  renderHook(
    () =>
      useDiscussStart({
        api,
        client: chatApi(api),
        brand: 'Agnes',
        intent,
        onOpen,
        onClearLink,
        onNewChat: vi.fn(),
        pin: vi.fn(),
        queue: vi.fn(),
        generation: () => 0,
      }),
    { wrapper },
  )
  return { posts, onOpen, onClearLink, queryClient }
}

beforeEach(() => {
  Object.values(toastMock).forEach((fn) => fn.mockReset())
})
afterEach(() => vi.unstubAllGlobals())

describe('data app discuss link', () => {
  it('keeps the created session subject for the empty chat', async () => {
    const subject = { kind: 'data_app', title: 'Sales', url: '/apps/detail/sales' }
    const { onOpen, queryClient } = start(200, { id: 'chat-9', subject })
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('chat-9'))
    expect(queryClient.getQueryData(['chat', 'created-subject', 'chat-9'])).toEqual(subject)
  })

  it('creates the data-app-discuss session, opens it and clears the link', async () => {
    const { posts, onOpen, onClearLink } = start(200)
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('chat-9'))
    expect(posts).toEqual([
      {
        surface: 'web',
        memory_off: false,
        profile: 'data-app-discuss',
        profile_context: { data_app_slug: 'sales' },
      },
    ])
    expect(onClearLink).not.toHaveBeenCalled()
  })

  it('says why it failed, clears the link and never opens', async () => {
    const { onOpen, onClearLink } = start(500)
    await waitFor(() => expect(onClearLink).toHaveBeenCalled())
    expect(toastMock.error).toHaveBeenCalledWith(DATA_APP_START_FALLBACK)
    expect(onOpen).not.toHaveBeenCalled()
  })
})
