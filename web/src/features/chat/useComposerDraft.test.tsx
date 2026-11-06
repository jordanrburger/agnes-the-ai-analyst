import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { useComposerDraft } from './useComposerDraft'

const EMAIL = 'ana@example.com'
const savedKey = (chatId: string) => `agnes-chat-composer:${EMAIL}:${chatId}`

describe('useComposerDraft claim', () => {
  afterEach(() => sessionStorage.clear())

  it('keeps both drafts when the claimed conversation already has one', () => {
    sessionStorage.setItem(savedKey('c1'), 'Earlier draft')
    const { result } = renderHook(() => useComposerDraft(EMAIL, null))
    act(() => result.current.setValue('Typed while it opened'))
    act(() => result.current.claim('c1'))
    expect(sessionStorage.getItem(savedKey('c1'))).toBe('Earlier draft\n\nTyped while it opened')
    expect(sessionStorage.getItem(`agnes-chat-composer:${EMAIL}:new`)).toBeNull()
  })

  it('leaves a saved draft alone when nothing was typed', () => {
    sessionStorage.setItem(savedKey('c1'), 'Earlier draft')
    const { result } = renderHook(() => useComposerDraft(EMAIL, null))
    act(() => result.current.claim('c1'))
    expect(sessionStorage.getItem(savedKey('c1'))).toBe('Earlier draft')
  })
})
