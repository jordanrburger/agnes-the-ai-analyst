import { afterEach, describe, expect, it } from 'vitest'
import type { ChatMessage, TranscriptItem } from '../chat/model'
import { defaultAgentChatPath } from './returnParams'
import { markSignInStarted, returnedSignIn, signInMessage, takeSignIn } from './signInReturn'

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

describe('sign-in return', () => {
  afterEach(() => {
    window.sessionStorage.clear()
    window.history.replaceState(null, '', '/')
  })

  it('continues once after a sign-in this tab started from the card', () => {
    markSignInStarted('chat-1', 'linear')
    returnedWith('?session=chat-1&connected=linear')
    expect(returnedSignIn('chat-1')).toBe('linear')
    expect(signInMessage([message(offer('linear'))], 'chat-1', 'linear')).toContain('Linear')
    expect(
      signInMessage([message(offer('linear'))], 'chat-1', 'linear', 'Linear for Sales'),
    ).toContain('Linear for Sales')
    expect(takeSignIn('chat-1', 'linear')).toBe(true)
    expect(takeSignIn('chat-1', 'linear')).toBe(false)
    expect(returnedSignIn('chat-1')).toBeNull()
  })

  it('ignores a return link nobody started and a conversation that moved on', () => {
    returnedWith('?session=chat-1&connected=linear')
    expect(returnedSignIn('chat-1')).toBeNull()
    const reply: ChatMessage = { id: 'm-user', role: 'user', parts: [{ type: 'text', text: 'ok' }] }
    expect(signInMessage([message(offer('linear')), message(reply)], 'chat-1', 'linear')).toBeNull()
    expect(signInMessage([message(offer('slack'))], 'chat-1', 'linear')).toBeNull()
  })

  it('keeps the conversation and the sign-in result when a default-agent link moves to chat', () => {
    expect(defaultAgentChatPath('?open=agnes&session=chat-1&connected=linear&attached=1')).toBe(
      '/chat?session=chat-1&connected=linear&attached=1',
    )
    expect(defaultAgentChatPath('?open=agnes')).toBe('/chat')
  })
})
