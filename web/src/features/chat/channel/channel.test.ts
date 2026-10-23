import { describe, expect, it } from 'vitest'
import { ApiError } from '../../../api/errors'
import type { ChannelMessage } from './channelApi'
import { lockCodeOf, postErrorText, systemText } from './channelCopy'
import { newDividerOf } from './divider'
import { earlierLabel, markTarget, stateMoved, type Feed } from './feed'
import { insertMention, splitMentions } from './mentions'
import { pollDelay } from './poll'
import { freshUnreadFrom, initialNewFrom, rememberUnreadFrom } from './unreadFrom'

const message = (seq: number, author: string | null, kind = 'person'): ChannelMessage => ({
  id: `m${seq}`,
  thread_id: 't',
  seq,
  author_kind: kind,
  author_user_id: author,
  author_name: null,
  body: 'hi',
  mentions_agent: false,
  turn_id: null,
  created_at: '2026-10-23T08:00:00Z',
})

const feed = (seqs: number[], readSeq: number): Feed => ({
  messages: seqs.map((seq) => message(seq, 'u2')),
  fetchedTo: Math.max(...seqs),
  readSeq,
  closed: false,
  turn: null,
})

describe('channel feed math', () => {
  it('marks read only up to what is seen and contiguous from the read position', () => {
    expect(markTarget(feed([4, 5, 6], 3), 5)).toBe(5)
    expect(markTarget(feed([4, 5, 7], 3), 9)).toBe(5)
    expect(markTarget(feed([6, 7], 3), 9)).toBe(0)
  })

  it('counts unread messages above the loaded window', () => {
    expect(earlierLabel(feed([10, 11], 4))).toBe('Load earlier messages (5 unread above)')
    expect(earlierLabel(feed([10, 11], 9))).toBe('Load earlier messages')
    expect(earlierLabel(feed([1, 2], 0))).toBeNull()
  })

  it('sees a moved thread by seq, closed flag or turn', () => {
    const base = feed([1, 2], 2)
    const idle = { last_seq: 2, read_seq: 2, thread_closed: false, source: 'server' as const }
    expect(stateMoved(base, idle)).toBe(false)
    expect(stateMoved(base, { ...idle, last_seq: 3 })).toBe(true)
    expect(stateMoved(base, { ...idle, thread_closed: true })).toBe(true)
    expect(
      stateMoved(base, {
        ...idle,
        turn: { id: 'x', actor_user_id: 'u', kind: 'ask', status: 'running' },
      }),
    ).toBe(true)
  })

  it('backs off polls and slows them in a hidden tab', () => {
    expect(pollDelay(true, 0, 0.5)).toBe(3000)
    expect(pollDelay(false, 0, 0.5)).toBe(15000)
    expect(pollDelay(true, 2, 0.5)).toBe(12000)
    expect(pollDelay(true, 9, 0.5)).toBe(60000)
  })
})

describe('new-since divider', () => {
  const now = new Date('2026-10-23T09:00:00Z')

  it('goes before the first message from someone else after the read position', () => {
    const list = [message(1, 'me'), message(2, 'u2'), message(3, 'u3')]
    const divider = newDividerOf(list, 1, 'me', now)
    expect(divider?.beforeSeq).toBe(2)
    expect([...(divider?.seqs ?? [])]).toEqual([2, 3])
    expect(divider?.label.startsWith('New since')).toBe(true)
  })

  it('ignores own and system messages and says when more is unread above', () => {
    expect(newDividerOf([message(2, 'me'), message(3, null, 'system')], 1, 'me', now)).toBeNull()
    const above = newDividerOf([message(9, 'u2')], 3, 'me', now)
    expect(above?.beforeSeq).toBeNull()
    expect(above?.label).toBe('New · more unread above')
  })

  it('remembers the older unread boundary only briefly', () => {
    const data = new Map<string, string>()
    const store = {
      getItem: (key: string) => data.get(key) ?? null,
      setItem: (key: string, value: string) => void data.set(key, value),
    }
    rememberUnreadFrom('t', 5, 1000, store)
    rememberUnreadFrom('t', 8, 1500, store)
    expect(freshUnreadFrom('t', 2000, store)).toBe(5)
    expect(freshUnreadFrom('t', 1000 + 3 * 60 * 1000, store)).toBeNull()
    expect(initialNewFrom(8, 5)).toBe(5)
    expect(initialNewFrom(8, null)).toBe(8)
  })
})

describe('channel copy', () => {
  it('turns system notes and post errors into sentences', () => {
    expect(systemText('turn_failed:lease_expired')).toBe(
      'The agent could not finish its answer: it took too long.',
    )
    expect(systemText('weird')).toBe("The agent's answer was not published.")
    const failure = new ApiError('x', 429, [], { code: 'concurrency_cap' })
    expect(postErrorText(failure, true)).toBe(
      'Your message was posted. You have too many agent runs going at once. Try again when one finishes.',
    )
    expect(postErrorText(new ApiError('x', 422, [], { code: 'message_empty' }), false)).toBe(
      'Write a message first.',
    )
  })

  it('locks the view on access codes but not when the message was stored', () => {
    expect(lockCodeOf(new ApiError('x', 403, [], { code: 'not_a_member' }))).toBe('not_a_member')
    const stored = {
      code: 'channel_sealed',
      message: {
        id: 'm',
        thread_id: 't',
        seq: 1,
        author_kind: 'person',
        body: 'b',
        created_at: 'c',
      },
    }
    expect(lockCodeOf(new ApiError('x', 409, [], stored))).toBeNull()
  })
})

describe('mentions', () => {
  const targets = new Map([
    ['dana', 'person' as const],
    ['helper', 'agent' as const],
  ])

  it('chips only handles that name a member or the agent', () => {
    expect(splitMentions('hi @dana and @nobody, ask @helper.', targets)).toEqual([
      { type: 'text', text: 'hi ' },
      { type: 'mention', handle: 'dana', target: 'person' },
      { type: 'text', text: ' and @nobody, ask ' },
      { type: 'mention', handle: 'helper', target: 'agent' },
      { type: 'text', text: '.' },
    ])
  })

  it('puts a picked handle where the typed token was', () => {
    expect(insertMention('hello @da', 'hello ', 'dana')).toEqual({
      value: 'hello @dana ',
      caret: 12,
    })
  })
})
