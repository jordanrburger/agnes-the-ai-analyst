import { beforeEach, describe, expect, it } from 'vitest'
import { forgetAskChat, readAskChats, rememberAskChat } from './askHistory'

describe('askHistory', () => {
  beforeEach(() => window.localStorage.clear())

  it('remembers a chat once, newest first, with a short title', () => {
    let chats = readAskChats('app', 'u@example.com')
    expect(chats).toEqual([])
    chats = rememberAskChat('app', 'u@example.com', chats, 'a', '  Why   did margin drop?  ')
    chats = rememberAskChat('app', 'u@example.com', chats, 'b', 'x'.repeat(100))
    chats = rememberAskChat('app', 'u@example.com', chats, 'a', 'again')
    expect(chats.map((chat) => chat.id)).toEqual(['b', 'a'])
    expect(chats[1]?.title).toBe('Why did margin drop?')
    expect(chats[0]?.title).toHaveLength(60)
    expect(readAskChats('app', 'u@example.com')).toEqual(chats)
    expect(readAskChats('other', 'u@example.com')).toEqual([])
    expect(readAskChats('app', 'someone@example.com')).toEqual([])
  })

  it('forgets one chat and keeps the rest', () => {
    let chats = rememberAskChat('app', 'u@example.com', [], 'a', 'one')
    chats = rememberAskChat('app', 'u@example.com', chats, 'b', 'two')
    chats = forgetAskChat('app', 'u@example.com', chats, 'a')
    expect(chats.map((chat) => chat.id)).toEqual(['b'])
    expect(readAskChats('app', 'u@example.com').map((chat) => chat.id)).toEqual(['b'])
  })
})
