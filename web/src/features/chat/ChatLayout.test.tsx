import { act, render } from '@testing-library/react'
import { useEffect } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ChatLayout } from './ChatLayout'

const mediaQuery = () => {
  const listeners = new Set<() => void>()
  const media = {
    matches: false,
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }
  vi.stubGlobal('matchMedia', () => media)
  return (matches: boolean) =>
    act(() => {
      media.matches = matches
      for (const listener of listeners) listener()
    })
}

describe('ChatLayout', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('keeps the conversation mounted when the frame crosses the phone width', () => {
    const setPhone = mediaQuery()
    const mounted = vi.fn()
    const Conversation = () => {
      useEffect(() => mounted(), [])
      return <p>Conversation</p>
    }
    render(
      <ChatLayout side={null} sideOpen={false}>
        <Conversation />
      </ChatLayout>,
    )
    setPhone(true)
    setPhone(false)
    expect(mounted).toHaveBeenCalledTimes(1)
  })
})
