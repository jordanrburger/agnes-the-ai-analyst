import { renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { shownSession, useHistoryPaintedReport, useSessionReport } from './paneReports'

const BASE = {
  chatId: 's1',
  lookingForMain: false,
  threadKnown: true,
  isTopic: false,
  ownThread: true,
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

  it('keeps a chat with an agent that has no thread of its own in the address', () => {
    expect(
      shownSession({ ...BASE, ownThread: false, liveSessionId: null, conversationSettled: false }),
    ).toEqual({ sessionId: 's1', pinned: true })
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
  it('reports every change of the shown conversation once', () => {
    const report = vi.fn()
    const { rerender } = renderHook(({ shown }) => useSessionReport('a1', shown, report), {
      initialProps: { shown: { sessionId: 's1', pinned: true } as ReturnType<typeof shownSession> },
    })
    rerender({ shown: { sessionId: 's1', pinned: true } })
    rerender({ shown: null })
    rerender({ shown: { sessionId: null, pinned: false } })
    expect(report.mock.calls).toEqual([
      ['s1', true],
      [null, false],
    ])
  })

  it('says the history is painted after the transcript paints', async () => {
    const report = vi.fn()
    const { rerender } = renderHook(
      ({ painted }) => useHistoryPaintedReport('s1', painted, report),
      { initialProps: { painted: false } },
    )
    expect(report).not.toHaveBeenCalled()
    rerender({ painted: true })
    await waitFor(() => expect(report).toHaveBeenCalledTimes(1))
  })
})
