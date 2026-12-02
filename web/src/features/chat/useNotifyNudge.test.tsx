import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LONG_RUN_MS } from './notifyOffer'
import { useNotifyNudge } from './useNotifyNudge'

vi.mock('./shellBridge', () => ({
  telegramBot: () => '',
  browserNotifyOfferable: () => true,
}))

interface Props {
  chatId: string | null
  turnInFlight: boolean
  answerStarted?: boolean
}

const setup = (initialProps: Props = { chatId: 'c1', turnInFlight: true }) => {
  const queries = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queries}>{children}</QueryClientProvider>
  )
  return renderHook(
    (props: Props) => useNotifyNudge({ ...props, client: { telegramLinked: async () => false } }),
    { initialProps, wrapper },
  )
}

describe('useNotifyNudge', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it.each([
    ['TEAG-1339-next-turn', { chatId: 'c1', turnInFlight: true }],
    ['TEAG-1339-other-chat', { chatId: 'c2', turnInFlight: false }],
  ])('drops the finished-while-away offer once the chat moves on (%s)', (_id, next) => {
    const hook = setup()
    act(() => vi.advanceTimersByTime(LONG_RUN_MS))
    hook.rerender({ chatId: 'c1', turnInFlight: false })
    expect(hook.result.current).not.toBeNull()
    hook.rerender(next)
    hook.rerender({ chatId: 'c1', turnInFlight: false })
    expect(hook.result.current).toBeNull()
  })

  it('times only an answer that started, and keeps the offer while a follow-up is sent', () => {
    const hook = setup({ chatId: 'c1', turnInFlight: true, answerStarted: false })
    act(() => vi.advanceTimersByTime(LONG_RUN_MS * 2))
    expect(hook.result.current).toBeNull()
    hook.rerender({ chatId: 'c1', turnInFlight: true, answerStarted: true })
    act(() => vi.advanceTimersByTime(LONG_RUN_MS))
    expect(hook.result.current).not.toBeNull()
    hook.rerender({ chatId: 'c1', turnInFlight: true, answerStarted: false })
    hook.rerender({ chatId: 'c1', turnInFlight: true, answerStarted: true })
    expect(hook.result.current).not.toBeNull()
  })
})
