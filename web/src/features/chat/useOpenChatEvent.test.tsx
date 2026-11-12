import { renderHook } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { OPEN_CHAT_EVENT, useOpenChatEvent } from './useOpenChatEvent'

const pick = (id: string) => {
  const event = new CustomEvent(OPEN_CHAT_EVENT, { cancelable: true, detail: { id } })
  return { event, notCancelled: document.dispatchEvent(event) }
}

describe('global search opens a conversation in place', () => {
  it('claims the event so global search does not reload the page', () => {
    const onOpen = vi.fn()
    const { unmount } = renderHook(() => useOpenChatEvent(onOpen))
    expect(pick('s-42').notCancelled).toBe(false)
    expect(onOpen).toHaveBeenCalledWith('s-42')
    unmount()
    expect(pick('s-43').notCancelled).toBe(true)
  })
})
