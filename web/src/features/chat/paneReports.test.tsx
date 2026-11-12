import { renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  shownSession,
  useHeaderShownReport,
  useHistoryPaintedReport,
  useSessionReport,
} from './paneReports'

const BASE = {
  chatId: 's1',
  lookingForMain: false,
  threadKnown: true,
  isTopic: false,
  conversationSettled: true,
  readOnly: false,
  liveSessionId: 's1',
}

describe('shownSession', () => {
  it('reports the live conversation as not pinned and an earlier one as pinned', () => {
    expect(shownSession(BASE)).toEqual({ sessionId: 's1', pinned: false })
    expect(shownSession({ ...BASE, liveSessionId: 's2' })).toEqual({
      sessionId: 's1',
      pinned: true,
    })
    expect(shownSession({ ...BASE, isTopic: true, conversationSettled: false })).toEqual({
      sessionId: 's1',
      pinned: true,
    })
  })

  it('reports a new chat once the main conversation lookup is over', () => {
    expect(shownSession({ ...BASE, chatId: null, lookingForMain: true })).toBeNull()
    expect(shownSession({ ...BASE, chatId: null })).toEqual({ sessionId: null, pinned: false })
  })

  it('waits until the thread kind and the conversation list are known', () => {
    expect(shownSession({ ...BASE, threadKnown: false })).toBeNull()
    expect(shownSession({ ...BASE, conversationSettled: false })).toBeNull()
  })
})

describe('pane reports to the Agents page', () => {
  const post = vi.fn()
  beforeEach(() => {
    post.mockReset()
    vi.spyOn(window, 'parent', 'get').mockReturnValue({ postMessage: post } as unknown as Window)
  })
  afterEach(() => vi.restoreAllMocks())

  it('says the header is shown once the agent is known', () => {
    const { rerender } = renderHook(({ id }) => useHeaderShownReport(id), {
      initialProps: { id: null as string | null },
    })
    expect(post).not.toHaveBeenCalled()
    rerender({ id: 'a1' })
    expect(post).toHaveBeenCalledWith(
      { type: 'agnes:agent-header-shown', agentId: 'a1' },
      window.location.origin,
    )
  })

  it('reports every change of the shown conversation once', () => {
    const { rerender } = renderHook(({ shown }) => useSessionReport('a1', shown), {
      initialProps: { shown: { sessionId: 's1', pinned: true } as ReturnType<typeof shownSession> },
    })
    rerender({ shown: { sessionId: 's1', pinned: true } })
    rerender({ shown: null })
    rerender({ shown: { sessionId: null, pinned: false } })
    expect(post.mock.calls.map(([message]) => message)).toEqual([
      { type: 'agnes:agent-conversation-session', agentId: 'a1', sessionId: 's1', pinned: true },
      { type: 'agnes:agent-conversation-session', agentId: 'a1', sessionId: null, pinned: false },
    ])
  })

  it('says the history is painted after the transcript paints', async () => {
    const { rerender } = renderHook(({ painted }) => useHistoryPaintedReport('s1', painted), {
      initialProps: { painted: false },
    })
    rerender({ painted: true })
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith(
        { type: 'agnes:history-painted', chatId: 's1' },
        window.location.origin,
      ),
    )
  })
})
