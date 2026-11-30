import { afterEach, describe, expect, it } from 'vitest'
import type { ChatMessage, TranscriptItem } from '../chat/model'
import { claimSignInReturn, signInReturn } from './signInReturn'

const offer = (sourceId: string): ChatMessage => ({
  id: 'm-agent',
  role: 'assistant',
  parts: [
    {
      type: 'tool',
      tool: 'mcp__agnes-foundation__connection_offer',
      tool_use_id: 't1',
      state: 'output-available',
      args: {},
      result: {
        status: 'shown',
        connection_card: {
          kind: 'connect',
          name: 'Linear',
          session_id: 'chat-1',
          source_id: sourceId,
        },
      },
    },
  ],
})

const message = (m: ChatMessage): TranscriptItem => ({ kind: 'message', message: m })

const returnedWith = (query: string) => window.history.replaceState(null, '', `/chat${query}`)

describe('signInReturn', () => {
  afterEach(() => {
    window.sessionStorage.clear()
    window.history.replaceState(null, '', '/')
  })

  it('tells the agent once when the person comes back signed in from its card', () => {
    returnedWith('?session=chat-1&connected=linear')
    const found = signInReturn([message(offer('linear'))], 'chat-1')
    expect(found?.text).toBe('I signed in to Linear. Please continue.')
    expect(claimSignInReturn(found!.key)).toBe(true)
    expect(claimSignInReturn(found!.key)).toBe(false)
  })

  it('stays quiet once the conversation moved on, or for another chat or source', () => {
    returnedWith('?session=chat-1&connected=linear')
    const reply: ChatMessage = { id: 'm-user', role: 'user', parts: [{ type: 'text', text: 'ok' }] }
    expect(signInReturn([message(offer('linear')), message(reply)], 'chat-1')).toBeNull()
    expect(signInReturn([message(offer('linear'))], 'chat-2')).toBeNull()
    expect(signInReturn([message(offer('slack'))], 'chat-1')).toBeNull()
    returnedWith('?session=chat-1&connect_source=linear&connect_error=denied')
    expect(signInReturn([message(offer('linear'))], 'chat-1')).toBeNull()
  })
})
