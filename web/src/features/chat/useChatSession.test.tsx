import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { TurnStatus } from './api'
import { EMPTY_TAKEN } from './attachments'
import { createJourneys } from './journeys'
import type { HistoryMessage } from './model'
import { forgetPending, readPending, resumable, writePending } from './pendingSubmits'
import { CLOSE, type OpenSocket, type SocketHandlers } from './stream'
import { STILL_WAITING_COPY } from './turnStatus'
import { useChatSession } from './useChatSession'

const response = (body: unknown) =>
  new Response(JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json' },
  })

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  sessionStorage.clear()
  localStorage.clear()
})

const preparationSetup = ({
  enabled = true,
  deferCreation = false,
  prepareFails = false,
  backgroundRuns = false,
  deferHistory = false,
  deferAllHistory = false,
  failFirstHistory = false,
  failLaterHistory = false,
  initialChatId = null as string | null,
  initialNewestFirst = false as boolean | null,
  history = [] as HistoryMessage[],
  turnStatus = { state: 'idle', turns: [] } as TurnStatus,
} = {}) => {
  const created: { id: string; body: unknown }[] = []
  const archived: string[] = []
  const prepared: string[] = []
  const tickets: string[] = []
  const events: string[] = []
  const messages: HistoryMessage[] = [...history]
  const historyReads: string[] = []
  const statusReads: string[] = []
  const finishHistory: (() => void)[] = []
  const finishCreation = new Map<string, () => void>()
  const finishPrepare = new Map<string, () => void>()
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const path = new URL(request.url).pathname
    if (path === '/api/chat/status/ticket') return response({ ws_url: '/status-stream' })
    if (path.endsWith('/messages')) {
      historyReads.push(path)
      if (
        (failFirstHistory && historyReads.length === 1) ||
        (failLaterHistory && historyReads.length > 1)
      )
        return new Response('unavailable', { status: 503 })
      if (deferAllHistory || (deferHistory && historyReads.length > 1)) {
        const snapshot = structuredClone(messages)
        await new Promise<void>((resolve) => finishHistory.push(resolve))
        return response(snapshot)
      }
      return response(messages)
    }
    if (path === '/api/chat/sessions') {
      const id = `c${created.length + 1}`
      created.push({ id, body: await request.json() })
      if (deferCreation) await new Promise<void>((resolve) => finishCreation.set(id, resolve))
      return response({ id, ws_url: `ws://localhost/${id}?ticket=initial` })
    }
    const id = path.split('/').at(-2)!
    if (path.endsWith('/prepare')) {
      prepared.push(id)
      if (prepareFails) throw new Error('Preparation unavailable')
      await new Promise<void>((resolve) => finishPrepare.set(id, resolve))
      return response({ started: true })
    }
    if (path.endsWith('/archived')) {
      events.push(`archive:${id}`)
      archived.push(id)
      return response({ archived: true })
    }
    if (path.endsWith('/ticket')) {
      tickets.push(id)
      return response({
        ws_url: `ws://localhost/${id}?ticket=fresh`,
        turn_in_flight: false,
        turn_status: turnStatus,
      })
    }
    if (path.endsWith('/status')) {
      statusReads.push(new URL(request.url).searchParams.get('turn_ids') ?? '')
      return response(turnStatus)
    }
    throw new Error(`Unexpected request: ${path}`)
  })
  const sockets: {
    url: string
    handlers: SocketHandlers
    sent: Record<string, unknown>[]
    closed: boolean
  }[] = []
  const openSocket: OpenSocket = (url, handlers) => {
    const socket = { url, handlers, sent: [] as Record<string, unknown>[], closed: false }
    sockets.push(socket)
    return {
      isOpen: () => !socket.closed,
      send: (data) => socket.sent.push(JSON.parse(data)),
      close: () => {
        socket.closed = true
        events.push(`close:${new URL(url).pathname.slice(1)}`)
      },
    }
  }
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const onCreated = vi.fn()
  const onFrame = vi.fn()
  const api = createApiClient('csrf', 'http://localhost')
  const choice = { memoryOff: false, agent: null as string | null }
  const hook = renderHook(
    ({ chatId, newestFirst }) =>
      useChatSession({
        api,
        chatId,
        brand: 'Agnes',
        viewerEmail: undefined,
        newestFirst,
        embeddedAgent: null,
        conversationPrewarm: enabled,
        backgroundRuns,
        journeys: createJourneys(async () => 200, false),
        onCreated,
        onLeave: vi.fn(),
        onRestoreDraft: vi.fn(),
        onResubmitted: vi.fn(),
        draftText: () => 'Private unfinished draft',
        composerAttachments: () => EMPTY_TAKEN,
        onRestoreAttachments: vi.fn(),
        memoryOff: () => choice.memoryOff,
        pickedAgent: () => choice.agent,
        onAgentRefused: vi.fn(),
        onRestoreContext: vi.fn(),
        onFrame,
        openSocket,
      }),
    { wrapper, initialProps: { chatId: initialChatId, newestFirst: initialNewestFirst } },
  )
  const frame = (index: number, value: unknown) =>
    act(() => sockets[index]!.handlers.onMessage(JSON.stringify(value)))
  const cleanup = () => {
    hook.unmount()
    for (const finish of finishPrepare.values()) finish()
    queryClient.clear()
  }
  return {
    ...hook,
    created,
    archived,
    prepared,
    tickets,
    events,
    api,
    queryClient,
    messages,
    historyReads,
    statusReads,
    finishHistory,
    finishCreation,
    finishPrepare,
    sockets,
    onCreated,
    onFrame,
    choice,
    frame,
    cleanup,
  }
}

it('finishes opening a conversation when run cards reconcile before its first history arrives', async () => {
  const t = preparationSetup({ enabled: false, initialChatId: 'c1', deferAllHistory: true })
  try {
    await waitFor(() => expect(t.finishHistory).toHaveLength(1))
    let reconciled: Promise<boolean> = Promise.resolve(true)
    act(() => {
      reconciled = t.result.current.reconcile('c1')
    })
    await act(async () => t.finishHistory.shift()?.())
    await waitFor(() => expect(t.result.current.loading).toBe(false))
    await act(() => reconciled)
    expect(t.sockets).toHaveLength(1)
  } finally {
    t.cleanup()
  }
})

