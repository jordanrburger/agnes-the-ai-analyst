import { describe, expect, it } from 'vitest'
import type { ServerFrame } from '../../api/chatFrames'
import { readOnlyCopy } from './errorCopy'
import { emptyTranscript, type ChatMessage, type TranscriptState } from './model'
import { transcriptReducer, type TranscriptAction } from './transcriptReducer'

const run = (actions: TranscriptAction[], from: TranscriptState = emptyTranscript) =>
  actions.reduce(transcriptReducer, from)

const frame = (f: ServerFrame): TranscriptAction => ({
  type: 'frame',
  frame: f,
  now: 1_000,
  brand: 'Agnes',
})

const messages = (state: TranscriptState): ChatMessage[] =>
  state.items.flatMap((i) => (i.kind === 'message' ? [i.message] : []))

const notices = (state: TranscriptState) =>
  state.items.flatMap((i) => (i.kind === 'notice' ? [i.notice] : []))

describe('transcript reducer', () => {
  it('sends the question the gap resolver held once, in its own bubble', () => {
    const at = '2026-11-02T12:00:00Z'
    const state = run([
      {
        type: 'localExchange',
        clientMsgId: 'q1',
        text: 'Revenue by region?',
        reply: 'Add these?',
        at,
      },
      { type: 'localReply', id: 'r1', text: 'Done — added 1 package.', at },
      { type: 'send', clientMsgId: 'q1', reuse: true, text: 'Revenue by region?', at },
    ])
    const questions = messages(state).filter((m) => m.role === 'user')
    expect(questions).toHaveLength(1)
    expect(questions[0]?.status).toBe('sending')
    expect(state.turnInFlight).toBe(true)
  })

  it('loads history parts as text and tool steps', () => {
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'u1', role: 'user', content: 'How many orders?' },
          {
            id: 'a1',
            role: 'assistant',
            content: '42',
            parts: [
              {
                type: 'tool',
                tool: 'query',
                tool_use_id: 't1',
                state: 'output-available',
                args: { sql: 'select 1' },
                result: '42',
              },
              { type: 'text', text: '42 orders.' },
            ],
          },
          { id: 's1', role: 'system', content: 'ignored' },
        ],
      },
    ])
    expect(messages(state).map((m) => [m.id, m.parts.map((p) => p.type)])).toEqual([
      ['u1', ['text']],
      ['a1', ['tool', 'text']],
    ])
  })

  it('streams tokens, tool calls and results into one assistant message', () => {
    const state = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'user_message_ack', client_msg_id: 'm1', message_id: 'db-1' }),
      frame({ type: 'activity', kind: 'thinking' }),
      frame({ type: 'token', text: 'Let me ', turn_id: 'turn-1' }),
      frame({ type: 'token', text: 'check.', turn_id: 'turn-1' }),
      frame({ type: 'tool_call', tool: 'query', tool_use_id: 't1', args: { sql: 'x' } }),
      frame({ type: 'tool_result', tool_use_id: 't1', result: 'rows', is_error: false }),
      frame({ type: 'token', text: 'Done.', turn_id: 'turn-1' }),
    ])
    const [user, answer] = messages(state)
    expect(user).toMatchObject({ persistedId: 'db-1', status: undefined })
    expect(answer?.streaming).toBe(true)
    expect(answer?.parts).toEqual([
      { type: 'text', text: 'Let me check.' },
      expect.objectContaining({ type: 'tool', tool_use_id: 't1', state: 'output-available' }),
      { type: 'text', text: 'Done.' },
    ])
    expect(state.turnInFlight).toBe(true)
    expect(state.activity).toBeNull()
  })

  it('finalises on assistant_message with its stored parts and ends on done', () => {
    const state = run([
      frame({ type: 'token', text: 'partial' }),
      frame({
        type: 'assistant_message',
        content: 'Final answer',
        parts: [{ type: 'text', text: 'Final answer' }],
      }),
      frame({ type: 'done' }),
    ])
    const [answer] = messages(state)
    expect(answer?.parts).toEqual([{ type: 'text', text: 'Final answer' }])
    expect(answer?.streaming).toBe(false)
    expect(state.turnInFlight).toBe(false)
  })

  it('shows a question another tab sent, and does not repeat the one this tab sent', () => {
    const other = run([
      frame({
        type: 'user_msg',
        content: 'TWOTABS',
        sender_email: 'a@example.com',
        client_msg_id: 'm9',
        message_id: 'msg-9',
      }),
    ])
    expect(messages(other).map((m) => m.parts)).toEqual([[{ type: 'text', text: 'TWOTABS' }]])
    const own = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'user_msg', content: 'hi', client_msg_id: 'm1', message_id: 'msg-1' }),
      frame({ type: 'user_message_ack', client_msg_id: 'm1', message_id: 'msg-1' }),
    ])
    expect(messages(own)).toHaveLength(1)
  })

  it('marks a refused submit as failed and lets it be resent or discarded', () => {
    const sent = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'user_message_nack', client_msg_id: 'm1', reason: 'topic_closed' }),
    ])
    expect(messages(sent)[0]?.status).toBe('failed')
    expect(messages(run([{ type: 'resend', clientMsgId: 'm1' }], sent))[0]?.status).toBe('sending')
    expect(messages(run([{ type: 'discard', clientMsgId: 'm1' }], sent))).toEqual([])
  })

  it('turns an error frame into a notice with copy, details and Continue when resumable', () => {
    const state = run([
      frame({ type: 'token', text: 'working' }),
      frame({ type: 'error', kind: 'turn_paused', message: 'paused', resumable: true }),
    ])
    expect(notices(state)).toEqual([
      expect.objectContaining({ tone: 'info', resumable: true, details: 'turn_paused: paused' }),
    ])
    expect(messages(state)[0]?.streaming).toBe(false)
    expect(state.turnInFlight).toBe(false)
  })

  it.each(['session_plugins_changed', 'session_awaiting_import'])(
    'goes read-only on %s without a second notice from the close',
    (kind) => {
      const state = run([
        { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
        frame({
          type: 'error',
          kind,
          client_msg_id: 'm1',
          persisted: false,
        }),
        { type: 'readOnly', text: 'read only' },
      ])
      expect(state.readOnly).toBe(true)
      expect(notices(state)).toEqual([
        expect.objectContaining({ text: readOnlyCopy(kind), retry: false }),
      ])
      expect(messages(state)[0]?.status).toBe('failed')
    },
  )

  it('says a stopped answer was stopped', () => {
    const state = run([frame({ type: 'token', text: 'half' }), frame({ type: 'cancelled' })])
    expect(notices(state)).toEqual([
      expect.objectContaining({ tone: 'info', text: 'This answer was stopped.' }),
    ])
    expect(state.turnInFlight).toBe(false)
  })

  it('drops an answer cut short by a follow-up and keeps only the merged answer', () => {
    const state = run([
      frame({ type: 'token', text: 'half an answer', turn_id: 'a' }),
      frame({ type: 'turn_merged', turn_id: 'a' }),
      frame({ type: 'done', turn_id: 'a' }),
      frame({ type: 'token', text: 'both answered', turn_id: 'b' }),
      frame({ type: 'assistant_message', content: 'both answered', turn_id: 'b' }),
      frame({ type: 'done', turn_id: 'b' }),
    ])
    expect(messages(state).map((m) => m.parts)).toEqual([[{ type: 'text', text: 'both answered' }]])
    expect(notices(state)).toEqual([])
  })

  it('drops the cut-short answer when the follow-up was sent while it was still being written', () => {
    const state = run([
      { type: 'send', clientMsgId: 'm1', text: 'first', at: 'now' },
      frame({ type: 'token', text: 'half an answer', turn_id: 'a' }),
      { type: 'send', clientMsgId: 'm2', text: 'second', at: 'now' },
      frame({ type: 'turn_merged', turn_id: 'a' }),
      frame({ type: 'done', turn_id: 'a' }),
      frame({ type: 'token', text: 'both answered', turn_id: 'b' }),
      frame({ type: 'assistant_message', content: 'both answered', turn_id: 'b' }),
      frame({ type: 'done', turn_id: 'b' }),
    ])
    expect(
      messages(state)
        .filter((m) => m.role === 'assistant')
        .map((m) => m.parts),
    ).toEqual([[{ type: 'text', text: 'both answered' }]])
  })

  it('keeps undelivered submits across a history reload unless the server has them', () => {
    const pending = run([
      { type: 'send', clientMsgId: 'm1', text: 'kept', at: 'now' },
      { type: 'send', clientMsgId: 'm2', text: 'saved', at: 'now' },
      { type: 'undelivered', clientMsgIds: ['m1', 'm2'] },
    ])
    const reloaded = run(
      [
        {
          type: 'history',
          brand: 'Agnes',
          messages: [{ id: 'db-2', role: 'user', content: 'saved', client_msg_id: 'm2' }],
        },
      ],
      pending,
    )
    expect(messages(reloaded).map((m) => [m.persistedId ?? m.id, m.status])).toEqual([
      ['db-2', undefined],
      ['local-m1', 'failed'],
    ])
  })

  it('finalises the answer an error cut short instead of opening a second one', () => {
    const state = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'token', text: 'Starting…', turn_id: 't1' }),
      frame({ type: 'error', kind: 'engine_error', message: 'upstream model overloaded' }),
      frame({ type: 'assistant_message', content: 'Starting…', turn_id: 't1' }),
    ])
    expect(messages(state).map((m) => m.role)).toEqual(['user', 'assistant'])
    expect(notices(state)).toHaveLength(1)
  })

  it('drops a tool result whose call never arrived', () => {
    const state = run([
      frame({ type: 'token', text: 'working' }),
      frame({ type: 'tool_result', tool_use_id: 'ghost', tool: 'Cancel', is_error: true }),
    ])
    expect(messages(state)[0]?.parts).toEqual([{ type: 'text', text: 'working' }])
  })

  it('keeps the turn open when the socket of a new chat connects before its first message is submitted', () => {
    const sending = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      { type: 'connected', inFlight: false },
    ])
    expect(sending.turnInFlight).toBe(true)
    const acked = run([frame({ type: 'user_message_ack', client_msg_id: 'm1' })], sending)
    expect(acked.turnInFlight).toBe(true)
    expect(run([{ type: 'connected', inFlight: false }], acked).turnInFlight).toBe(false)
  })

  it('ends the turn when the only pending submit is refused', () => {
    const state = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'user_message_nack', client_msg_id: 'm1', reason: 'topic_closed' }),
    ])
    expect(state.turnInFlight).toBe(false)
  })

  it('keeps a live answer that a history reload has not caught up with', () => {
    const state = run([
      frame({ type: 'token', text: 'still coming', turn_id: 't9' }),
      { type: 'history', brand: 'Agnes', messages: [{ id: 'u1', role: 'user', content: 'q' }] },
    ])
    expect(messages(state).map((m) => m.id)).toEqual(['u1', 'live-t9'])
  })

  it('keeps the restart notice across a history reload', () => {
    const state = run([
      frame({ type: 'error', kind: 'server_restarting' }),
      frame({ type: 'ready', turn_in_flight: false }),
      { type: 'history', brand: 'Agnes', messages: [{ id: 'u1', role: 'user', content: 'q' }] },
    ])
    const restart = notices(state).find((n) => n.id === 'restarting')
    expect(restart?.retry).toBe(false)
    expect(state.turnInFlight).toBe(false)
  })

  it('replaces the restart notice when the server gives up', () => {
    const state = run([
      frame({ type: 'token', text: 'Looking' }),
      frame({ type: 'error', kind: 'server_restarting' }),
      frame({ type: 'error', kind: 'subprocess_crashed' }),
    ])
    expect(notices(state).some((n) => n.id === 'restarting')).toBe(false)
    expect(notices(state)).toHaveLength(1)
  })

  it('reports no failed answer when the sandbox stops while nothing is running', () => {
    const state = run([
      frame({ type: 'ready', turn_in_flight: false }),
      frame({ type: 'error', kind: 'subprocess_crashed', auto_respawn: false }),
    ])
    expect(notices(state)).toHaveLength(0)
  })

  it('clears the restart notice when an idle chat restarts and the server gives up', () => {
    const state = run([
      frame({ type: 'ready', turn_in_flight: false }),
      frame({ type: 'error', kind: 'server_restarting', auto_respawn: true }),
      frame({ type: 'error', kind: 'subprocess_crashed', auto_respawn: false }),
    ])
    expect(notices(state)).toHaveLength(0)
  })

  it('reports a failed answer when the sandbox stops while a question is being sent', () => {
    const state = run([
      { type: 'send', clientMsgId: 'q1', text: 'Revenue by region?', at: '2026-11-05T09:00:00Z' },
      frame({ type: 'error', kind: 'subprocess_crashed', auto_respawn: false }),
    ])
    expect(notices(state)).toHaveLength(1)
    expect(state.turnInFlight).toBe(false)
  })

  it('turns interrupted and cancelled marker rows into a note, never an empty step', () => {
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'a1', role: 'assistant', content: '', tool_calls: [{ cancelled: true }] },
          {
            id: 'a2',
            role: 'assistant',
            content: '',
            tool_calls: [{ interrupted: true, reason: 'ws_disconnect' }],
          },
        ],
      },
    ])
    expect(messages(state)).toEqual([])
    expect(notices(state).map((n) => n.text)).toContain('This answer was stopped.')
    expect(notices(state)).toHaveLength(2)
  })

  it('shows the stopped notice after the partial answer it belongs to', () => {
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'u1', role: 'user', content: 'count' },
          { id: 'a1', role: 'assistant', content: '', tool_calls: [{ cancelled: true }] },
          { id: 'a2', role: 'assistant', content: 'one two' },
          { id: 'u2', role: 'user', content: 'again' },
        ],
      },
    ])
    expect(
      state.items.map((i) =>
        i.kind === 'message' ? i.message.id : i.kind === 'notice' ? i.notice.text : i.kind,
      ),
    ).toEqual(['u1', 'a2', 'This answer was stopped.', 'u2'])
  })

  it('keeps the stopped notice with its answer when the marker ends an older page', () => {
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'a2', role: 'assistant', content: 'one two' },
          { id: 'u2', role: 'user', content: 'again' },
        ],
      },
      {
        type: 'prepend',
        brand: 'Agnes',
        messages: [
          { id: 'u1', role: 'user', content: 'count' },
          { id: 'a1', role: 'assistant', content: '', tool_calls: [{ cancelled: true }] },
        ],
      },
    ])
    expect(
      state.items.map((i) =>
        i.kind === 'message' ? i.message.id : i.kind === 'notice' ? i.notice.id : i.kind,
      ),
    ).toEqual(['u1', 'a2', 'stopped-a1', 'u2'])
  })

  it('keeps the stopped notice of older messages when the newest page refreshes', () => {
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'u2', role: 'user', content: 'again' },
          { id: 'a3', role: 'assistant', content: 'done' },
        ],
      },
      {
        type: 'prepend',
        brand: 'Agnes',
        messages: [
          { id: 'u1', role: 'user', content: 'count' },
          { id: 'a1', role: 'assistant', content: '', tool_calls: [{ cancelled: true }] },
          { id: 'a2', role: 'assistant', content: 'one two' },
        ],
      },
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'u2', role: 'user', content: 'again' },
          { id: 'a3', role: 'assistant', content: 'done' },
          { id: 'u3', role: 'user', content: 'more' },
        ],
      },
    ])
    expect(notices(state).map((n) => n.id)).toEqual(['stopped-a1'])
  })

  it('keeps a stopped notice placed after the first answer of the newest page on refresh', () => {
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'a2', role: 'assistant', content: 'one two' },
          { id: 'u2', role: 'user', content: 'again' },
        ],
      },
      {
        type: 'prepend',
        brand: 'Agnes',
        messages: [
          { id: 'u1', role: 'user', content: 'count' },
          { id: 'a1', role: 'assistant', content: '', tool_calls: [{ cancelled: true }] },
        ],
      },
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'a2', role: 'assistant', content: 'one two' },
          { id: 'u2', role: 'user', content: 'again' },
          { id: 'u3', role: 'user', content: 'more' },
        ],
      },
    ])
    expect(
      state.items.map((i) =>
        i.kind === 'message' ? i.message.id : i.kind === 'notice' ? i.notice.id : i.kind,
      ),
    ).toEqual(['u1', 'a2', 'stopped-a1', 'u2', 'u3'])
  })

  it('keeps the text an interrupted answer had already written', () => {
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          {
            id: 'a1',
            role: 'assistant',
            content: 'The count is 12',
            parts: [{ type: 'text', text: 'The count is 12' }],
            tool_calls: [{ interrupted: true, reason: 'ws_disconnect' }],
          },
        ],
      },
    ])
    expect(messages(state)[0]?.parts).toEqual([{ type: 'text', text: 'The count is 12' }])
    expect(notices(state)).toHaveLength(1)
  })

  it('takes a live rename', () => {
    const state = run([frame({ type: 'session_renamed', chat_id: 'c1', title: 'Orders' })])
    expect(state.title).toBe('Orders')
  })

  it('draws an answer once when the socket replays a turn history already has', () => {
    const live = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'token', text: 'Hello', turn_id: 't1' }),
      frame({ type: 'assistant_message', content: 'Hello', turn_id: 't1' }),
    ])
    const liveKeys = messages(live).map((m) => m.id)
    const reloaded = run(
      [
        {
          type: 'history',
          brand: 'Agnes',
          messages: [
            { id: 'u1', role: 'user', content: 'hi', client_msg_id: 'm1' },
            { id: 'a1', role: 'assistant', content: 'Hello', turn_id: 't1' },
          ],
        },
        frame({ type: 'assistant_message', content: 'Hello', turn_id: 't1', seq: 9 }),
      ],
      live,
    )
    expect(messages(reloaded).map((m) => m.id)).toEqual(liveKeys)
    expect(messages(reloaded).filter((m) => m.role === 'assistant')).toHaveLength(1)
  })

  it('keeps older pages when the newest page is applied again', () => {
    const row = (n: number) => ({ id: `r${n}`, role: 'user', content: `q${n}` })
    const paged = run([
      { type: 'history', brand: 'Agnes', messages: [row(3), row(4)] },
      {
        type: 'prepend',
        brand: 'Agnes',
        messages: [
          row(1),
          {
            id: 'r2',
            role: 'assistant',
            content: 'partial',
            tool_calls: [{ interrupted: true, reason: 'idle_ttl' }],
          },
        ],
      },
      { type: 'history', brand: 'Agnes', messages: [row(3), row(4), row(5)] },
    ])
    expect(messages(paged).map((m) => m.persistedId)).toEqual(['r1', 'r3', 'r4', 'r5'])
    expect(notices(paged).map((n) => n.id)).toEqual(['interrupted-r2'])
  })

  it('keeps a waiting approval card when history is reloaded mid-turn', () => {
    const waiting = run([
      { type: 'send', clientMsgId: 'm1', text: 'clean up', at: 'now' },
      frame({ type: 'tool_call', tool: 'Bash', tool_use_id: 'c1', args: {}, turn_id: 't1' }),
      frame({
        type: 'approval_request',
        request_id: 'r1',
        tool: 'Bash',
        command: '{}',
        reason: '',
        timeout_seconds: 60,
        tool_use_id: 'c1',
        turn_id: 't1',
      }),
    ])
    const reloaded = run(
      [
        {
          type: 'history',
          brand: 'Agnes',
          messages: [
            { id: 'u1', role: 'user', content: 'clean up', client_msg_id: 'm1' },
            {
              id: 'a1',
              role: 'assistant',
              content: '',
              turn_id: 't1',
              parts: [
                {
                  type: 'tool',
                  tool: 'Bash',
                  tool_use_id: 'c1',
                  state: 'input-available',
                  args: {},
                },
              ],
            },
          ],
        },
      ],
      waiting,
    )
    const answer = messages(reloaded).find((m) => m.role === 'assistant')
    expect(answer?.parts.some((p) => p.type === 'decision' && p.requestId === 'r1')).toBe(true)
  })

  it('does not copy a card onto another answer when its own answer is kept from an older page', () => {
    const older = run([
      { type: 'history', brand: 'Agnes', messages: [{ id: 'u0', role: 'user', content: 'go' }] },
      frame({ type: 'tool_call', tool: 'Bash', tool_use_id: 'c1', args: {}, turn_id: 't1' }),
      frame({
        type: 'approval_request',
        request_id: 'r1',
        tool: 'Bash',
        command: '{}',
        reason: '',
        timeout_seconds: 60,
        tool_use_id: 'c1',
        turn_id: 't1',
      }),
    ])
    const reloaded = run(
      [
        {
          type: 'history',
          brand: 'Agnes',
          messages: [{ id: 'a9', role: 'assistant', content: 'Other answer', turn_id: 't9' }],
        },
      ],
      older,
    )
    const cards = messages(reloaded).flatMap((m) =>
      m.parts.filter((p) => p.type === 'decision' && p.requestId === 'r1'),
    )
    expect(cards).toHaveLength(1)
  })
})
