import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { chatApi } from './api'
import { useAgentConversation } from './useAgentConversation'

const render = (agentConversations: () => Promise<unknown>) => {
  const client = { agentConversations: vi.fn(agentConversations) } as unknown as ReturnType<
    typeof chatApi
  >
  const queryClient = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return renderHook(() => useAgentConversation(client, 'close-checker', 'older-1', true), {
    wrapper,
  })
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
    const { result } = render(async () => Promise.reject(new Error('500')))
    await new Promise((resolve) => setTimeout(resolve, 30))
    expect(result.current.settled).toBe(false)
  })
})