it('keeps the newer history when full refresh responses arrive out of order', async () => {
  const t = preparationSetup({ enabled: false, initialChatId: 'c1', deferHistory: true })
  try {
    await waitFor(() => expect(t.sockets).toHaveLength(1))
    t.messages.push({ id: 'older', role: 'assistant', content: 'Older answer' })
    t.frame(0, { type: 'full_refresh' })
    await waitFor(() => expect(t.finishHistory).toHaveLength(1))
    t.messages.push({ id: 'newer', role: 'assistant', content: 'Newer answer' })
    t.frame(0, { type: 'full_refresh' })
    await waitFor(() => expect(t.finishHistory).toHaveLength(2))
    await act(async () => t.finishHistory[1]!())
    await act(async () => t.finishHistory[0]!())
    expect(
      t.result.current.state.items.flatMap((item) =>
        item.kind === 'message' ? [item.message.persistedId] : [],
      ),
    ).toEqual(['older', 'newer'])
    expect(t.queryClient.getQueryData(['chat', 'history', 'c1'])).toMatchObject({
      messages: t.messages,
    })
  } finally {
    t.cleanup()
  }
})

it('keeps a live context clear when an earlier history refresh resolves afterward', async () => {
  const t = preparationSetup({ enabled: false, initialChatId: 'c1', deferHistory: true })
  try {
    await waitFor(() => expect(t.sockets).toHaveLength(1))
    t.messages.push({ id: 'old-answer', role: 'assistant', content: 'Before clear' })
    t.frame(0, { type: 'full_refresh' })
    await waitFor(() => expect(t.finishHistory).toHaveLength(1))
    t.frame(0, { type: 'context_cleared', message_id: 'clear-marker' })
    await act(async () => t.finishHistory[0]!())
    expect(t.result.current.state.items.filter((item) => item.kind === 'cleared')).toEqual([
      { kind: 'cleared', cleared: { id: 'clear-marker' } },
    ])
    expect(t.queryClient.getQueryData(['chat', 'history', 'c1'])).toBeUndefined()
    t.messages.push({
      id: 'clear-marker',
      role: 'system',
      parts: [{ type: 'context_cleared' }],
    })
    t.frame(0, { type: 'full_refresh' })
    await waitFor(() => expect(t.finishHistory).toHaveLength(2))
    await act(async () => t.finishHistory[1]!())
    expect(t.queryClient.getQueryData(['chat', 'history', 'c1'])).toMatchObject({
      messages: t.messages,
    })
    expect(t.result.current.state.items.filter((item) => item.kind === 'cleared')).toHaveLength(1)
  } finally {
    t.cleanup()
  }
})

