import { describe, expect, it } from 'vitest'
import { settleAgainstRows, type PendingSubmit } from './pendingSubmits'

const pending = (id: string, text: string): PendingSubmit => ({
  id,
  text,
  afterMessageId: null,
  unsent: false,
})

describe('pending submits after a reload', () => {
  it('drops submits the server stored, by id first and then by text in order', () => {
    const rest = settleAgainstRows(
      [
        pending('a', 'first'),
        { ...pending('e', 'again'), admission: true },
        pending('b', 'again'),
        pending('c', 'again'),
        pending('d', 'lost'),
      ],
      [
        { id: 'r1', role: 'user', content: 'first', client_msg_id: 'a' },
        { id: 'r2', role: 'user', content: 'again' },
        { id: 'r3', role: 'user', content: 'lost', sender_email: 'someone@else' },
        { id: 'r4', role: 'assistant', content: 'again' },
      ],
      'me@here',
    )
    expect(rest.map((s) => s.id)).toEqual(['e', 'c', 'd'])
  })
})
