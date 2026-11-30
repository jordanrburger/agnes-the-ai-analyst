import { describe, expect, it } from 'vitest'
import { agentMessageBody, exchangeMessages, exchangePlan } from './agentExchange'
import { segmentsOf } from './segments'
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
    const legacy =
      "\n\nThe person you work for wrote these Sharing Rules about what may be shared with other people's agents. Follow them in your answer:\nNo salaries.\n\nNo names.\n\nHi"
    expect(agentMessageBody(`${FRAME}${legacy}`)).toBe(legacy.trimStart())
  })
})

const texts = (step: ReturnType<typeof exchangePlan>[number] | undefined) =>
  step?.message?.parts.map((part) => (part.type === 'text' ? part.text : part.type))

describe('exchangePlan', () => {
  it('keeps what the agent tells its person and folds only the agent-to-agent turn', () => {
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
    expect(plan[1]?.message).toBeUndefined()
    expect(plan[1]?.rowsAt?.get('t1')?.entries.map((entry) => entry.kind)).toEqual(['out'])
    expect(plan[2]?.hidden).toBe(true)
    const reply = plan[2]?.rows[0]
    expect(reply && exchangeMessages(reply)).toBe(2)
    expect(reply?.entries.map((entry) => entry.text)).toEqual([
      'Mám se dobře.',
      'Agent odpověděl, poděkuju mu.',
      'Díky!',
    ])
    expect(plan[3]?.rowsAt?.size).toBe(0)
    expect(texts(plan[3])).toEqual(['tool', 'Probe odpověděl: mám se dobře.'])
  })

  it('starts a new line when the agent says something between two sends', () => {
    const plan = exchangePlan([
      user('u1', 'ask Probe, then send it the total'),
      assistant('m1', [
        sent('t1', 'Context?'),
        { type: 'text', text: 'Total is 3.' },
        sent('t2', 'Total is 3'),
      ]),
    ])
    expect([...(plan[1]?.rowsAt?.keys() ?? [])]).toEqual(['t1', 't2'])
  })

  it('keeps a send as its own step group between other steps', () => {
    const query = (id: string): MessagePart => ({
      type: 'tool',
      tool: 'query',
      tool_use_id: id,
      state: 'output-available',
      args: {},
    })
    const groups = segmentsOf([query('q1'), sent('t1', 'Count is 12'), query('q2')])
    expect(
      groups.map((group) => (group.kind === 'steps' ? group.parts.map((p) => p.tool_use_id) : [])),
    ).toEqual([['q1'], ['t1'], ['q2']])
  })

  it('names an agent addressed by its id only once the send resolves it', () => {
    const sending: ToolPart = {
      ...sent('t1', 'Hi'),
      state: 'input-available',
      args: { to: '1e1efa2d-9126-5157-afef-a11ab1986b07', message: 'Hi' },
      result: undefined,
    }
    const plan = exchangePlan([assistant('m1', [sending])])
    const agent = plan[0]?.rowsAt?.get('t1')?.agent
    expect(agent?.id).toBe('1e1efa2d-9126-5157-afef-a11ab1986b07')
    expect(agent?.name.trim()).not.toBe('')
    expect(agent?.name).not.toContain('1e1efa2d')
  })

  it('leaves a refused message as an ordinary step', () => {
    const refused: ToolPart = {
      ...sent('t1', 'Hi'),
      result: { status: 'denied', reason: 'agent_not_runnable' },
    }
    const plan = exchangePlan([assistant('m1', [{ type: 'text', text: 'Sending.' }, refused])])
    expect(plan[0]?.rowsAt).toBeUndefined()
    expect(plan[0]?.message).toBeUndefined()
  })
})
