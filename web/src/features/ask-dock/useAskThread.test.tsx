import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { boundConversation } from '../artifact-viewer/agnesPanel'
import type { OpenSocket, SocketHandlers } from '../chat/stream'
import { useAskThread } from './useAskThread'

const json = (body: unknown) =>
  new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } })

afterEach(() => vi.unstubAllGlobals())

function setup({ bound }: { bound: boolean }) {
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
    if (url.pathname.endsWith('/status')) return json({ state: 'idle', turns: [] })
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
