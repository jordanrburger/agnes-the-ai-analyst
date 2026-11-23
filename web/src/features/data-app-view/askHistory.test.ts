import { beforeEach, describe, expect, it } from 'vitest'
import { readAskChats, rememberAskChat } from './askHistory'

describe('askHistory', () => {
  beforeEach(() => window.localStorage.clear())

  it('remembers a chat once, newest first, with a short title', () => {
    let chats = readAskChats('app')
    expect(chats).toEqual([])
    chats = rememberAskChat('app', chats, 'a', '  Why   did margin drop?  ')
    chats = rememberAskChat('app', chats, 'b', 'x'.repeat(100))
    chats = rememberAskChat('app', chats, 'a', 'again')
    expect(chats.map((chat) => chat.id)).toEqual(['b', 'a'])
    expect(chats[1]?.title).toBe('Why did margin drop?')
    expect(chats[0]?.title).toHaveLength(60)
    expect(readAskChats('app')).toEqual(chats)
    expect(readAskChats('other')).toEqual([])
  })
})