it('settles a lost terminal answer while preserving the queued follow-up and its healthy socket', async () => {
  const t = preparationSetup({ enabled: false, initialChatId: 'c1' })
  try {
    await waitFor(() => expect(t.sockets).toHaveLength(1))
    t.frame(0, { type: 'admission_ready', protocol: 1 })
    act(() => t.result.current.send('First question'))
    await waitFor(() =>
      expect(t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')).toHaveLength(1),
    )
    const first = t.sockets[0]!.sent.find((f) => f.type === 'user_msg')!
    t.frame(0, {
      type: 'user_message_ack',
      client_msg_id: first.client_msg_id,
      turn_id: 'running-turn',
      state: 'queued',
    })
    t.frame(0, { type: 'token', turn_id: 'running-turn', text: 'Working' })
    act(() => t.result.current.send('Follow-up question'))
    await waitFor(() =>
      expect(t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')).toHaveLength(2),
    )
    const second = t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')[1]!
    t.frame(0, {
      type: 'user_message_ack',
      client_msg_id: second.client_msg_id,
      turn_id: 'queued-turn',
      state: 'queued',
    })
    expect(t.result.current.state.activeTurnId).toBe('running-turn')
    t.frame(0, {
      type: 'turn_state',
      turn_id: 'running-turn',
      outcome: 'completed',
      exec_state: 'ended',
      late: true,
    })
    expect(
      t.result.current.state.items.some(
        (item) => item.kind === 'message' && item.message.streaming,
      ),
    ).toBe(false)
    expect(t.result.current.state.activeTurnId).toBeUndefined()
    expect(t.result.current.state.queuedTurnIds).toEqual(['queued-turn'])
    expect(t.result.current.state.turnInFlight).toBe(true)
    t.frame(0, { type: 'pong', turn_in_flight: false })
    t.frame(0, { type: 'pong', turn_in_flight: false })
    await waitFor(() => expect(t.statusReads).toContain('queued-turn'))
    expect(t.sockets[0]!.closed).toBe(false)
    expect(t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')).toHaveLength(2)
  } finally {
    t.cleanup()
  }
})

it('sends a message that was still waiting when the page reloaded, by itself', async () => {
  writePending('c1', [
    {
      id: 'held',
      text: 'Sent while offline',
      afterMessageId: null,
      unsent: false,
      at: Date.now(),
      plain: true,
    },
  ])
  const t = preparationSetup({ enabled: false, initialChatId: 'c1' })
  try {
    await waitFor(() => expect(t.sockets).toHaveLength(1))
    t.frame(0, { type: 'admission_ready', protocol: 1 })
    await waitFor(() =>
      expect(t.sockets[0]!.sent.find((f) => f.type === 'user_msg')).toMatchObject({
        client_msg_id: 'held',
        text: 'Sent while offline',
      }),
    )
    expect(t.result.current.state.items.filter((item) => item.kind === 'notice')).toEqual([])
  } finally {
    t.cleanup()
  }
})

it('shows and sends a stored waiting message once while the history cannot load', async () => {
  writePending('c1', [
    {
      id: 'held',
      text: 'Sent during a restart',
      afterMessageId: null,
      unsent: false,
      at: Date.now(),
      plain: true,
    },
  ])
  const t = preparationSetup({ enabled: false, initialChatId: 'c1', failFirstHistory: true })
  try {
    await waitFor(() => expect(t.result.current.topNotice?.id).toBe('history-failed'))
    expect(
      t.result.current.state.items.some(
        (item) => item.kind === 'message' && item.message.clientMsgId === 'held',
      ),
    ).toBe(true)
    await waitFor(() => expect(t.sockets.length).toBeGreaterThan(0))
    t.frame(t.sockets.length - 1, { type: 'admission_ready', protocol: 1 })
    await waitFor(() =>
      expect(t.sockets.at(-1)!.sent.find((f) => f.type === 'user_msg')).toMatchObject({
        client_msg_id: 'held',
        text: 'Sent during a restart',
      }),
    )
    await act(async () => undefined)
    const sent = t.sockets.flatMap((socket) =>
      socket.sent.filter((f) => f.type === 'user_msg' && f.client_msg_id === 'held'),
    )
    expect(sent).toHaveLength(1)
  } finally {
    t.cleanup()
  }
})

it('shows and sends a stored waiting message when only the check against the server fails', async () => {
  writePending('c1', [
    {
      id: 'held',
      text: 'Sent during a restart',
      afterMessageId: null,
      unsent: false,
      at: Date.now(),
      plain: true,
    },
  ])
  const t = preparationSetup({ enabled: false, initialChatId: 'c1', failLaterHistory: true })
  try {
    await waitFor(() =>
      expect(
        t.result.current.state.items.some(
          (item) => item.kind === 'message' && item.message.clientMsgId === 'held',
        ),
      ).toBe(true),
    )
    await waitFor(() => expect(t.sockets.length).toBeGreaterThan(0))
    t.frame(t.sockets.length - 1, { type: 'admission_ready', protocol: 1 })
    await waitFor(() =>
      expect(t.sockets.at(-1)!.sent.find((f) => f.type === 'user_msg')).toMatchObject({
        client_msg_id: 'held',
      }),
    )
  } finally {
    t.cleanup()
  }
})

it('does not send a stored message that was stopped while it was being checked', async () => {
  const held = {
    id: 'held',
    text: 'Sent during a restart',
    afterMessageId: null,
    unsent: false,
    at: Date.now(),
    plain: true,
  }
  writePending('c1', [held])
  const t = preparationSetup({ enabled: false, initialChatId: 'c1', deferHistory: true })
  try {
    await waitFor(() => expect(t.finishHistory).toHaveLength(1))
    writePending('c1', [{ ...held, unsent: true }])
    await act(async () => t.finishHistory.shift()?.())
    await waitFor(() => expect(t.sockets.length).toBeGreaterThan(0))
    t.frame(t.sockets.length - 1, { type: 'admission_ready', protocol: 1 })
    await act(async () => undefined)
    expect(t.sockets.flatMap((socket) => socket.sent).some((f) => f.type === 'user_msg')).toBe(
      false,
    )
  } finally {
    t.cleanup()
  }
})

it('keeps waiting messages a tab stored before the upgrade, and forgets them on log out', () => {
  sessionStorage.setItem(
    'agnes-chat-pending:c1',
    JSON.stringify([{ id: 'old', text: 'Kept', afterMessageId: null, unsent: true }]),
  )
  expect(readPending('c1').map((s) => s.id)).toEqual(['old'])
  expect(sessionStorage.getItem('agnes-chat-pending:c1')).toBeNull()
  expect(readPending('c1').map((s) => s.id)).toEqual(['old'])
  sessionStorage.setItem('agnes-chat-pending:c2', JSON.stringify([]))
  forgetPending()
  expect(readPending('c1')).toEqual([])
  expect(sessionStorage.getItem('agnes-chat-pending:c2')).toBeNull()
  const now = Date.now()
  const plain = { id: 'a', text: 'Hi', afterMessageId: null, unsent: false, at: now, plain: true }
  expect(resumable(plain, now)).toBe(true)
  expect(resumable({ ...plain, plain: false }, now)).toBe(false)
  expect(resumable({ ...plain, unsent: true }, now)).toBe(false)
  expect(resumable({ ...plain, at: now - 25 * 60 * 60 * 1000 }, now)).toBe(false)
})

it('does not send a resumed message that another tab stopped', async () => {
  const held = {
    id: 'held',
    text: 'Sent while offline',
    afterMessageId: null,
    unsent: false,
    at: Date.now(),
    plain: true,
  }
  writePending('c1', [held])
  const t = preparationSetup({ enabled: false, initialChatId: 'c1' })
  try {
    await waitFor(() => expect(t.sockets).toHaveLength(1))
    await waitFor(() =>
      expect(
        t.result.current.state.items.some(
          (item) => item.kind === 'message' && item.message.clientMsgId === 'held',
        ),
      ).toBe(true),
    )
    act(() => {
      window.dispatchEvent(
        new StorageEvent('storage', {
          key: 'agnes-chat-pending:c1',
          newValue: JSON.stringify([{ ...held, unsent: true }]),
        }),
      )
    })
    t.frame(0, { type: 'admission_ready', protocol: 1 })
    await act(async () => new Promise((resolve) => setTimeout(resolve, 50)))
    expect(t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')).toEqual([])
  } finally {
    t.cleanup()
  }
})

it('says once, quietly, that it is still waiting when no answer comes for two minutes', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  const t = preparationSetup({
    enabled: false,
    initialChatId: 'c1',
    turnStatus: { state: 'possibly_running', turns: [] },
  })
  try {
    await waitFor(() => expect(t.sockets).toHaveLength(1))
    await act(async () => vi.advanceTimersByTimeAsync(60_000))
    expect(t.result.current.line).toBeNull()
    await act(async () => vi.advanceTimersByTimeAsync(61_000))
    expect(t.result.current.line).toEqual({ text: STILL_WAITING_COPY, tone: 'info' })
    act(() => t.sockets[0]!.handlers.onOpen())
    t.frame(0, { type: 'ready', turn_in_flight: false })
    expect(t.result.current.line).toBeNull()
  } finally {
    t.cleanup()
  }
})

it('sends an unanswered question again from its Not answered line', async () => {
  const t = preparationSetup({ enabled: false, initialChatId: 'c1' })
  try {
    await waitFor(() => expect(t.sockets).toHaveLength(1))
    t.frame(0, { type: 'admission_ready', protocol: 1 })
    act(() =>
      t.result.current.send(
        'Which region grew most?',
        { uploads: [], artifacts: [] },
        { selection: null, run: { runId: 'run-7', headline: 'Weekly sales' }, about: null },
      ),
    )
    await waitFor(() =>
      expect(t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')).toHaveLength(1),
    )
    const first = t.sockets[0]!.sent.find((f) => f.type === 'user_msg')!
    t.frame(0, {
      type: 'user_message_ack',
      client_msg_id: first.client_msg_id,
      turn_id: 'unanswered',
      state: 'queued',
    })
    t.frame(0, { type: 'turn_state', turn_id: 'unanswered', outcome: 'not_answered' })
    expect(t.result.current.line?.text).toBe('Not answered')
    act(() => t.result.current.line?.action?.run())
    expect(t.result.current.line).toBeNull()
    await waitFor(() =>
      expect(t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')).toHaveLength(2),
    )
    const again = t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')[1]!
    expect(again.client_msg_id).not.toBe(first.client_msg_id)
    expect({ ...again, client_msg_id: first.client_msg_id }).toEqual(first)
  } finally {
    t.cleanup()
  }
})

it.each(['done', 'cancelled', 'status', 'closed'] as const)(
  'ends an unacknowledged steering update as unconfirmed without blocking history reconciliation: %s',
  async (terminal) => {
    const t = preparationSetup({ enabled: false, initialChatId: 'c1' })
    try {
      await waitFor(() => expect(t.sockets).toHaveLength(1))
      t.frame(0, { type: 'ready', steering_supported: true, turn_in_flight: true })
      t.frame(0, { type: 'token', text: 'Working', turn_id: 'turn' })
      act(() => expect(t.result.current.steer('Use euros')).toBe(true))
      if (terminal === 'closed') act(() => t.sockets[0]!.handlers.onClose(CLOSE.normal, ''))
      else if (terminal === 'status')
        t.frame(0, { type: 'turn_state', turn_id: 'turn', outcome: 'interrupted', late: true })
      else t.frame(0, { type: terminal, turn_id: 'turn' })
      expect(t.result.current.steeringPending).toBe(false)
      expect(
        t.result.current.state.items.flatMap((item) =>
          item.kind === 'message' && item.message.steering
            ? [
                {
                  status: item.message.status,
                  steering: item.message.steering.status,
                  persistedId: item.message.persistedId,
                },
              ]
            : [],
        ),
      ).toEqual([{ status: undefined, steering: 'unconfirmed', persistedId: undefined }])
      t.messages.push({ id: 'saved-answer', role: 'assistant', content: 'Finished' })
      if (terminal !== 'closed') {
        await act(async () => expect(await t.result.current.reconcile('c1')).toBe(true))
        expect(
          t.result.current.state.items.some(
            (item) => item.kind === 'message' && item.message.steering?.status === 'unconfirmed',
          ),
        ).toBe(true)
      }
      if (terminal === 'done') {
        const sent = t.sockets[0]!.sent.find((frame) => frame.type === 'steer')!
        t.frame(0, {
          type: 'steer_result',
          turn_id: 'turn',
          client_msg_id: sent.client_msg_id,
          message_id: 'saved-update',
          status: 'requested',
        })
        expect(t.result.current.line?.text).toBe(
          'Update not confirmed. Check the answer before sending it again.',
        )
        t.frame(0, {
          type: 'steer_result',
          turn_id: 'turn',
          client_msg_id: sent.client_msg_id,
          message_id: 'saved-update',
          status: 'delivered',
        })
        expect(t.result.current.line?.text).toBe('Update delivered to the current answer')
      }
    } finally {
      t.cleanup()
    }
  },
)

it('cancels a deferred terminal refresh when the chat unmounts while another question is queued', async () => {
  const t = preparationSetup({ enabled: false, initialChatId: 'c1' })
  await waitFor(() => expect(t.sockets).toHaveLength(1))
  vi.useFakeTimers()
  t.frame(0, { type: 'turn_state', turn_id: 'queued', exec_state: 'pending' })
  t.frame(0, { type: 'token', turn_id: 'running', text: 'Working' })
  t.frame(0, { type: 'turn_state', turn_id: 'running', outcome: 'stopped', late: true })
  expect(t.result.current.state.turnInFlight).toBe(true)
  t.cleanup()
  const timers = vi.spyOn(globalThis, 'setTimeout')
  await act(async () => vi.advanceTimersByTimeAsync(6000))
  expect(timers).not.toHaveBeenCalled()
  timers.mockRestore()
})

it.each(['delivered', 'rejected', 'unconfirmed', 'requested'] as const)(
  'reconciles a steering receipt from history while the answer continues: %s',
  async (status) => {
    const t = preparationSetup({ enabled: false, initialChatId: 'c1' })
    try {
      await waitFor(() => expect(t.sockets).toHaveLength(1))
      act(() => t.sockets[0]!.handlers.onOpen())
      t.frame(0, { type: 'ready', steering_supported: true, turn_in_flight: true })
      t.frame(0, { type: 'token', text: 'Working', turn_id: 'current-turn' })
      expect(t.result.current.canSteer).toBe(true)
      act(() => expect(t.result.current.steer('Use the latest month')).toBe(true))
      const sent = t.sockets[0]!.sent.find((frame) => frame.type === 'steer')!
      expect(t.result.current.steeringPending).toBe(true)
      t.messages.push({
        id: 'saved-update',
        role: 'user',
        client_msg_id: `steer:${String(sent.client_msg_id)}`,
        turn_id: 'current-turn',
        parts: [
          {
            type: 'text',
            text: 'Use the latest month',
            steering: {
              client_msg_id: String(sent.client_msg_id),
              turn_id: 'current-turn',
              status,
            },
          },
        ],
      })
      t.frame(0, { type: 'full_refresh' })
      await waitFor(() => expect(t.historyReads.length).toBeGreaterThan(1))
      await act(async () => undefined)
      expect(t.result.current.steeringPending).toBe(status === 'requested')
      t.frame(0, { type: 'token', text: ' continues', turn_id: 'current-turn' })
      expect(t.result.current.canSteer).toBe(true)
      act(() =>
        expect(t.result.current.steer('Also include last year')).toBe(status !== 'requested'),
      )
    } finally {
      t.cleanup()
    }
  },
)

it.each([
  'send',
  'change memory',
  'preparation accepted',
  'prepare fails',
  'leave',
  'disabled',
  'failed handshake',
] as const)('prepares a hidden connection and safely handles %s', async (action) => {
  const enabled = action !== 'disabled'
  const t = preparationSetup({ enabled, prepareFails: action === 'prepare fails' })
  if (enabled) {
    await waitFor(() => expect(t.prepared).toEqual(['c1']))
    await waitFor(() => expect(t.result.current.preparationPending).toBe(true))
  }
  if (action === 'preparation accepted') {
    await act(async () => t.finishPrepare.get('c1')?.())
    expect(t.result.current.preparationPending).toBe(true)
    t.frame(0, { type: 'ready', heartbeat: true })
    t.frame(0, { type: 'ready', steering_supported: true })
    expect(t.result.current.preparationPending).toBe(true)
    t.frame(0, { type: 'runner_ready' })
    await waitFor(() => expect(t.result.current.preparationPending).toBe(false))
  }
  act(() => {
    t.result.current.prewarm()
    t.result.current.prewarm()
  })
  expect(t.created).toHaveLength(enabled ? 1 : 0)
  expect(t.sockets).toHaveLength(enabled ? 1 : 0)
  if (enabled) {
    t.frame(0, { type: 'admission_ready', protocol: 1 })
    t.frame(0, { type: 'ready', steering_supported: true, turn_in_flight: false })
    expect(t.sockets[0]!.sent).toEqual([])
  }
  expect(t.result.current.state.items).toEqual([])
  expect(t.result.current.phase).toBe('idle')
  expect(t.result.current.line).toBeNull()
  expect(t.result.current.currentChatId()).toBeNull()
  expect(readPending('c1')).toEqual([])
  expect(t.onCreated).not.toHaveBeenCalled()
  expect(t.onFrame).not.toHaveBeenCalled()
  if (action === 'leave') {
    t.cleanup()
    await waitFor(() => expect(t.archived).toEqual(['c1']))
    expect(t.events).toEqual(['close:c1', 'archive:c1'])
    return
  }
  if (action === 'change memory') {
    t.choice.memoryOff = true
    act(() => t.result.current.invalidatePreparation())
    expect(t.sockets[0]!.closed).toBe(true)
    act(() => t.result.current.prewarm())
    await waitFor(() => expect(t.sockets).toHaveLength(2))
    t.frame(1, { type: 'admission_ready', protocol: 1 })
  }
  if (action === 'failed handshake')
    act(() => {
      t.sockets[0]!.closed = true
      t.sockets[0]!.handlers.onClose(4401, 'ticket_expired')
    })
  act(() => t.result.current.send('Actual question'))
  const count = action === 'change memory' || action === 'failed handshake' ? 2 : 1
  await waitFor(() => expect(t.sockets).toHaveLength(count))
  if (action === 'disabled' || action === 'failed handshake')
    t.frame(count - 1, { type: 'admission_ready', protocol: 1 })
  await waitFor(() => expect(t.sockets.at(-1)!.sent.some((f) => f.type === 'user_msg')).toBe(true))
  expect(t.onCreated).toHaveBeenCalledWith(action === 'change memory' ? 'c2' : 'c1')
  expect(t.created).toHaveLength(action === 'change memory' ? 2 : 1)
  expect(t.created.at(-1)?.body).toMatchObject({ memory_off: action === 'change memory' })
  expect(t.archived).toEqual(action === 'change memory' ? ['c1'] : [])
  expect(t.tickets).toEqual(action === 'failed handshake' ? ['c1'] : [])
  expect(t.sockets.at(-1)!.sent.find((f) => f.type === 'user_msg')?.text).toBe('Actual question')
  t.frame(count - 1, { type: 'runner_ready' })
  await waitFor(() => expect(t.result.current.preparationPending).toBe(false))
  t.cleanup()
})

it('keeps the first message visible when the sessions query settles while the chat is still being created', async () => {
  const t = preparationSetup({
    enabled: false,
    deferCreation: true,
    initialNewestFirst: null,
  })
  try {
    act(() => t.result.current.send('First question'))
    await waitFor(() => expect(t.created).toHaveLength(1))
    const bubbles = () => t.result.current.state.items.filter((row) => row.kind === 'message')
    expect(bubbles()).toHaveLength(1)
    t.rerender({ chatId: null, newestFirst: false })
    expect(bubbles()).toHaveLength(1)
    await act(async () => t.finishCreation.get('c1')?.())
    await waitFor(() => expect(t.onCreated).toHaveBeenCalledWith('c1'))
    t.frame(0, { type: 'admission_ready', protocol: 1 })
    await waitFor(() =>
      expect(t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')).toHaveLength(1),
    )
    expect(t.created).toHaveLength(1)
    expect(bubbles()).toHaveLength(1)
  } finally {
    t.cleanup()
  }
})

it.each(['agent', 'memory', 'leave'] as const)(
  'discards late creation and preparation after an immediate %s change',
  async (change) => {
    const t = preparationSetup({ deferCreation: true })
    await waitFor(() => expect(t.created).toHaveLength(1))
    if (change === 'leave') t.cleanup()
    else {
      if (change === 'agent') t.choice.agent = 'analyst'
      else t.choice.memoryOff = true
      act(() => {
        t.result.current.invalidatePreparation()
        t.result.current.prewarm()
      })
      await waitFor(() => expect(t.created).toHaveLength(2))
      await act(async () => t.finishCreation.get('c2')?.())
      await waitFor(() => expect(t.sockets).toHaveLength(1))
    }
    await act(async () => t.finishCreation.get('c1')?.())
    await waitFor(() => expect(t.archived).toEqual(['c1']))
    expect(t.sockets).toHaveLength(change === 'leave' ? 0 : 1)
    expect(t.prepared).toEqual(change === 'leave' ? [] : ['c2'])
    expect(t.onCreated).not.toHaveBeenCalled()
    expect(t.result.current.currentChatId()).toBeNull()
    if (change !== 'leave') {
      expect(t.sockets[0]!.url).toContain('/c2?ticket=initial')
      expect(t.sockets[0]!.closed).toBe(false)
      t.frame(0, { type: 'admission_ready', protocol: 1 })
      act(() => t.result.current.send('Use the new choice'))
      await waitFor(() => expect(t.onCreated).toHaveBeenCalledWith('c2'))
      expect(t.created[1]!.body).toMatchObject(
        change === 'agent' ? { agent_slug: 'analyst' } : { memory_off: true },
      )
      expect(t.sockets).toHaveLength(1)
      await act(async () => t.finishPrepare.get('c2')?.())
      expect(t.result.current.preparationPending).toBe(true)
      t.frame(0, { type: 'runner_ready' })
      await waitFor(() => expect(t.result.current.preparationPending).toBe(false))
      t.cleanup()
    }
  },
)

it.each(['unused', 'claimed', 'claimed after failed handshake'] as const)(
  'expires only the %s prepared connection',
  async (state) => {
    vi.useFakeTimers()
    const t = preparationSetup()
    await act(async () => vi.advanceTimersByTimeAsync(0))
    expect(t.sockets).toHaveLength(1)
    t.frame(0, { type: 'admission_ready', protocol: 1 })
    if (state === 'claimed after failed handshake') {
      act(() => {
        t.sockets[0]!.closed = true
        t.sockets[0]!.handlers.onClose(4401, 'ticket_expired')
      })
      await act(async () => vi.advanceTimersByTimeAsync(0))
    }
    if (state !== 'unused') {
      act(() => t.result.current.send('Keep this chat'))
      await act(async () => vi.advanceTimersByTimeAsync(0))
      expect(t.onCreated).toHaveBeenCalledWith('c1')
      if (state === 'claimed after failed handshake') {
        t.frame(t.sockets.length - 1, { type: 'admission_ready', protocol: 1 })
        await act(async () => vi.advanceTimersByTimeAsync(0))
      }
      expect(t.sockets.at(-1)!.sent.some((f) => f.type === 'user_msg')).toBe(true)
      t.frame(t.sockets.length - 1, { type: 'ready', steering_supported: true })
      await act(async () => t.finishPrepare.get('c1')?.())
      expect(t.result.current.preparationPending).toBe(true)
      expect(t.result.current.line?.origin).toBe('startup')
    }
    await act(async () => vi.advanceTimersByTimeAsync(50_000))
    if (state === 'unused') {
      expect(t.archived).toEqual(['c1'])
      expect(t.events).toEqual(['close:c1', 'archive:c1'])
      expect(t.result.current.currentChatId()).toBeNull()
      expect(t.result.current.preparationPending).toBe(false)
    } else {
      expect(t.archived).toEqual([])
      expect(t.sockets.at(-1)!.closed).toBe(false)
      expect(t.result.current.currentChatId()).toBe('c1')
      expect(t.result.current.preparationPending).toBe(false)
      expect(t.result.current.line?.origin).not.toBe('startup')
      t.frame(t.sockets.length - 1, { type: 'ready', heartbeat: true })
      expect(t.result.current.line?.origin).not.toBe('startup')
      expect(t.sockets.at(-1)!.closed).toBe(false)
    }
    t.cleanup()
  },
)

it('reconciles a saved early question after its ACK is lost and stops that exact turn', async () => {
  let messages: HistoryMessage[] = []
  const cancelled: unknown[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const path = new URL(request.url).pathname
    if (path.endsWith('/messages')) return response(messages)
    if (path.endsWith('/ticket'))
      return response({ ws_url: 'ws://localhost/chat', turn_in_flight: false })
    if (path.endsWith('/turns/cancel')) {
      cancelled.push(await request.json())
      return response({
        durable: true,
        poll_url: '/api/chat/sessions/c1/status',
        turns: [{ turn_id: 'persisted-turn', state: 'stopped' }],
      })
    }
    if (path.endsWith('/status')) return response({ state: 'idle', turns: [] })
    throw new Error(`Unexpected request: ${request.method} ${path}`)
  })
  const sockets: { handlers: SocketHandlers; sent: Record<string, unknown>[]; open: boolean }[] = []
  const openSocket: OpenSocket = (_url, handlers) => {
    const socket = { handlers, sent: [] as Record<string, unknown>[], open: true }
    sockets.push(socket)
    return {
      isOpen: () => socket.open,
      send: (data) => socket.sent.push(JSON.parse(data) as Record<string, unknown>),
      close: () => {
        socket.open = false
      },
    }
  }
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const restoreDraft = vi.fn()
  const api = createApiClient('csrf', 'http://localhost')
  const journeys = createJourneys(async () => 200, false)
  const { result, unmount } = renderHook(
    () =>
      useChatSession({
        api,
        chatId: 'c1',
        brand: 'Agnes',
        viewerEmail: undefined,
        newestFirst: false,
        embeddedAgent: null,
        journeys,
        onCreated: vi.fn(),
        onLeave: vi.fn(),
        onRestoreDraft: restoreDraft,
        onResubmitted: vi.fn(),
        draftText: () => '',
        composerAttachments: () => EMPTY_TAKEN,
        onRestoreAttachments: vi.fn(),
        memoryOff: () => false,
        pickedAgent: () => null,
        onAgentRefused: vi.fn(),
        onRestoreContext: vi.fn(),
        openSocket,
      }),
    { wrapper },
  )
  await waitFor(() => expect(sockets).toHaveLength(1))
  const socket = sockets[0]!
  act(() => socket.handlers.onMessage(JSON.stringify({ type: 'admission_ready', protocol: 1 })))
  act(() => result.current.send('Save this question'))
  await waitFor(() => expect(socket.sent.filter((f) => f.type === 'user_msg')).toHaveLength(1))
  const submit = socket.sent.find((f) => f.type === 'user_msg')!
  expect(readPending('c1').map((row) => row.id)).toEqual([submit.client_msg_id])
  expect(readPending('c1')[0]?.admission).toBe(true)
  act(() => result.current.stop())
  expect(cancelled).toEqual([])
  messages = [
    {
      id: 'persisted-message',
      role: 'user',
      content: 'Save this question',
      sender_email: 'owner@example.com',
      client_msg_id: submit.client_msg_id as string,
      turn_id: 'persisted-turn',
    },
  ]
  act(() => socket.handlers.onClose(4512, 'chat_shutting_down'))
  await waitFor(() => expect(cancelled).toEqual([{ turn_ids: ['persisted-turn'] }]))
  expect(readPending('c1')).toEqual([])
  expect(result.current.state.turnInFlight).toBe(false)
  expect(result.current.state.items.filter((row) => row.kind === 'message')).toHaveLength(1)
  expect(restoreDraft).not.toHaveBeenCalled()
  expect(socket.sent.filter((f) => f.type === 'user_msg')).toEqual([submit])
  expect(socket.sent).not.toContainEqual({ type: 'cancel' })
  unmount()
  queryClient.clear()
})

const pendingTurn = {
  turn_id: 'pending-turn',
  seq: 2,
  state: 'queued',
  exec_state: 'pending',
  evidence: '',
  stop: null,
}

it.each<{
  name: string
  status: TurnStatus
  inFlight: boolean
  restored: boolean
  advance?: boolean
}>([
  {
    name: 'queued pending turn',
    status: { state: 'possibly_running', turns: [pendingTurn], durable: true },
    inFlight: false,
    restored: true,
  },
  {
    name: 'queued turn advanced before a stale reconnect ticket',
    status: { state: 'possibly_running', turns: [pendingTurn], durable: true },
    inFlight: false,
    restored: true,
    advance: true,
  },
  {
    name: 'completed turn',
    status: {
      state: 'idle',
      turns: [{ ...pendingTurn, state: 'completed', exec_state: 'ended', evidence: 'verified' }],
      durable: true,
    },
    inFlight: false,
    restored: false,
  },
  {
    name: 'pending turn with Stop already requested',
    status: {
      state: 'possibly_running',
      turns: [{ ...pendingTurn, stop: 'requested' }],
      durable: true,
    },
    inFlight: false,
    restored: false,
  },
  {
    name: 'open delivered execution with a queued follow-up and an idle ticket flag',
    status: {
      state: 'possibly_running',
      turns: [
        {
          ...pendingTurn,
          turn_id: 'running-turn',
          seq: 1,
          state: 'running',
          exec_state: 'delivered',
        },
        pendingTurn,
      ],
      durable: true,
    },
    inFlight: false,
    restored: false,
  },
  {
    name: 'stale delivered turn',
    status: {
      state: 'uncertain',
      turns: [{ ...pendingTurn, state: 'stale', exec_state: 'delivered' }],
      durable: true,
    },
    inFlight: false,
    restored: false,
  },
  {
    name: 'running turn with queued and newly admitted follow-ups',
    status: {
      state: 'running',
      turns: [
        {
          ...pendingTurn,
          turn_id: 'running-turn',
          seq: 1,
          state: 'running',
          exec_state: 'delivered',
        },
        pendingTurn,
      ],
      durable: true,
    },
    inFlight: true,
    restored: false,
  },
])(
  'restores exact pending Stop after a full reload: $name',
  async ({ status, inFlight, restored, advance }) => {
    const cancelled: unknown[] = []
    const statusRequests: string[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const request = new Request(input, init)
      const path = new URL(request.url).pathname
      if (path.endsWith('/messages'))
        return response([
          {
            id: 'persisted-message',
            role: 'user',
            content: 'Saved while cold',
            sender_email: 'owner@example.com',
            client_msg_id: 'saved-submit',
            turn_id: 'pending-turn',
          },
        ])
      if (path.endsWith('/ticket'))
        return response({
          ws_url: 'ws://localhost/chat',
          turn_in_flight: inFlight,
          turn_status: status,
        })
      if (path.endsWith('/turns/cancel')) {
        cancelled.push(await request.json())
        return response({
          durable: true,
          poll_url: '',
          turns: [{ turn_id: 'pending-turn', state: 'stopped' }],
        })
      }
      if (path.endsWith('/status')) {
        statusRequests.push(path)
        return response(status)
      }
      throw new Error(`Unexpected request: ${request.method} ${path}`)
    })
    const sockets: { handlers: SocketHandlers; sent: Record<string, unknown>[]; open: boolean }[] =
      []
    const openSocket: OpenSocket = (_url, handlers) => {
      const socket = { handlers, sent: [] as Record<string, unknown>[], open: true }
      sockets.push(socket)
      return {
        isOpen: () => socket.open,
        send: (data) => socket.sent.push(JSON.parse(data) as Record<string, unknown>),
        close: () => {
          socket.open = false
        },
      }
    }
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    queryClient.setQueryData(['chat', 'history', 'c1'], { messages: [], nextCursor: null })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    )
    writePending('c1', [
      {
        id: 'saved-submit',
        text: 'Saved while cold',
        afterMessageId: null,
        unsent: false,
        admission: true,
      },
    ])
    const { result, unmount } = renderHook(
      () =>
        useChatSession({
          api: createApiClient('csrf', 'http://localhost'),
          chatId: 'c1',
          brand: 'Agnes',
          viewerEmail: 'owner@example.com',
          newestFirst: false,
          embeddedAgent: null,
          journeys: createJourneys(async () => 200, false),
          onCreated: vi.fn(),
          onLeave: vi.fn(),
          onRestoreDraft: vi.fn(),
          onResubmitted: vi.fn(),
          draftText: () => '',
          composerAttachments: () => EMPTY_TAKEN,
          onRestoreAttachments: vi.fn(),
          memoryOff: () => false,
          pickedAgent: () => null,
          onAgentRefused: vi.fn(),
          onRestoreContext: vi.fn(),
          openSocket,
        }),
      { wrapper },
    )
    try {
      await waitFor(() => expect(sockets).toHaveLength(1))
      let socket = sockets[0]!
      const frame = (value: unknown) => act(() => socket.handlers.onMessage(JSON.stringify(value)))
      expect(readPending('c1')).toEqual([])
      expect(result.current.state.items).toEqual([
        expect.objectContaining({
          kind: 'message',
          message: expect.objectContaining({
            turnId: 'pending-turn',
            parts: [{ type: 'text', text: 'Saved while cold' }],
          }),
        }),
      ])
      expect(result.current.state.turnInFlight).toBe(restored || inFlight)
      expect(result.current.state.queuedTurnIds ?? []).toEqual(restored ? ['pending-turn'] : [])
      act(() => socket.handlers.onOpen())
      frame({ type: 'admission_ready', protocol: 1 })
      if (restored) {
        vi.useFakeTimers()
        await act(async () => vi.advanceTimersByTimeAsync(3_100))
        frame({ type: 'runner_ready' })
        frame({ type: 'ready', turn_in_flight: false, heartbeat: true })
        frame({ type: 'ready', steering_supported: false })
        expect(result.current.state.turnInFlight).toBe(true)
        expect(result.current.state.queuedTurnIds).toEqual(['pending-turn'])
        expect(statusRequests).toEqual([])
        const reconnect = async () => {
          const count = sockets.length
          act(() => socket.handlers.onClose(1013, 'server_upgrading'))
          await act(async () => vi.advanceTimersByTimeAsync(2_000))
          expect(sockets).toHaveLength(count + 1)
          socket = sockets[sockets.length - 1]!
          act(() => socket.handlers.onOpen())
          frame({ type: 'runner_ready' })
        }
        if (advance) {
          frame({ type: 'turn_state', turn_id: 'pending-turn', exec_state: 'reserved' })
          expect(result.current.state.queuedTurnIds).toEqual([])
          await reconnect()
          expect(result.current.state.queuedTurnIds).toEqual([])
          expect(result.current.state.turnInFlight).toBe(true)
        }
        act(() => result.current.stop())
        await act(async () => vi.advanceTimersByTimeAsync(0))
        expect(cancelled).toEqual([{ turn_ids: ['pending-turn'] }])
        expect(socket.sent).not.toContainEqual({ type: 'cancel' })
        expect(result.current.state.turnInFlight).toBe(false)
        expect(result.current.state.queuedTurnIds).toEqual([])
        await reconnect()
        expect(result.current.state.turnInFlight).toBe(false)
        expect(result.current.state.queuedTurnIds).toEqual([])
      } else if (inFlight) {
        act(() => result.current.send('Another follow-up'))
        await waitFor(() =>
          expect(socket.sent.some((value) => value.type === 'user_msg')).toBe(true),
        )
        const submitted = socket.sent.find((value) => value.type === 'user_msg')!
        frame({
          type: 'user_message_ack',
          client_msg_id: submitted.client_msg_id,
          message_id: 'new-follow-up',
          turn_id: 'new-follow-up-turn',
          state: 'queued',
        })
        act(() => result.current.stop())
        await waitFor(() =>
          expect(cancelled).toEqual([
            {
              turn_ids: ['running-turn', 'pending-turn', 'new-follow-up-turn'],
            },
          ]),
        )
        expect(socket.sent.filter((value) => value.type === 'cancel')).toEqual([])
      } else {
        expect(result.current.state.turnInFlight).toBe(false)
        expect(cancelled).toEqual([])
      }
    } finally {
      unmount()
      queryClient.clear()
      vi.useRealTimers()
    }
  },
)

it('drops the startup progress line quietly when the connection is interrupted', async () => {
  const t = preparationSetup({ enabled: false })
  act(() => t.result.current.send('Actual question'))
  await waitFor(() => expect(t.sockets).toHaveLength(1))
  t.frame(0, { type: 'admission_ready', protocol: 1 })
  await waitFor(() => expect(t.result.current.phase).toBe('starting'))
  expect(t.result.current.line).toMatchObject({ tone: 'info', origin: 'startup' })
  act(() => t.sockets[0]!.handlers.onClose(CLOSE.tryAgainLater, 'server_upgrading'))
  expect(t.result.current.phase).toBe('quiescing')
  expect(t.result.current.line).toBeNull()
  t.cleanup()
})

it('refreshes a committed background result through the status socket while preserving the active answer', async () => {
  const { getStatus, startSessionStatus } = await import('../../chrome/history/sessionStatus')
  const statuses: { onmessage: ((event: MessageEvent) => void) | null }[] = []
  vi.stubGlobal(
    'WebSocket',
    class {
      onmessage: ((event: MessageEvent) => void) | null = null
      onclose = null
      readyState = 1
      constructor() {
        statuses.push(this)
      }
      send() {}
    },
  )
  const t = preparationSetup({ backgroundRuns: true })
  try {
    await waitFor(() => expect(t.sockets).toHaveLength(1))
    t.frame(0, { type: 'admission_ready', protocol: 1 })
    act(() => t.result.current.send('Explain the result'))
    await waitFor(() => expect(t.sockets[0]!.sent.some((f) => f.type === 'user_msg')).toBe(true))
    const submit = t.sockets[0]!.sent.find((f) => f.type === 'user_msg')!
    t.frame(0, {
      type: 'user_message_ack',
      client_msg_id: submit.client_msg_id,
      turn_id: 'current-turn',
      message_id: 'current-user',
    })
    t.frame(0, { type: 'token', text: 'Current answer', turn_id: 'current-turn' })
    const active = t.result.current.state
    t.messages.push({ id: 'stale-answer', role: 'assistant', content: 'Stale answer' }, {
      id: 'background-post',
      role: 'assistant',
      client_msg_id: 'agent_post:run:run_bg:background-result-v1',
      parts: [{ type: 'text', text: 'Result', background_run_result: { v: 1, run_id: 'run_bg' } }],
    } as HistoryMessage)
    t.queryClient.setQueryData(['chat', 'agent-runs', 'agent', 'c1'], { items: [] })
    startSessionStatus(t.api, async () => [])
    await waitFor(() => expect(statuses).toHaveLength(1))
    const notice = (value: unknown) =>
      act(() => statuses[0]!.onmessage?.({ data: JSON.stringify(value) } as MessageEvent))
    const frame = {
      type: 'background_result_ready',
      chat_id: 'c1',
      message_id: 'background-post',
      run_id: 'run_bg',
    }
    notice({ ...frame, chat_id: 'foreign-chat' })
    notice({ ...frame, message_id: null })
    expect(t.historyReads).toEqual([])
    notice(frame)
    await waitFor(() =>
      expect(
        t.result.current.state.items.filter(
          (item) => item.kind === 'message' && item.message.producerRunId === 'run_bg',
        ),
      ).toHaveLength(1),
    )
    notice(frame)
    await waitFor(() => expect(t.historyReads).toHaveLength(2))
    const settled = t.result.current.state
    expect(
      settled.items.filter((item) => item.kind !== 'message' || !item.message.producerRunId),
    ).toEqual(active.items)
    expect(settled.turnInFlight).toBe(true)
    expect(settled.activeTurnId).toBe('current-turn')
    expect(settled.stopProofs).toEqual(active.stopProofs)
    expect(t.queryClient.getQueryState(['chat', 'agent-runs', 'agent', 'c1'])?.isInvalidated).toBe(
      true,
    )
    expect(getStatus('c1')).toBeNull()
    t.frame(0, { type: 'token', text: ' continues', turn_id: 'current-turn' })
    expect(
      t.result.current.state.items.flatMap((item) =>
        item.kind === 'message' && item.message.streaming ? [item.message.parts] : [],
      ),
    ).toEqual([[{ type: 'text', text: 'Current answer continues' }]])
    expect(t.sockets[0]!.sent.filter((f) => f.type === 'user_msg')).toEqual([submit])
    expect(
      t.result.current.state.items.filter(
        (item) => item.kind === 'message' && item.message.producerRunId === 'run_bg',
      ),
    ).toHaveLength(1)
  } finally {
    t.cleanup()
  }
})
