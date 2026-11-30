import { describe, expect, it } from 'vitest'
import { agentMessageBody, exchangeMessages, exchangePlan } from './agentExchange'
import type { ChatMessage, MessagePart, ToolPart, TranscriptItem } from './model'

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
    const legacy =
      "\n\nThe person you work for wrote these Sharing Rules about what may be shared with other people's agents. Follow them in your answer:\nNo salaries.\n\nNo names.\n\nHi"
    expect(agentMessageBody(`${FRAME}${legacy}`)).toBe(legacy.trimStart())
  })
})

const shape = (step: ReturnType<typeof exchangePlan>[number] | undefined) =>
  step?.pieces?.map((piece) =>
    piece.kind === 'row'
      ? `row:${piece.row.entries.map((entry) => entry.kind).join(',')}`
      : `answer${piece.last ? '(last)' : ''}:${piece.message.parts
          .map((part) => (part.type === 'text' ? part.text : part.type))
          .join('|')}`,
  )

describe('exchangePlan', () => {
  it('keeps what the agent tells its person and folds only the exchange, in order', () => {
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
    expect(shape(plan[1])).toEqual([
      'answer:Pošlu agentovi zprávu.',
      'row:out',
      'answer(last):Zeptal jsem se ho.',
    ])
    expect(plan[2]?.hidden).toBe(true)
    const reply = plan[2]?.rows[0]
    expect(reply && exchangeMessages(reply)).toBe(2)
    expect(reply?.entries.map((entry) => entry.text)).toEqual([
      'Mám se dobře.',
      'Agent odpověděl, poděkuju mu.',
      'Díky!',
    ])
    expect(shape(plan[3])).toEqual(['answer(last):Probe odpověděl: mám se dobře.'])
  })

  it('does not merge two sends to one agent across a result shown between them', () => {
    const query: MessagePart = {
      type: 'tool',
      tool: 'query',
      tool_use_id: 'q',
      state: 'output-available',
      args: {},
    }
    const plan = exchangePlan([
      user('u1', 'ask Probe, then send it the total'),
      assistant('m1', [sent('t1', 'Context?'), query, sent('t2', 'Total is 3')]),
    ])
    expect(shape(plan[1])).toEqual(['row:out', 'answer(last):tool', 'row:out'])
  })

  it('keeps the files and the evidence of a split answer on its last part', () => {
    const file = { id: 'f1' } as unknown as NonNullable<ChatMessage['files']>[number]
    const items = [
      user('u1', 'total, then tell Billing'),
      {
        kind: 'message',
        message: {
          id: 'm1',
          role: 'assistant',
          files: [file],
          parts: [
            { type: 'text', text: 'Total is 3.' },
            sent('t1', 'Total is 3.'),
            { type: 'text', text: 'I told Billing.' },
          ],
        },
      } as TranscriptItem,
    ]
    const pieces = exchangePlan(items)[1]?.pieces ?? []
    const answers = pieces.flatMap((piece) => (piece.kind === 'answer' ? [piece] : []))
    expect(answers.map((piece) => piece.message.files?.length ?? 0)).toEqual([0, 1])
    expect(answers[1]?.whole?.parts.map((part) => (part.type === 'text' ? part.text : ''))).toEqual(
      ['Total is 3.', 'I told Billing.'],
    )
  })

  it('keeps the footer on the spoken part when only a silent step follows the last send', () => {
    const whoami: MessagePart = {
      type: 'tool',
      tool: 'mcp__agnes__whoami',
      tool_use_id: 'w',
      state: 'output-available',
      args: {},
    }
    const plan = exchangePlan([
      user('u1', 'total, then tell Billing'),
      assistant('m1', [{ type: 'text', text: 'Total is 3.' }, sent('t1', 'Total is 3.'), whoami]),
    ])
    expect(shape(plan[1])).toEqual(['answer(last):Total is 3.|tool', 'row:out'])
  })

  it('leaves a refused message as an ordinary step', () => {
    const refused: ToolPart = {
      ...sent('t1', 'Hi'),
      result: { status: 'denied', reason: 'agent_not_runnable' },
    }
    const plan = exchangePlan([assistant('m1', [{ type: 'text', text: 'Sending.' }, refused])])
    expect(plan[0]?.pieces).toBeUndefined()
  })
})
