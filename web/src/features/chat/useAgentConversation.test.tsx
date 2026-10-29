import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { chatApi } from './api'
import { useAgentConversation } from './useAgentConversation'

const render = (agentConversations: () => Promise<unknown>) => {
  const list = vi.fn(agentConversations)
  const client = { agentConversations: list } as unknown as ReturnType<typeof chatApi>
  const queryClient = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const hook = renderHook(() => useAgentConversation(client, 'close-checker', 'older-1', true), {
    wrapper,
  })
  return { ...hook, list }
}

describe('useAgentConversation', () => {
  it('is settled once the conversation list loads', async () => {
    const { result } = render(async () => ({
      live_session_id: 'live-1',
      items: [{ id: 'older-1', archived: false, live: false }],
    }))
    await waitFor(() => expect(result.current.settled).toBe(true))
    expect(result.current).toMatchObject({ readOnly: true, liveSessionId: 'live-1' })
  })

  it('stays unsettled when the conversation list fails, so nothing reports it as current', async () => {
    const { result, list } = render(async () => Promise.reject(new Error('500')))
    await waitFor(() => expect(list).toHaveBeenCalled())
    await act(() => list.mock.results[0]?.value.catch(() => undefined))
    expect(result.current.settled).toBe(false)
  })
})
