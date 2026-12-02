import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { boundConversation } from '../agnes-panel/panel'
import type { OpenSocket, SocketHandlers } from '../chat/stream'
import { answersFrom, useAskThread } from './useAskThread'

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })

afterEach(() => vi.unstubAllGlobals())

function setup({
  bound,
  messages,
  statuses = [],
  onDone,
}: {
  bound: boolean
  messages?: () => unknown[]
  statuses?: string[]
  onDone?: (turn: { chatId: string; turnId: string | null }) => void
}) {
  const created: string[] = []
  const tickets: string[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const url = new URL(request.url)
    if (url.pathname === '/api/chat/sessions' && request.method === 'GET')
      return json(bound ? [{ id: 'old', artifact_chat: { bound: true } }] : [])
    if (url.pathname === '/api/chat/sessions') {
      created.push('new')
      return json({ id: 'new', ws_url: 'ws://localhost/new?ticket=first' })
    }
    if (url.pathname.endsWith('/messages') && messages)
      return json({ messages: messages(), next_cursor: null })
    if (url.pathname.endsWith('/messages'))
      return json({
        messages: [
          { id: 'm1', role: 'user', content: 'What drove ARR?', turn_id: 't0' },
          { id: 'm2', role: 'assistant', content: 'North America.', turn_id: 't0' },
        ],
        next_cursor: null,
      })
    const id = url.pathname.split('/').at(-2)!
    if (url.pathname.endsWith('/ticket')) {
      tickets.push(id)
      return json({ ws_url: `ws://localhost/${id}?ticket=fresh`, turn_in_flight: false })
    }
    if (url.pathname.endsWith('/status'))
      return json({ state: statuses.shift() ?? 'idle', turns: [] })
    throw new Error(`Unexpected request: ${request.method} ${url.pathname}`)
  })
  const sockets: { handlers: SocketHandlers; sent: Record<string, unknown>[] }[] = []
  const socket: OpenSocket = (_url, handlers) => {
    const s = { handlers, sent: [] as Record<string, unknown>[] }
    sockets.push(s)
    queueMicrotask(() => {
      handlers.onOpen()
      handlers.onMessage(JSON.stringify({ type: 'ready', steering_supported: true }))
    })
    return {
      isOpen: () => true,
      send: (data) => s.sent.push(JSON.parse(data)),
      close: () => undefined,
    }
  }
  const api = createApiClient('csrf', 'http://localhost')
  const hook = renderHook(() =>
    useAskThread(api, {
      scope: 'a1',
      resume: (client) => boundConversation(client, 'a1'),
      start: (client) => client.createDiscuss('a1', true),
      onDone,
      socket,
    }),
  )
  const frame = (value: Record<string, unknown>) =>
    act(() => sockets.at(-1)!.handlers.onMessage(JSON.stringify(value)))
  const asked = async () => {
    await waitFor(() => expect(sockets.at(-1)?.sent.some((f) => f.type === 'user_msg')).toBe(true))
    const msg = sockets.at(-1)!.sent.find((f) => f.type === 'user_msg')!
    frame({ type: 'user_message_ack', client_msg_id: msg.client_msg_id, turn_id: 't1' })
  }
  return { hook, created, tickets, sockets, frame, asked }
}

it('continues the bound conversation instead of starting a new one', async () => {
  const t = setup({ bound: true })
  await waitFor(() => expect(t.hook.result.current.answer?.text).toBe('North America.'))
  expect(t.hook.result.current.chatId).toBe('old')
  void act(() => void t.hook.result.current.ask('And EMEA?'))
  await t.asked()
  expect(t.created).toEqual([])
  expect(t.tickets).toContain('old')
  expect(t.hook.result.current.history.map((a) => a.turnId)).toEqual(['t0'])
  expect(t.hook.result.current.answer?.turnId).toBe('t1')
})

it('lets the reader approve a tool mid-answer and finishes the answer', async () => {
  const t = setup({ bound: false })
  await waitFor(() => expect(t.hook.result.current.resuming).toBe(false))
  void act(() => void t.hook.result.current.ask('Fix the typo'))
  await t.asked()
  expect(t.created).toEqual(['new'])
  t.frame({
    type: 'approval_request',
    request_id: 'r1',
    tool: 'artifact_edit',
    command: '',
    reason: '',
    timeout_seconds: 60,
    turn_id: 't1',
  })
  expect(t.hook.result.current.answer?.approval?.requestId).toBe('r1')
  act(() => t.hook.result.current.decide('allow'))
  expect(t.sockets.at(-1)!.sent).toContainEqual({
    type: 'approval_decision',
    request_id: 'r1',
    decision: 'allow',
  })
  t.frame({ type: 'approval_resolved', request_id: 'r1', decision: 'allow', turn_id: 't1' })
  t.frame({ type: 'token', text: 'Done.', turn_id: 't1' })
  t.frame({ type: 'done', turn_id: 't1' })
  expect(t.hook.result.current.answer).toMatchObject({
    status: 'done',
    text: 'Done.',
    approval: { decision: 'allow' },
  })
})

it('turns a raw model failure into plain words instead of the runtime error', async () => {
  const t = setup({ bound: false })
  await waitFor(() => expect(t.hook.result.current.resuming).toBe(false))
  void act(() => void t.hook.result.current.ask('can you edit this artifact?'))
  await t.asked()
  const raw =
    'Failed to get response from the AI model; retried 5 times (total retry wait time: 5.00 seconds) Last error: Failed native model HTTP request: Server disconnected without sending a response.'
  t.frame({ type: 'error', kind: 'runner_exception', message: raw, turn_id: 't1' })
  const answer = t.hook.result.current.answer
  expect(answer?.status).toBe('failed')
  expect(answer?.error).not.toContain('HTTP request')
  expect(answer?.error).toContain('Agnes')
})

