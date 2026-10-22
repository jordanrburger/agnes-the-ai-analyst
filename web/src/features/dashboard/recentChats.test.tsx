import { afterEach, describe, expect, it } from 'vitest'
import { recentChats } from './HomeAsk'
import { personalSuggestions } from './model'

afterEach(() => {
  window.agnesSessionsSeen = null
})

describe('recentChats', () => {
  it('carries the rail list answered flag through to the Pick up suggestion', async () => {
    window.agnesSessionsSeen = {
      at: Date.now(),
      promise: Promise.resolve([
        {
          id: 'waiting',
          title: 'Which accounts churned last quarter',
          message_count: 1,
          answered: false,
        },
        {
          id: 'done',
          title: 'Price check on Northwind partner discounts',
          message_count: 2,
          answered: true,
        },
      ]),
    }
    const chats = await recentChats()
    expect(chats.map((chat) => [chat.id, chat.answered])).toEqual([
      ['waiting', false],
      ['done', true],
    ])
    const pickUp = personalSuggestions({ pins: [], results: [], chats }).find(
      (suggestion) => suggestion.kind === 'chat',
    )
    expect(pickUp?.href).toBe('/chat?session=done')
  })
})
