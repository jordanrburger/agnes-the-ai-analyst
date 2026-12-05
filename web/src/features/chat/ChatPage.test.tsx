import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { chatApi, type PickerAgent } from './api'
import { usePaneMainConversation } from './ChatPage'

const response = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })

const missing = () => response([])
const conversation = (id: string) => response({ session_id: id })
const listed = (id: string, agent = 'sales') =>
  response([{ session_id: id, agent_id: agent, agent_slug: agent }])

const deferred = () => {
  let resolve!: (response: Response) => void
  const promise = new Promise<Response>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

const mount = (
  handle: (request: Request) => Response | Promise<Response>,
  profile: PickerAgent = { id: 'sales', is_default: false },
  profilePending = false,
) => {
  const requests: { method: string; path: string }[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    requests.push({ method: request.method, path: new URL(request.url).pathname })
    return handle(request)
  })
  const onOpen = vi.fn()
  const client = chatApi(createApiClient('csrf-test', 'http://localhost'))
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client: queryClient }, children)
  const hook = renderHook(
    ({ agentRef, profilePending }) =>
      usePaneMainConversation({
        client,
        chatId: null,
        agentRef,
        conversations: true,
        profiles: true,
        profilePending,
        profile,
        onOpen,
      }),
    { initialProps: { agentRef: 'sales', profilePending }, wrapper },
  )
  return { ...hook, requests, onOpen }
}

afterEach(() => vi.unstubAllGlobals())

describe('embedded agent conversation startup', () => {
  it('opens an existing conversation while profile metadata is still pending', async () => {
    const { onOpen, requests } = mount(() => listed('existing-sales'), undefined, true)
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('existing-sales'))
    expect(requests).toEqual([{ method: 'GET', path: '/api/v1/agent-conversations' }])
  })

  it('ensures and opens a missing conversation before any message is sent', async () => {
    const { onOpen, requests, rerender } = mount(
      (request) => (request.method === 'GET' ? missing() : conversation('main-sales')),
      undefined,
      true,
    )
    await waitFor(() => expect(requests).toHaveLength(1))
    await act(async () => undefined)
    expect(requests).toEqual([{ method: 'GET', path: '/api/v1/agent-conversations' }])
    expect(onOpen).not.toHaveBeenCalled()
    rerender({ agentRef: 'sales', profilePending: false })
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('main-sales'))
    expect(requests).toEqual([
      { method: 'GET', path: '/api/v1/agent-conversations' },
      { method: 'POST', path: '/api/v1/agents/sales/conversation' },
    ])
  })

  it.each([
    ['forbidden', { id: 'sales', is_default: false }, 403, 'permission_denied'],
    ['default agent', { id: 'sales', is_default: true }, 404, 'conversation_not_found'],
    [
      'paused agent',
      { id: 'sales', is_default: false, status: 'paused' },
      404,
      'conversation_not_found',
    ],
  ])('does not ensure for %s', async (_name, profile, status, detail) => {
    const { result, onOpen, requests } = mount(
      () => (status === 403 ? response({ detail }, status) : missing()),
      profile as PickerAgent,
      status === 403,
    )
    await waitFor(() => expect(result.current).toBe(false))
    expect(requests).toEqual([{ method: 'GET', path: '/api/v1/agent-conversations' }])
    expect(onOpen).not.toHaveBeenCalled()
  })

  it('looks the conversation up again after the server was briefly unavailable', async () => {
    let calls = 0
    const { onOpen, requests } = mount(() => {
      calls += 1
      return calls === 1 ? response({ detail: 'unavailable' }, 503) : listed('main-sales')
    })
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('main-sales'), { timeout: 3000 })
    expect(requests.filter((r) => r.method === 'GET')).toHaveLength(2)
  })

  it('shares a pending lookup with the agent switched to', async () => {
    const held = deferred()
    const { rerender, requests, onOpen } = mount(() => held.promise)
    await waitFor(() => expect(requests).toHaveLength(1))
    rerender({ agentRef: 'other', profilePending: false })
    await act(async () => held.resolve(listed('main-other', 'other')))
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('main-other'))
    expect(onOpen.mock.calls).toEqual([['main-other']])
    expect(requests).toEqual([{ method: 'GET', path: '/api/v1/agent-conversations' }])
  })

  it('ignores a stale creation after switching agents', async () => {
    const held = deferred()
    const { rerender, requests, onOpen } = mount((request) => {
      if (request.method === 'GET') return missing()
      return new URL(request.url).pathname.includes('/other/')
        ? conversation('main-other')
        : held.promise
    })
    await waitFor(() => expect(requests).toHaveLength(2))
    rerender({ agentRef: 'other', profilePending: false })
    await waitFor(() => expect(onOpen).toHaveBeenCalledWith('main-other'))
    await act(async () => held.resolve(conversation('main-sales')))
    expect(onOpen.mock.calls).toEqual([['main-other']])
    expect(requests.filter((r) => r.method === 'POST')).toHaveLength(2)
  })

  it('does not ensure after the pane unmounts while its lookup is pending', async () => {
    const held = deferred()
    const { unmount, requests, onOpen } = mount(() => held.promise)
    await waitFor(() => expect(requests).toHaveLength(1))
    unmount()
    await act(async () => held.resolve(missing()))
    expect(requests).toHaveLength(1)
    expect(onOpen).not.toHaveBeenCalled()
  })
})