it('restores a turn that failed as failed, not as a partial answer', () => {
  const [answer] = answersFrom('c1', [
    { id: 'm1', role: 'user', content: 'can you edit this artifact?', turn_id: 't1' },
    {
      id: 'm2',
      role: 'assistant',
      content: 'Starting…',
      turn_id: 't1',
      tool_calls: [
        {
          interrupted: true,
          reason: 'turn_failed',
          error_kind: 'engine_error',
          error_message: 'Server disconnected without sending a response.',
        },
      ],
    },
  ])
  expect(answer?.status).toBe('failed')
  expect(answer?.error).not.toContain('Server disconnected')
})

it('keeps a turn that failed before writing anything', () => {
  const answers = answersFrom('c1', [
    { id: 'm1', role: 'user', content: 'Shorten the intro', turn_id: 't1' },
    {
      id: 'm2',
      role: 'assistant',
      content: '',
      turn_id: 't1',
      tool_calls: [{ interrupted: true, reason: 'turn_failed', error_kind: 'engine_error' }],
    },
  ])
  expect(answers).toHaveLength(1)
  expect(answers[0]?.status).toBe('failed')
})

it('shows the server’s own words when the conversation is closed, without a retry', async () => {
  const t = setup({ bound: false })
  await waitFor(() => expect(t.hook.result.current.resuming).toBe(false))
  void act(() => void t.hook.result.current.ask('Fix the typo'))
  await waitFor(() => expect(t.sockets.at(-1)?.sent.some((f) => f.type === 'user_msg')).toBe(true))
  const msg = t.sockets.at(-1)!.sent.find((f) => f.type === 'user_msg')!
  const closed = 'Ask Agnes is turned off for this artifact, so this conversation is closed.'
  t.frame({ type: 'error', kind: 'companion_access', message: closed })
  t.frame({
    type: 'user_message_nack',
    client_msg_id: msg.client_msg_id,
    reason: 'companion_access',
  })
  expect(t.hook.result.current.answer).toMatchObject({
    status: 'failed',
    error: closed,
    retryable: false,
  })
})

const SELECTION = {
  exact: 'Bookings beat the weekly target',
  prefix: '',
  suffix: '',
  target: { ref: 'a1', version: 1 },
}

it('resends a refused selection ask with the passage quoted in the message', async () => {
  const t = setup({ bound: false })
  await waitFor(() => expect(t.hook.result.current.resuming).toBe(false))
  void act(
    () =>
      void t.hook.result.current.ask('shorten this passage', {
        selection: SELECTION,
      } as never),
  )
  await waitFor(() => expect(t.sockets.at(-1)?.sent.some((f) => f.type === 'user_msg')).toBe(true))
  const first = t.sockets.at(-1)!.sent.find((f) => f.type === 'user_msg')!
  t.frame({
    type: 'user_message_nack',
    client_msg_id: first.client_msg_id,
    reason: 'artifact_chat_disabled',
  })
  await waitFor(() =>
    expect(t.sockets.at(-1)!.sent.filter((f) => f.type === 'user_msg')).toHaveLength(2),
  )
  const second = t.sockets.at(-1)!.sent.filter((f) => f.type === 'user_msg')[1]!
  expect(String(second.text)).toContain('> Bookings beat the weekly target')
  expect(second.selection).toBeUndefined()
  expect(t.hook.result.current.answer).toMatchObject({
    question: 'shorten this passage',
    quote: 'Bookings beat the weekly target',
    status: 'starting',
  })
})

it('shows a refused message as failed instead of waiting forever', async () => {
  const t = setup({ bound: false })
  await waitFor(() => expect(t.hook.result.current.resuming).toBe(false))
  void act(() => void t.hook.result.current.ask('What changed?'))
  await waitFor(() => expect(t.sockets.at(-1)?.sent.some((f) => f.type === 'user_msg')).toBe(true))
  const msg = t.sockets.at(-1)!.sent.find((f) => f.type === 'user_msg')!
  t.frame({ type: 'user_message_nack', client_msg_id: msg.client_msg_id, reason: 'rate_limited' })
  expect(t.hook.result.current.answer?.status).toBe('failed')
  expect(t.hook.result.current.answer?.error).toBeTruthy()
})

it('picks a running turn back up after a reload and finishes it', async () => {
  let done = false
  const onDone = vi.fn()
  const t = setup({
    bound: true,
    statuses: ['running', 'running', 'idle'],
    onDone,
    messages: () => [
      { id: 'm1', role: 'user', content: 'change "31%" to "34%"', turn_id: 't9' },
      ...(done ? [{ id: 'm2', role: 'assistant', content: 'Changed it.', turn_id: 't9' }] : []),
    ],
  })
  await waitFor(() =>
    expect(t.hook.result.current.answer).toMatchObject({
      question: 'change "31%" to "34%"',
      status: 'working',
    }),
  )
  done = true
  await waitFor(() => expect(t.hook.result.current.answer?.text).toBe('Changed it.'), {
    timeout: 8000,
  })
  expect(onDone).toHaveBeenCalledWith({ chatId: 'old', turnId: 't9' })
}, 10000)

it('shows a resent selection ask with its quote after a reload', () => {
  const [answer] = answersFrom('c1', [
    {
      id: 'm1',
      role: 'user',
      content:
        'shorten this passage\n\nThe passage I mean, quoted from the page:\n> Bookings beat the target.',
      turn_id: 't1',
    },
    { id: 'm2', role: 'assistant', content: 'Shortened.', turn_id: 't1' },
  ])
  expect(answer).toMatchObject({
    question: 'shorten this passage',
    quote: 'Bookings beat the target.',
  })
})
