import { describe, expect, it } from 'vitest'
import { agentMessageBody, exchangeMessages, exchangePlan } from './agentExchange'
import type { MessagePart, ToolPart, TranscriptItem } from './model'

const FRAME =
  'Message from agent "TEAG3109 Probe". Reply with message_agent(to="TEAG3109 Probe") when an answer is expected.'

const user = (id: string, text: string, senderAgent?: { id: string; name: string }) =>
  ({
    kind: 'message',
    message: { id, role: 'user', parts: [{ type: 'text', text }], senderAgent },
  }) as TranscriptItem

const assistant = (id: string, parts: MessagePart[]) =>
  ({ kind: 'message', message: { id, role: 'assistant', parts } }) as TranscriptItem

const sent = (id: string, message: string): ToolPart => ({
  type: 'tool',
  tool: 'mcp__agnes-foundation__message_agent',
  tool_use_id: id,
  state: 'output-available',
  args: { to: 'probe', message },
  result: { status: 'sent', to: 'TEAG3109 Probe', agent_id: 'a1', conversation_id: 'c1' },
})

describe('agentMessageBody', () => {
  it('drops the frame and the tagged Sharing Rules but keeps the message', () => {
    const rules =
      "\n\nThe person you work for wrote these Sharing Rules about what may be shared with other people's agents. Follow them in your answer:\n<sharing_rules>\nNo salaries.\n\nNo names.\n</sharing_rules>"
    expect(agentMessageBody(`${FRAME}\n\nAhoj, jak se máš?`)).toBe('Ahoj, jak se máš?')
    expect(
      agentMessageBody(
        `${FRAME.replace('". Reply', '" (working for Dana). Reply')}${rules}\n\nHi\n\nthere`,
      ),
    ).toBe('Hi\n\nthere')
    expect(agentMessageBody('A plain message')).toBe('A plain message')
  })
})

describe('exchangePlan', () => {
  it('folds the messages between two agents and their narration into one line', () => {
    const items = [
      user('u1', 'zeptej se ho jak se má?'),
      assistant('m1', [
        { type: 'text', text: 'Pošlu agentovi zprávu.' },
        sent('t1', 'Jak se máš?'),
        { type: 'text', text: 'Zeptal jsem se ho.' },
      ]),
      user('u2', `${FRAME}\n\nMám se dobře.`, { id: 'a1', name: 'TEAG3109 Probe' }),
      assistant('m2', [
        { type: 'text', text: 'Agent odpověděl, poděkuju mu.' },
        sent('t2', 'Díky!'),
        { type: 'text', text: 'Probe odpověděl: mám se dobře.' },
      ]),
    ]
    const plan = exchangePlan(items)
    expect(plan[1]?.rows.map((row) => row.entries.map((entry) => entry.kind))).toEqual([
      ['note', 'out'],
    ])
    expect(plan[1]?.message?.parts).toEqual([{ type: 'text', text: 'Zeptal jsem se ho.' }])
    expect(plan[2]?.hidden).toBe(true)
    const reply = plan[2]?.rows[0]
    expect(reply && exchangeMessages(reply)).toBe(2)
    expect(reply?.entries.map((entry) => entry.text)).toEqual([
      'Mám se dobře.',
      'Agent odpověděl, poděkuju mu.',
      'Díky!',
    ])
    expect(plan[3]?.rows).toEqual([])
    expect(plan[3]?.message?.parts).toEqual([
      { type: 'text', text: 'Probe odpověděl: mám se dobře.' },
    ])
  })

  it('leaves a refused message as an ordinary step', () => {
    const refused: ToolPart = {
      ...sent('t1', 'Hi'),
      result: { status: 'denied', reason: 'agent_not_runnable' },
    }
    const plan = exchangePlan([assistant('m1', [{ type: 'text', text: 'Sending.' }, refused])])
    expect(plan[0]?.rows).toEqual([])
    expect(plan[0]?.message).toBeUndefined()
  })
})
