import { describe, expect, it } from 'vitest'
import type { ServerFrame } from '../../api/chatFrames'
import { chatErrorCopy, readOnlyCopy } from './errorCopy'
import {
  emptyTranscript,
  type ChatMessage,
  type HistoryMessage,
  type TranscriptState,
} from './model'
import {
  answerStarted,
  stopProofCandidates,
  transcriptReducer,
  type TranscriptAction,
} from './transcriptReducer'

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
  it('says the computer is starting only while the server says so, and why it could not', () => {
    const starting = run([
      { type: 'send', clientMsgId: 'c1', text: 'Hi', at: 'now' },
      frame({ type: 'ready', heartbeat: true, computer_starting: true }),
    ])
    expect(starting.computerStarting).toBe(true)
    expect(
      run([frame({ type: 'ready', steering_supported: true })], starting).computerStarting,
    ).toBe(false)
    const reason =
      'Your computer could not start: the host that runs computers is not reachable right now.'
    const failed = run(
      [frame({ type: 'error', kind: 'computer_start_failed', message: reason })],
      starting,
    )
    expect(failed.computerStarting).toBe(false)
    expect(notices(failed)).toEqual([expect.objectContaining({ text: reason })])
  })

  it('says a saved message hit the conversation limit, offers to ask again and never counts it as started', () => {
    const starting = run([
      { type: 'send', clientMsgId: 'c1', text: 'Hi', at: 'now' },
      frame({ type: 'ready', heartbeat: true, computer_starting: true }),
    ])
    expect(answerStarted(starting)).toBe(false)
    const refused = run(
      [
        frame({
          type: 'error',
          kind: 'concurrency_cap',
          persisted: true,
          client_msg_id: 'c1',
          message_id: 'm1',
          message: 'server copy',
        }),
      ],
      starting,
    )
    expect(refused.turnInFlight).toBe(false)
    expect(answerStarted(refused)).toBe(false)
    expect(messages(refused)).toEqual([
      expect.objectContaining({ clientMsgId: 'c1', status: undefined }),
    ])
    expect(notices(refused)).toEqual([
      expect.objectContaining({
        tone: 'warn',
        retry: true,
        resendId: undefined,
        askAgainId: 'c1',
        text: chatErrorCopy('Agnes', 'server copy', 'concurrency_cap', { persisted: true }),
      }),
    ])
    const answering = run(
      [
        frame({ type: 'user_message_ack', client_msg_id: 'c1', message_id: 'm1' }),
        frame({ type: 'ready', steering_supported: true }),
      ],
      starting,
    )
    expect(answerStarted(answering)).toBe(true)
  })

  it('settles queued admissions when terminal statuses arrive newest first after lost frames', () => {
    const state = run([
      { type: 'send', clientMsgId: 'q1', text: 'First question', at: 'now' },
      frame({ type: 'user_message_ack', client_msg_id: 'q1', turn_id: 'turn-1', state: 'queued' }),
      { type: 'send', clientMsgId: 'q2', text: 'Second question', at: 'later' },
      frame({ type: 'user_message_ack', client_msg_id: 'q2', turn_id: 'turn-2', state: 'queued' }),
      frame({ type: 'turn_state', turn_id: 'turn-2', outcome: 'completed', exec_state: 'ended' }),
      frame({ type: 'turn_state', turn_id: 'turn-1', outcome: 'completed', exec_state: 'ended' }),
    ])
    expect(state.turnInFlight).toBe(false)
    expect(state.queuedTurnIds).toEqual([])
    expect(messages(state).map((message) => message.clientMsgId)).toEqual(['q1', 'q2'])
  })

  it('adds canonical background results once while preserving the active answer and Stop authority', () => {
    const active = run([
      { type: 'send', clientMsgId: 'm1', text: 'Keep working', at: 'now' },
      frame({ type: 'token', text: 'Current answer', turn_id: 't1' }),
    ])
    const post = {
      id: 'background-post',
      role: 'assistant',
      client_msg_id: null,
      parts: [{ type: 'text', text: 'Result', background_run_result: { v: 1, run_id: 'run_1' } }],
    } as HistoryMessage
    const next = transcriptReducer(active, { type: 'canonicalPosts', messages: [post, post] })
    expect(next.items.filter((i) => i.kind !== 'message' || !i.message.producerRunId)).toEqual(
      active.items,
    )
    expect(next.items[next.items.length - 1]).toBe(active.items[active.items.length - 1])
    expect(next.turnInFlight).toBe(active.turnInFlight)
    expect(next.activeTurnId).toBe(active.activeTurnId)
    expect(next.stopProofs).toBe(active.stopProofs)
    expect(messages(next).filter((m) => m.producerRunId === 'run_1')).toHaveLength(1)
    const continued = run([frame({ type: 'token', text: ' continues', turn_id: 't1' })], next)
    expect(messages(continued).filter((m) => m.streaming)).toHaveLength(1)
    expect(messages(continued).find((m) => m.streaming)?.parts).toEqual([
      { type: 'text', text: 'Current answer continues' },
    ])
    expect(transcriptReducer(next, { type: 'canonicalPosts', messages: [post] })).toBe(next)
    expect(
      transcriptReducer(active, {
        type: 'canonicalPosts',
        messages: [{ ...post, client_msg_id: 'agent_post:run:run_other:background-result-v1' }],
      }),
    ).toBe(active)
  })
  const resultPost: HistoryMessage = {
    id: 'canonical-result',
    role: 'assistant',
    client_msg_id: null,
    parts: [{ type: 'text', text: '400 USD', scheduled_run_result: { v: 1, run_id: 'run_1' } }],
  }

  it.each([
    { name: 'automatic result', row: resultPost, expected: 'run_1' },
    {
      name: 'automatic background result with private producer key withheld',
      row: {
        ...resultPost,
        parts: [
          { type: 'text', text: '400 USD', background_run_result: { v: 1, run_id: 'run_1' } },
        ],
      },
      expected: 'run_1',
    },
    {
      name: 'visible matching background producer',
      row: {
        ...resultPost,
        client_msg_id: 'agent_post:run:run_1:background-result-v1',
        parts: [
          { type: 'text', text: '400 USD', background_run_result: { v: 1, run_id: 'run_1' } },
        ],
      },
      expected: 'run_1',
    },
    {
      name: 'conflicting background producer kind',
      row: {
        ...resultPost,
        client_msg_id: 'agent_post:run:run_1:schedule-result-v1',
        parts: [
          { type: 'text', text: '400 USD', background_run_result: { v: 1, run_id: 'run_1' } },
        ],
      },
      expected: undefined,
    },
    {
      name: 'mismatched background producer',
      row: {
        ...resultPost,
        client_msg_id: 'agent_post:run:run_2:background-result-v1',
        parts: [
          { type: 'text', text: '400 USD', background_run_result: { v: 1, run_id: 'run_1' } },
        ],
      },
      expected: undefined,
    },
    {
      name: 'visible matching producer',
      row: { ...resultPost, client_msg_id: 'agent_post:run:run_1:schedule-result-v1' },
      expected: 'run_1',
    },
    {
      name: 'coalesced explicit result',
      row: { ...resultPost, client_msg_id: 'agent_post:run:run_1:hashed-key' },
      expected: 'run_1',
    },
    {
      name: 'progress post',
      row: { ...resultPost, parts: [{ type: 'text', text: 'Working' }] },
      expected: undefined,
    },
    { name: 'user metadata', row: { ...resultPost, role: 'user' }, expected: undefined },
    {
      name: 'unrelated origin',
      row: { ...resultPost, client_msg_id: 'local-post' },
      expected: undefined,
    },
    {
      name: 'mismatched producer',
      row: { ...resultPost, client_msg_id: 'agent_post:run:run_2:schedule-result-v1' },
      expected: undefined,
    },
    {
      name: 'unknown marker version',
      row: {
        ...resultPost,
        parts: [{ type: 'text', text: '400 USD', scheduled_run_result: { v: 2, run_id: 'run_1' } }],
      },
      expected: undefined,
    },
    {
      name: 'malformed marker',
      row: {
        ...resultPost,
        parts: [{ type: 'text', text: '400 USD', scheduled_run_result: { v: 1, run_id: 1 } }],
      },
      expected: undefined,
    },
    {
      name: 'unsafe run identifier',
      row: {
        ...resultPost,
        parts: [
          { type: 'text', text: '400 USD', scheduled_run_result: { v: 1, run_id: 'run_1:other' } },
        ],
      },
      expected: undefined,
    },
    {
      name: 'tool metadata',
      row: {
        ...resultPost,
        parts: [
          {
            type: 'tool',
            tool: 'query',
            tool_use_id: 'q1',
            args: {},
            state: 'output-available',
            scheduled_run_result: { v: 1, run_id: 'run_1' },
          },
        ],
      },
      expected: undefined,
    },
    {
      name: 'marker in text',
      row: {
        ...resultPost,
        parts: [{ type: 'text', text: '{"scheduled_run_result":{"v":1,"run_id":"run_1"}}' }],
      },
      expected: undefined,
    },
  ] satisfies { name: string; row: HistoryMessage; expected: string | undefined }[])(
    'recognizes canonical result provenance only for $name',
    ({ row, expected }) => {
      const state = run([{ type: 'history', brand: 'Agnes', messages: [row] }])
      expect(messages(state)[0]?.producerRunId).toBe(expected)
      expect(messages(state)[0]?.parts.length).toBe(1)
    },
  )

  it('restores steering outcomes and keeps a confirmed result across late uncertain feedback', () => {
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          {
            id: 'rejected-row',
            role: 'user',
            content: 'Rejected change',
            client_msg_id: 'steer:rejected',
            turn_id: 'turn-1',
            parts: [
              {
                type: 'text',
                text: 'Rejected change',
                steering: {
                  turn_id: 'turn-1',
                  client_msg_id: 'rejected',
                  status: 'rejected',
                  reason: 'too_late',
                },
              },
            ],
          },
          {
            id: 'unknown-row',
            role: 'user',
            content: 'Uncertain change',
            client_msg_id: 'steer:unknown',
            turn_id: 'turn-1',
            parts: [
              {
                type: 'text',
                text: 'Uncertain change',
                steering: {
                  turn_id: 'turn-1',
                  client_msg_id: 'unknown',
                  status: 'unconfirmed',
                  reason: 'delivery_unconfirmed',
                },
              },
            ],
          },
        ],
      },
      frame({
        type: 'steer_result',
        client_msg_id: 'unknown',
        turn_id: 'turn-1',
        status: 'delivered',
        message_id: 'unknown-row',
      }),
      frame({
        type: 'steer_result',
        client_msg_id: 'unknown',
        turn_id: 'turn-1',
        status: 'unconfirmed',
        message_id: 'unknown-row',
      }),
      frame({
        type: 'steer_result',
        client_msg_id: 'rejected',
        turn_id: 'turn-1',
        status: 'requested',
        message_id: 'rejected-row',
      }),
    ])
    expect(
      messages(state).map((m) => ({
        text: m.parts,
        steering: m.steering?.status,
        delivery: m.status,
      })),
    ).toEqual([
      {
        text: [{ type: 'text', text: 'Rejected change' }],
        steering: 'rejected',
        delivery: undefined,
      },
      {
        text: [{ type: 'text', text: 'Uncertain change' }],
        steering: 'delivered',
        delivery: undefined,
      },
    ])
  })

  it('keeps one streaming answer when a persisted amendment targets its current turn', () => {
    const state = run([
      { type: 'send', clientMsgId: 'q1', text: 'Review invoices', at: '2026-11-02T12:00:00Z' },
      frame({ type: 'token', turn_id: 'turn-1', text: 'Reviewing ' }),
      {
        type: 'steer',
        clientMsgId: 'amend-1',
        text: 'Use euros',
        turnId: 'turn-1',
        at: '2026-11-02T12:00:01Z',
      },
      frame({
        type: 'steer_result',
        client_msg_id: 'amend-1',
        turn_id: 'turn-1',
        status: 'requested',
        message_id: 'saved-amendment',
      }),
      frame({ type: 'token', turn_id: 'turn-1', text: 'in euros' }),
    ])
    expect(messages(state).filter((m) => m.role === 'assistant')).toMatchObject([
      { turnId: 'turn-1', streaming: true, parts: [{ type: 'text', text: 'Reviewing in euros' }] },
    ])
    expect(messages(state).find((m) => m.clientMsgId === 'steer:amend-1')).toMatchObject({
      turnId: 'turn-1',
      persistedId: 'saved-amendment',
      parts: [{ type: 'text', text: 'Use euros' }],
    })
    expect(state.turnInFlight).toBe(true)
  })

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

  it('settles a step the admin change card took over as done, stored or live', () => {
    const waiting =
      'Error executing tool admin_knowledge_digest_delete: 409 Conflict — waits on a card. (admin_change_waiting_on_card) Details: {"request_id": "c1"}'
    const stored = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          {
            id: 'a1',
            role: 'assistant',
            content: '',
            parts: [
              {
                type: 'tool',
                tool: 'admin_knowledge_digest_delete',
                tool_use_id: 't1',
                state: 'output-error',
                args: {},
                result: waiting,
                is_error: true,
              },
            ],
          },
        ],
      },
    ])
    const live = run([
      frame({
        type: 'tool_call',
        tool: 'admin_knowledge_digest_delete',
        tool_use_id: 't2',
        args: {},
      }),
      frame({ type: 'tool_result', tool_use_id: 't2', result: waiting, is_error: true }),
    ])
    const states = [stored, live].flatMap((state) =>
      messages(state).flatMap((m) => m.parts.flatMap((p) => (p.type === 'tool' ? [p.state] : []))),
    )
    expect(states).toEqual(['output-available', 'output-available'])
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

  it('marks an answer that arrives finished in one frame as arrived live', () => {
    const [answer] = messages(
      run([
        frame({
          type: 'assistant_message',
          content: 'Made it',
          parts: [{ type: 'text', text: 'Made it' }],
        }),
      ]),
    )
    expect(answer?.streaming).toBe(false)
    expect(answer?.arrivedLive).toBe(true)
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

  it.each([
    ['session_plugins_changed', readOnlyCopy('session_plugins_changed'), undefined],
    ['artifact_not_found', 'That artifact is gone.', undefined],
    ['engine_error', 'boom', 'engine_error: boom'],
    ['session_plugins_changed', '', 'session_plugins_changed'],
  ])('shows %s details only when "%s" adds to the shown copy', (kind, message, details) => {
    const shown = notices(run([frame({ type: 'error', kind, message })]))
    expect(shown).toHaveLength(1)
    expect(shown[0]?.details).toBe(details)
  })

  it.each(['session_plugins_changed', 'session_awaiting_import', 'computers_disabled'])(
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

  it.each([
    ['half', false],
    ['', false],
    ['half', true],
  ] as const)(
    'says a stopped answer was stopped with text "%s" and completed tool %s',
    (text, withTool) => {
      const state = run([frame({ type: 'token', text: 'half' }), frame({ type: 'cancelled' })])
      expect(notices(state)).toEqual([
        expect.objectContaining({ tone: 'info', text: 'This answer was stopped.' }),
      ])
      expect(state.turnInFlight).toBe(false)
      const completed: HistoryMessage = {
        id: 'completed-answer',
        role: 'assistant',
        turn_id: 'completed-turn',
        content: 'Completed answer',
      }
      const parts = [
        ...(text ? [{ type: 'text' as const, text }] : []),
        ...(withTool
          ? [
              {
                type: 'tool' as const,
                tool_use_id: 'completed-tool',
                tool: 'Query',
                args: {},
                state: 'output-available' as const,
                result: 'Done',
              },
            ]
          : []),
      ]
      const partial: HistoryMessage = {
        id: 'stopped-answer',
        role: 'assistant',
        turn_id: 'stopped-turn',
        content: text,
        parts,
        tool_calls: [{ interrupted: true, reason: 'stopped_by_user' }],
      }
      const pending = run([
        { type: 'history', brand: 'Agnes', messages: [completed] },
        frame({ type: 'token', turn_id: 'stopped-turn', text }),
        frame({
          type: 'assistant_message',
          turn_id: 'stopped-turn',
          content: text,
          parts,
          interrupted_reason: 'stopped_by_user',
        }),
        frame({
          type: 'turn_state',
          turn_id: 'stopped-turn',
          outcome: 'stopped',
          exec_state: 'ended',
          evidence: 'unverified',
          stop: 'requested',
        }),
        frame({
          type: 'turn_state',
          turn_id: 'completed-turn',
          outcome: 'stopped',
          exec_state: 'ended',
          evidence: 'verified',
          stop: 'confirmed',
        }),
      ])
      expect(
        notices(pending).filter((notice) => notice.text === 'This answer was stopped.'),
      ).toEqual([])
      const stopped = run(
        [
          frame({
            type: 'turn_state',
            turn_id: 'stopped-turn',
            evidence: 'verified',
            stop: 'confirmed',
          }),
        ],
        pending,
      )
      expect(notices(stopped)).toEqual([
        expect.objectContaining({ tone: 'info', text: 'This answer was stopped.' }),
      ])
      expect(stopProofCandidates([partial, completed])).toEqual(['stopped-turn'])
      const reopened = run(
        [{ type: 'history', brand: 'Agnes', messages: [partial, completed] }],
        stopped,
      )
      expect(notices(reopened)).toEqual([
        expect.objectContaining({ tone: 'info', text: 'This answer was stopped.' }),
      ])
      expect(messages(reopened)).toHaveLength(2)
      const answer = messages(reopened).find((message) => message.turnId === 'stopped-turn')
      expect(answer?.parts.filter((part) => part.type === 'text')).toEqual(
        text ? [{ type: 'text', text }] : [],
      )
      expect(answer?.parts.filter((part) => part.type === 'tool')).toMatchObject(
        withTool
          ? [{ tool_use_id: 'completed-tool', state: 'output-available', result: 'Done' }]
          : [],
      )
      expect(
        messages(reopened).find((message) => message.turnId === 'completed-turn')?.parts,
      ).toEqual([{ type: 'text', text: 'Completed answer' }])
    },
  )

  it('keeps a reaction turn that stays silent out of the transcript and names the reaction while it decides', () => {
    const deciding = run([
      frame({ type: 'assistant_message', content: 'Shall I build it?', turn_id: 'a' }),
      frame({ type: 'done', turn_id: 'a' }),
      frame({ type: 'activity', kind: 'reaction', emoji: '👎' }),
      frame({ type: 'activity', kind: 'thinking' }),
    ])
    expect(deciding.activity).toEqual({ kind: 'reaction', tool: null, emoji: '👎' })
    const dropped = run([frame({ type: 'activity', kind: 'reaction', emoji: null })], deciding)
    expect(dropped.activity).toBeNull()
    expect(dropped.turnInFlight).toBe(false)
    const state = run(
      [
        frame({ type: 'assistant_message', content: '', parts: [], turn_id: 'b' }),
        frame({ type: 'done', turn_id: 'b' }),
      ],
      deciding,
    )
    expect(messages(state).map((m) => m.parts)).toEqual([
      [{ type: 'text', text: 'Shall I build it?' }],
    ])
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

  it('shows a message sent mid-answer as waiting until the agent takes it, then answers below it', () => {
    const waiting = (state: TranscriptState) =>
      messages(state)
        .filter((m) => m.waiting)
        .map((m) => m.turnId)
    const sent = run([
      { type: 'send', clientMsgId: 'm1', text: 'revenue 2024?', at: 'now' },
      frame({ type: 'user_message_ack', client_msg_id: 'm1', message_id: 'p1', turn_id: 'a' }),
      frame({ type: 'tool_call', tool_use_id: 't1', tool: 'query', args: {}, turn_id: 'a' }),
      frame({ type: 'token', text: 'Revenue in 2024 ', turn_id: 'a' }),
      { type: 'send', clientMsgId: 'm2', text: 'and 2025?', at: 'now' },
      frame({ type: 'user_message_ack', client_msg_id: 'm2', message_id: 'p2', turn_id: 'b' }),
    ])
    expect(waiting(sent)).toEqual(['b'])
    expect(run([frame({ type: 'follow_up_taken', turn_ids: ['a'] })], sent)).toBe(sent)
    const taken = run(
      [
        frame({ type: 'follow_up_taken', turn_ids: ['b'] }),
        frame({ type: 'token', text: '2024: 10, 2025: 12', turn_id: 'a' }),
      ],
      sent,
    )
    expect(waiting(taken)).toEqual([])
    expect(messages(taken).map((m) => [m.role, m.parts.map((part) => part.type)])).toEqual([
      ['user', ['text']],
      ['user', ['text']],
      ['assistant', ['tool', 'text']],
    ])
    expect(messages(taken).at(-1)?.parts.at(-1)).toEqual({
      type: 'text',
      text: '2024: 10, 2025: 12',
    })
    expect(waiting(run([frame({ type: 'done', turn_id: 'b' })], sent))).toEqual([])
    const otherViewer = run([
      frame({ type: 'tool_call', tool_use_id: 't1', tool: 'query', args: {}, turn_id: 'a' }),
      frame({ type: 'token', text: 'Revenue in 2024 ', turn_id: 'a' }),
      frame({ type: 'follow_up_taken', turn_ids: ['b'] }),
    ])
    expect(messages(otherViewer).map((m) => m.parts.map((part) => part.type))).toEqual([['tool']])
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

  describe('when no chat engine is set up', () => {
    const engineMissing = frame({
      type: 'error',
      kind: 'provider_not_configured',
      message: 'no chat engine',
      client_msg_id: 'm1',
      persisted: true,
    })
    const awaitingImport = frame({
      type: 'error',
      kind: 'session_awaiting_import',
      message: readOnlyCopy('session_awaiting_import'),
      client_msg_id: 'm1',
      persisted: true,
    })

    it('says so once, without an Ask again that cannot work', () => {
      const state = run([
        { type: 'send', clientMsgId: 'm1', text: 'Why did revenue drop?', at: 'now' },
        engineMissing,
      ])
      expect(notices(state)).toEqual([
        expect.objectContaining({
          text: "Chat isn't set up on this instance yet, so Agnes can't answer. Your question is saved.",
          cause: 'engine',
          retry: false,
          askAgainId: undefined,
        }),
      ])
    })

    it('drops the misleading "started before the upgrade" notice that follows it', () => {
      const state = run([
        { type: 'send', clientMsgId: 'm1', text: 'Why did revenue drop?', at: 'now' },
        engineMissing,
        awaitingImport,
      ])
      expect(notices(state).map((n) => n.cause)).toEqual(['engine'])
      expect(state.readOnly).toBeFalsy()
    })

    it('replaces it when the engine notice arrives second', () => {
      const state = run([
        { type: 'send', clientMsgId: 'm1', text: 'Why did revenue drop?', at: 'now' },
        awaitingImport,
        engineMissing,
      ])
      expect(notices(state).map((n) => n.cause)).toEqual(['engine'])
      expect(state.readOnly).toBeFalsy()
    })

    it('keeps the upgrade notice when the engine is fine', () => {
      const state = run([
        { type: 'send', clientMsgId: 'm1', text: 'Hi', at: 'now' },
        awaitingImport,
      ])
      expect(notices(state)).toHaveLength(1)
      expect(state.readOnly).toBe(true)
    })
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

  it.each([
    ['subprocess_crashed', undefined],
    ['engine_error', 't1'],
  ])('keeps a completed answer successful after a late %s (%s)', (kind, turnId) => {
    const completed = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'token', text: 'The total is 400 USD.', turn_id: 't1' }),
      frame({ type: 'assistant_message', content: 'The total is 400 USD.', turn_id: 't1' }),
      frame({ type: 'done', turn_id: 't1' }),
    ])
    const state = run(
      [frame({ type: 'error', kind, message: 'subprocess_crashed', turn_id: turnId })],
      completed,
    )
    expect(messages(state)).toEqual(messages(completed))
    expect(messages(state).at(-1)?.status).toBeUndefined()
    expect(state.turnInFlight).toBe(false)
    expect(notices(state)).toEqual([expect.objectContaining({ tone: 'info', retry: false })])
  })

  it('leaves an idle answer intact while the server automatically recovers its runner', () => {
    const completed = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'user_message_ack', client_msg_id: 'm1', message_id: 'db-1' }),
      frame({ type: 'assistant_message', content: '400 USD', turn_id: 't1' }),
      frame({ type: 'done', turn_id: 't1' }),
    ])
    const recovered = run(
      [
        frame({ type: 'error', kind: 'subprocess_crashed', auto_respawn: true }),
        frame({ type: 'ready', turn_in_flight: false }),
      ],
      completed,
    )
    expect(recovered).toEqual(completed)
    const failed = run(
      [frame({ type: 'error', kind: 'subprocess_crashed', auto_respawn: false })],
      completed,
    )
    expect(messages(failed)).toEqual(messages(completed))
    expect(notices(failed)).toEqual([])
  })

  it.each(['engine_error', 'subprocess_crashed'])(
    'fails the active answer on %s but leaves a newer turn running on a stale error',
    (kind) => {
      const active = run([
        { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
        frame({ type: 'token', text: 'Working', turn_id: 't1' }),
      ])
      const failed = run(
        [
          frame({
            type: 'error',
            kind,
            auto_respawn: true,
            message: 'subprocess_crashed',
            turn_id: 't1',
          }),
        ],
        active,
      )
      expect(failed.turnInFlight).toBe(false)
      expect(messages(failed).at(-1)).toMatchObject({ status: 'failed', streaming: false })
      expect(notices(failed)).toEqual([expect.objectContaining({ tone: 'error', retry: true })])
      const pending = run([{ type: 'send', clientMsgId: 'm2', text: 'next', at: 'now' }], failed)
      expect(pending.activeTurnId).toBeUndefined()
      const staleBeforeToken = run(
        [
          frame({
            type: 'error',
            kind: 'engine_error',
            message: 'subprocess_crashed',
            turn_id: 't1',
          }),
        ],
        pending,
      )
      expect(staleBeforeToken.turnInFlight).toBe(true)
      expect(messages(staleBeforeToken)).toEqual(messages(pending))
      const newer = run([frame({ type: 'token', text: 'New answer', turn_id: 't2' })], pending)
      expect(newer.activeTurnId).toBe('t2')
      const stale = run(
        [
          frame({
            type: 'error',
            kind: 'engine_error',
            message: 'subprocess_crashed',
            turn_id: 't1',
          }),
        ],
        newer,
      )
      expect(messages(stale)).toEqual(messages(newer))
      expect(stale.turnInFlight).toBe(true)
      expect(messages(stale).at(-1)).toMatchObject({ streaming: true })
      expect(notices(stale).at(-1)).toMatchObject({ tone: 'info', retry: false })
      const continued = run([frame({ type: 'token', text: ' continues', turn_id: 't2' })], stale)
      expect(messages(continued).map((message) => message.turnId)).toEqual([
        undefined,
        't1',
        undefined,
        't2',
      ])
      expect(messages(continued).at(-1)?.parts).toEqual([
        { type: 'text', text: 'New answer continues' },
      ])
    },
  )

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

  it('keeps a saved queued question stoppable until dispatch and preserves real crash errors', () => {
    const queued = run([
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({
        type: 'user_message_ack',
        client_msg_id: 'm1',
        message_id: 'db-1',
        turn_id: 't1',
        state: 'queued',
      }),
      frame({ type: 'ready', turn_in_flight: false }),
      frame({ type: 'error', kind: 'subprocess_crashed', auto_respawn: true }),
    ])
    expect(queued.turnInFlight).toBe(true)
    expect(queued.queuedTurnIds).toEqual(['t1'])
    expect(messages(queued)[0]).toMatchObject({
      persistedId: 'db-1',
      turnId: 't1',
      status: undefined,
    })
    expect(notices(queued)).toEqual([])
    const active = run(
      [
        frame({ type: 'turn_state', turn_id: 't1', exec_state: 'reserved' }),
        frame({ type: 'token', turn_id: 't1', text: 'Working' }),
        frame({ type: 'error', kind: 'subprocess_crashed', turn_id: 't1', auto_respawn: true }),
      ],
      queued,
    )
    expect(active.queuedTurnIds).toEqual([])
    expect(active.turnInFlight).toBe(false)
    expect(notices(active)).toHaveLength(1)
    const stopped = run(
      [
        frame({
          type: 'turn_state',
          turn_id: 't1',
          stop: 'confirmed',
        }),
      ],
      queued,
    )
    expect(stopped.turnInFlight).toBe(false)
    expect(stopped.queuedTurnIds).toEqual([])
  })

  it('keeps a new attempt open across an older late turn outcome before its first token', () => {
    const sending = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [
          { id: 'old-user', role: 'user', content: 'Earlier question', turn_id: 'old-turn' },
          { id: 'old-answer', role: 'assistant', content: 'Earlier answer', turn_id: 'old-turn' },
        ],
      },
      { type: 'send', clientMsgId: 'new-question', text: 'Continue', at: 'now' },
    ])
    const late = run(
      [
        frame({
          type: 'turn_state',
          turn_id: 'old-turn',
          exec_state: 'ended',
          outcome: 'completed',
          late: true,
        }),
      ],
      sending,
    )
    expect(late.turnInFlight).toBe(true)
    expect(messages(late)).toEqual(messages(sending))
    const active = run([frame({ type: 'token', turn_id: 'new-turn', text: 'New answer' })], late)
    expect(active.activeTurnId).toBe('new-turn')
    expect(active.turnInFlight).toBe(true)
    expect(messages(active).at(-1)?.parts).toEqual([{ type: 'text', text: 'New answer' }])
    const completed = run(
      [
        frame({
          type: 'turn_state',
          turn_id: 'new-turn',
          exec_state: 'ended',
          outcome: 'completed',
        }),
      ],
      active,
    )
    expect(completed.turnInFlight).toBe(false)
  })

  it('keeps an authoritative terminal turn ahead of its late queued acknowledgement', () => {
    const state = run([
      frame({ type: 'admission_ready', protocol: 1 }),
      { type: 'send', clientMsgId: 'm1', text: 'hi', at: 'now' },
      frame({ type: 'turn_state', turn_id: 't1', exec_state: 'pending' }),
      frame({
        type: 'turn_state',
        turn_id: 't1',
        exec_state: 'ended',
        outcome: 'stopped',
        stop: 'confirmed',
      }),
      frame({
        type: 'user_message_ack',
        client_msg_id: 'm1',
        message_id: 'db-1',
        turn_id: 't1',
        state: 'queued',
      }),
    ])
    expect(state.turnInFlight).toBe(false)
    expect(state.queuedTurnIds).toEqual([])
    expect(messages(state)[0]).toMatchObject({
      persistedId: 'db-1',
      turnId: 't1',
      status: undefined,
    })
    const sending = run([{ type: 'send', clientMsgId: 'm2', text: 'continue', at: 'later' }], state)
    const late = run(
      [frame({ type: 'user_message_ack', client_msg_id: 'm1', turn_id: 't1', state: 'stopped' })],
      sending,
    )
    expect(late.turnInFlight).toBe(true)
    const settled = run(
      [frame({ type: 'user_message_ack', client_msg_id: 'm2', turn_id: 't2', state: 'completed' })],
      late,
    )
    expect(settled.turnInFlight).toBe(false)
    const legacy = run(
      [
        { type: 'send', clientMsgId: 'legacy', text: 'saved earlier', at: 'later' },
        frame({
          type: 'user_message_ack',
          client_msg_id: 'legacy',
          message_id: 'old-row',
          turn_id: 'historical-turn',
          duplicate: true,
          state: 'saved',
        }),
      ],
      settled,
    )
    expect(legacy.turnInFlight).toBe(false)
    const active = run(
      [
        { type: 'send', clientMsgId: 'current', text: 'new question', at: 'later' },
        frame({ type: 'token', turn_id: 'current-turn', text: 'answering now' }),
      ],
      legacy,
    )
    const retained = run(
      [
        frame({
          type: 'user_message_ack',
          client_msg_id: 'current',
          turn_id: 'historical-turn',
          state: 'saved',
          duplicate: true,
        }),
      ],
      active,
    )
    expect(retained.turnInFlight).toBe(true)
    expect(retained.activeTurnId).toBe('current-turn')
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

  it('says nothing about a restart while nothing is running', () => {
    const state = run([
      frame({ type: 'ready', turn_in_flight: false }),
      frame({ type: 'error', kind: 'server_restarting' }),
      frame({ type: 'ready', turn_in_flight: false }),
    ])
    expect(notices(state)).toHaveLength(0)
  })

  it('shows the restart notice only until the conversation is back', () => {
    const during = run([
      frame({ type: 'token', text: 'Looking' }),
      frame({ type: 'error', kind: 'server_restarting' }),
    ])
    expect(notices(during).map((n) => n.id)).toEqual(['restarting'])
    const after = run([
      frame({ type: 'token', text: 'Looking' }),
      frame({ type: 'error', kind: 'server_restarting' }),
      frame({ type: 'ready', turn_in_flight: false }),
    ])
    expect(notices(after)).toHaveLength(0)
    const answering = run([
      frame({ type: 'token', text: 'Looking' }),
      frame({ type: 'error', kind: 'server_restarting' }),
      { type: 'serverBack' },
    ])
    expect(notices(answering)).toHaveLength(0)
    const idleAgain = run([
      frame({ type: 'token', text: 'Looking' }),
      frame({ type: 'error', kind: 'server_restarting' }),
      { type: 'serverBack' },
      frame({ type: 'ready', turn_in_flight: false }),
      frame({ type: 'error', kind: 'server_restarting' }),
    ])
    expect(notices(idleAgain)).toHaveLength(0)
  })

  it('explains a message sent while an idle restart is still under way', () => {
    const steps = [
      frame({ type: 'ready', turn_in_flight: false }),
      frame({ type: 'error', kind: 'server_restarting' }),
      { type: 'send', clientMsgId: 'q1', text: 'q', at: '2026-11-05T09:00:00Z' },
    ] as const
    expect(notices(run([...steps])).map((n) => n.id)).toEqual(['restarting'])
    expect(notices(run([...steps, frame({ type: 'ready', turn_in_flight: true })]))).toHaveLength(0)
    const sentAfterBack = run([
      steps[0],
      steps[1],
      frame({ type: 'ready', turn_in_flight: false }),
      steps[2],
    ])
    expect(notices(sentAfterBack)).toHaveLength(0)
    expect(notices(run([steps[0], steps[1], { type: 'serverBack' }, steps[2]]))).toHaveLength(0)
    const retried = run([steps[0], steps[1], { type: 'resend', clientMsgId: 'q0' }])
    expect(notices(retried).map((n) => n.id)).toEqual(['restarting'])
  })

  it('keeps the restart notice across a history reload', () => {
    const state = run([
      { type: 'send', clientMsgId: 'q1', text: 'q', at: '2026-11-05T09:00:00Z' },
      frame({ type: 'error', kind: 'server_restarting' }),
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

  it('offers to ask again under an answer a restart interrupted, but not under a timed-out question', () => {
    const marker = (reason: string) => ({
      id: `a-${reason}`,
      role: 'assistant' as const,
      content: 'half an answer',
      tool_calls: [{ interrupted: true, reason }],
    })
    const state = run([
      {
        type: 'history',
        brand: 'Agnes',
        messages: [marker('server_restarting'), marker('human_input_timeout')],
      },
    ])
    expect(notices(state).map((n) => [n.text.split(' ')[0], n.reask === true])).toEqual([
      ['The', true],
      [expect.any(String), false],
    ])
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

  it('adds a pending admin change decision for a request frame and settles it on a resolved frame', () => {
    const asked = run([
      frame({
        type: 'admin_change_request',
        request_id: 'c1',
        digest: 'sha256:abc',
        preview: { summary: 'Register the table orders.', why: ['Needs a look.'] },
        turn_id: 't1',
      }),
    ])
    expect(asked.decisions.c1).toMatchObject({
      kind: 'admin_change',
      decision: null,
      digest: 'sha256:abc',
      askReason: ['Needs a look.'],
    })
    const settled = transcriptReducer(
      asked,
      frame({ type: 'admin_change_resolved', request_id: 'c1', state: 'declined' }),
    )
    expect(settled.decisions.c1).toMatchObject({ kind: 'admin_change', decision: 'declined' })
  })

  it('adds a done item for a done frame once', () => {
    const done = frame({
      type: 'admin_change_done',
      request_id: 'c2',
      summary: 'Create the data app.',
      status: 200,
      failed: false,
    })
    const state = run([done, done])
    expect(state.items.filter((i) => i.kind === 'admin_change_done')).toEqual([
      {
        kind: 'admin_change_done',
        requestId: 'c2',
        summary: 'Create the data app.',
        status: 200,
        failed: false,
        turnId: undefined,
      },
    ])
  })

  it('sets the outside content state from an outside_content frame', () => {
    const state = run([
      frame({
        type: 'outside_content',
        tainted: true,
        sources: [{ source_kind: 'web', source_label: 'example.com', first_seen_at: 'now' }],
      }),
    ])
    expect(state.outsideContent.tainted).toBe(true)
    expect(state.outsideContent.sources).toEqual([
      { kind: 'web', label: 'example.com', firstSeenAt: 'now' },
    ])
  })
})

describe('a clear at the length limit', () => {
  it('sits above the message being sent and leaves its turn running', () => {
    const sent = run([{ type: 'send', clientMsgId: 'c1', text: 'Add a step', at: 'now' }])
    const cleared = run(
      [frame({ type: 'context_cleared', message_id: 'auto', reason: 'length_limit' })],
      sent,
    )
    expect(cleared.items[0]).toEqual({
      kind: 'cleared',
      cleared: { id: 'auto', reason: 'length_limit' },
    })
    expect(cleared.items.slice(1)).toEqual(sent.items)
    expect({ ...cleared, items: sent.items }).toEqual(sent)
  })
})

describe('a clear acknowledged and echoed to the tab', () => {
  it('leaves only its divider, never a /clear message', () => {
    const state = run([
      { type: 'send', clientMsgId: 'c1', text: '/clear', at: 'now' },
      frame({ type: 'user_message_ack', client_msg_id: 'c1', message_id: 'marker' }),
      frame({ type: 'context_cleared', message_id: 'marker', client_msg_id: 'c1' }),
      frame({ type: 'user_msg', content: '/clear', message_id: 'marker', client_msg_id: 'c1' }),
    ])
    expect(state.items.map((item) => item.kind)).toEqual(['cleared'])
  })
})

describe('continued topic marker', () => {
  it('turns a continued_from row into a continued item', () => {
    const row = {
      id: 'm9',
      role: 'system',
      content: '',
      created_at: '2026-11-30T10:44:00Z',
      parts: [
        {
          type: 'continued_from',
          source_session_id: 'chat_main',
          source_message_id: 'msg_a1',
          source_title: 'Revenue analyst',
          at: '2026-11-30T10:44:00Z',
        },
      ],
    } as unknown as HistoryMessage
    const state = run([{ type: 'history', brand: 'Agnes', messages: [row] }])
    expect(state.items).toEqual([
      {
        kind: 'continued',
        continued: {
          id: 'm9',
          sourceSessionId: 'chat_main',
          sourceMessageId: 'msg_a1',
          sourceTitle: 'Revenue analyst',
          at: '2026-11-30T10:44:00Z',
        },
      },
    ])
  })
})
