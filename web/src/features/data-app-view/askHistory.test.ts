import { describe, expect, it } from 'vitest'
import { ASK_TABS, askChatList, hasOlderAskChats } from './askHistory'

const SAVED = [
  { id: 'c2', title: 'Why did cash drop in October?', agent_id: 'a1' },
  { id: 'c1', title: null, agent_id: null },
]

describe('askChatList', () => {
  it('lists the saved conversations newest first, with a fallback title', () => {
    expect(askChatList(SAVED, [], new Set())).toEqual([
      { id: 'c2', title: 'Why did cash drop in October?', agentId: 'a1' },
      { id: 'c1', title: 'Question', agentId: null },
    ])
  })

  it('shows a conversation that was just started before the server lists it', () => {
    const list = askChatList(
      SAVED,
      [{ id: 'c3', title: '  What   was EBITDA? ', agentId: 'a2' }],
      new Set(),
    )
    expect(list[0]).toEqual({ id: 'c3', title: 'What was EBITDA?', agentId: 'a2' })
  })

  it('hides a conversation as soon as it is archived', () => {
    const list = askChatList(SAVED, [], new Set(['c2']))
    expect(list.map((chat) => chat.id)).toEqual(['c1'])
  })

  it('drops the page context older titles were cut from', () => {
    const list = askChatList(
      [{ id: 'c9', title: 'About the app “CFO Daily OS — Financials” (data_app id…' }],
      [],
      new Set(),
    )
    expect(list[0]?.title).toBe('Question about Financials')
  })

  it('drops the page context when the app name has quotes of its own', () => {
    const list = askChatList(
      [
        {
          id: 'q1',
          title: 'About the app “Cashflow “Actuals”” (data_app id: cf) Why did cash drop?',
        },
        { id: 'q2', title: 'About the app “A “B” C” (data_app id: a)' },
      ],
      [],
      new Set(),
    )
    expect(list.map((chat) => chat.title)).toEqual(['Why did cash drop?', 'Question about A “B” C'])
  })

  it('shows the newest tabs and says when older conversations were left out', () => {
    const many = Array.from({ length: ASK_TABS + 1 }, (_, i) => ({ id: `c${i}`, title: `Q${i}` }))
    expect(askChatList(many, [], new Set())).toHaveLength(ASK_TABS)
    expect(hasOlderAskChats(many)).toBe(true)
    expect(hasOlderAskChats(many.slice(0, ASK_TABS))).toBe(false)
  })

  it('falls back to the place when an older title was cut inside the page context', () => {
    const list = askChatList(
      [
        { id: 't1', title: 'About the app “CFO Daily OS — Financials” (data_app i…' },
        { id: 't2', title: 'About the app “CFO Daily OS — Monthly financials and cash…' },
      ],
      [],
      new Set(),
    )
    expect(list.map((chat) => chat.title)).toEqual([
      'Question about Financials',
      'Question about Monthly financials and cash…',
    ])
  })

  it('keeps a parenthesis that belongs to the question', () => {
    const list = askChatList(
      [
        { id: 'p1', title: 'About the app “Revenue” (Q4 cash flow?)' },
        {
          id: 'p2',
          title: 'About the app “Revenue” (data_app id: rev) What about Q4 (cash flow)?',
        },
      ],
      [],
      new Set(),
    )
    expect(list.map((chat) => chat.title)).toEqual([
      'About the app “Revenue” (Q4 cash flow?)',
      'What about Q4 (cash flow)?',
    ])
  })
})
