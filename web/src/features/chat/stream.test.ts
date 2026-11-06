import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ServerFrame } from '../../api/chatFrames'
import type { TurnCancel, TurnStatus } from './api'
import { QUIESCE_COPY, readOnlyCopy, RECONNECT_FAILED_COPY } from './errorCopy'
import { STOP_COPY } from './turnStatus'
import {
  CLOSE,
  createChatStream,
  STOP_FALLBACK_MS,
  type OpenSocket,
  type SocketHandlers,
  type StreamDeps,
  type StreamStatus,
} from './stream'

interface FakeSocket {
  url: string
  handlers: SocketHandlers
  sent: unknown[]
  open: boolean
  closed: boolean
}

const setup = (overrides: Partial<StreamDeps> = {}) => {
  const sockets: FakeSocket[] = []
  const openSocket: OpenSocket = (url, handlers) => {
    const socket: FakeSocket = { url, handlers, sent: [], open: false, closed: false }
    sockets.push(socket)
    return {
      isOpen: () => socket.open && !socket.closed,
      send: (data) => {
        const decoded: unknown = JSON.parse(data)
        socket.sent.push(decoded)
      },
      close: () => {
        socket.closed = true
      },
    }
  }
  let minted = 0
  const statuses: StreamStatus[] = []
  const frames: ServerFrame[] = []
  const deps = {
    openSocket,
    mintTicket: vi.fn(async () => {
      minted += 1
      return { wsUrl: `/api/chat/sessions/c1/stream?ticket=t${minted}`, turnInFlight: false }
    }),
    cancelTurns: vi.fn(async (): Promise<TurnCancel> => ({
      durable: false,
      poll_url: '',
      turns: [],
    })),
    turnStatus: vi.fn(async (): Promise<TurnStatus> => ({ state: 'idle' })),
    trackedTurnIds: () => [],
    onSendFailure: vi.fn(),
    onStopCopy: vi.fn(),
    onTicket: vi.fn(),
    onOpenFailure: vi.fn(),
    onRefused: vi.fn(),
    isTurnInFlight: () => false,
    onFrame: (frame: ServerFrame) => frames.push(frame),
    onFullRefresh: vi.fn(),
    onStatus: (status: StreamStatus) => statuses.push(status),
    onUndelivered: vi.fn(),
    onTurn: vi.fn(),
    onConnected: vi.fn(),
    onReadOnly: vi.fn(),
    ...overrides,
  }
  const stream = createChatStream(deps)
  const last = () => {
    const socket = sockets[sockets.length - 1]
    if (!socket) throw new Error('no socket opened')
    return socket
  }
  const serve = (frame: ServerFrame, socket = last()) =>
    socket.handlers.onMessage(JSON.stringify(frame))
  const accept = (socket = last()) => {
    socket.open = true
    socket.handlers.onOpen()
    serve({ type: 'ready', heartbeat: true }, socket)
  }
  const drop = (code: number, reason = '', socket = last()) => {
    socket.closed = true
    socket.handlers.onClose(code, reason)
  }
  const phase = () => statuses[statuses.length - 1]?.phase
  return { stream, deps, sockets, last, serve, accept, drop, statuses, frames, phase }
}

const flush = () => vi.advanceTimersByTimeAsync(0)

const connected = async (overrides: Partial<StreamDeps> = {}) => {
  const t = setup(overrides)
  await t.stream.open('c1')
  t.accept()
  return t
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('chat stream: connect and send', () => {
  it('opens with a minted ticket, pings, and sends a user_msg with its client_msg_id once ready', async () => {
    const t = setup()
    await t.stream.open('c1')
    expect(t.deps.mintTicket).toHaveBeenCalledWith('c1')
    expect(t.last().url).toBe('/api/chat/sessions/c1/stream?ticket=t1')
    const sent = t.stream.send('m1', 'hello')
    t.accept()
    expect(await sent).toBe(true)
    expect(t.last().sent).toEqual([
      { type: 'ping' },
      { type: 'user_msg', text: 'hello', client_msg_id: 'm1' },
    ])
    expect(t.phase()).toBe('open')
  })

  it('uses the ticket a new session came with instead of minting one', async () => {
    const t = setup()
    await t.stream.open('c1', '/api/chat/sessions/c1/stream?ticket=fresh')
    expect(t.deps.mintTicket).not.toHaveBeenCalled()
    expect(t.last().url).toBe('/api/chat/sessions/c1/stream?ticket=fresh')
  })

  it('gives a submit back when the server never says ready', async () => {
    const t = setup()
    await t.stream.open('c1')
    const sent = t.stream.send('m1', 'hello')
    await vi.advanceTimersByTimeAsync(30_000)
    expect(await sent).toBe(false)
    expect(t.deps.onUndelivered).toHaveBeenCalledWith([{ clientMsgId: 'm1', text: 'hello' }], false)
  })

  it('reconnects before sending when the socket is gone', async () => {
    const t = await connected()
    t.drop(CLOSE.normal)
    const sent = t.stream.send('m1', 'again')
    await flush()
    expect(t.sockets).toHaveLength(2)
    t.accept()
    expect(await sent).toBe(true)
  })
})

describe('chat stream: replay by seq', () => {
  it('asks for the frames after the last seq on reconnect and drops duplicates', async () => {
    const t = await connected()
    t.serve({ type: 'token', text: 'a', seq: 1 })
    t.serve({ type: 'token', text: 'b', seq: 2 })
    t.drop(1006)
    await vi.advanceTimersByTimeAsync(1000)
    expect(t.last().url).toBe('/api/chat/sessions/c1/stream?ticket=t2&last_seq=2')
    t.accept()
    t.serve({ type: 'token', text: 'b', seq: 2 })
    t.serve({
      type: 'approval_request',
      seq: 2,
      request_id: 'r1',
      command: 'ls',
      reason: 'why',
      tool: 'Bash',
      timeout_seconds: 60,
    })
    t.serve({ type: 'token', text: 'c', seq: 3 })
    const tokens = t.frames.flatMap((f) => (f.type === 'token' ? [f.text] : []))
    expect(tokens).toEqual(['a', 'b', 'c'])
    expect(t.frames.some((f) => f.type === 'approval_request')).toBe(true)
  })

  it('takes ready and full_refresh from a restarted server whose seq starts over', async () => {
    const t = await connected()
    t.serve({ type: 'token', text: 'a', seq: 14 })
    t.drop(1006)
    await vi.advanceTimersByTimeAsync(1000)
    const sent = t.stream.send('m1', 'after restart')
    t.last().open = true
    t.serve({ type: 'full_refresh', seq: 1 })
    t.serve({ type: 'ready', seq: 2 })
    expect(await sent).toBe(true)
    expect(t.deps.onFullRefresh).toHaveBeenCalledTimes(1)
    t.serve({ type: 'token', text: 'b', seq: 3 })
    expect(t.frames.filter((f) => f.type === 'token')).toHaveLength(2)
  })

  it('falls back to a history reload on full_refresh and forgets the watermark', async () => {
    const t = await connected()
    t.serve({ type: 'token', text: 'a', seq: 5 })
    t.serve({ type: 'full_refresh', seq: 6 })
    expect(t.deps.onFullRefresh).toHaveBeenCalledTimes(1)
    t.drop(1006)
    await vi.advanceTimersByTimeAsync(1000)
    expect(t.last().url).toBe('/api/chat/sessions/c1/stream?ticket=t2')
  })
})

describe('chat stream: background reconnect', () => {
  it('retries three times with backoff, then says so and gives the submit back', async () => {
    const t = await connected()
    await t.stream.send('m1', 'pending')
    t.drop(1006)
    expect(t.phase()).toBe('reconnecting')
    for (const delay of [1000, 2000, 4000]) {
      await vi.advanceTimersByTimeAsync(delay - 1)
      const before = t.sockets.length
      await vi.advanceTimersByTimeAsync(1)
      expect(t.sockets.length).toBe(before + 1)
      t.drop(1006)
    }
    expect(t.statuses.at(-1)).toEqual({ phase: 'failed', message: RECONNECT_FAILED_COPY })
    expect(t.deps.onUndelivered).toHaveBeenCalledWith(
      [{ clientMsgId: 'm1', text: 'pending' }],
      true,
    )
    await vi.advanceTimersByTimeAsync(60_000)
    expect(t.sockets).toHaveLength(4)
  })

  it('resets the budget once an answer arrives', async () => {
    const t = await connected()
    t.drop(1006)
    await vi.advanceTimersByTimeAsync(1000)
    t.accept()
    t.serve({ type: 'assistant_message', content: 'done', seq: 1 })
    t.drop(1006)
    await vi.advanceTimersByTimeAsync(1000)
    expect(t.sockets).toHaveLength(3)
  })

  it('drops a socket whose pongs stop arriving and reconnects', async () => {
    const t = await connected()
    t.serve({ type: 'pong', turn_in_flight: false })
    await vi.advanceTimersByTimeAsync(20_000)
    expect(t.last().sent.at(-1)).toEqual({ type: 'ping' })
    await vi.advanceTimersByTimeAsync(40_000)
    expect(t.sockets).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(21_000)
    expect(t.sockets).toHaveLength(2)
  })

  it('drops a socket that keeps saying no turn runs while the page thinks one does', async () => {
    const t = await connected({ isTurnInFlight: () => true })
    t.serve({ type: 'pong', turn_in_flight: false })
    t.serve({ type: 'pong', turn_in_flight: false })
    expect(t.sockets[0]?.closed).toBe(true)
    expect(t.phase()).toBe('reconnecting')
  })
})

describe('chat stream: close codes', () => {
  it.each([
    [CLOSE.ticketRejected, 'invalid_or_expired_ticket'],
    [CLOSE.coordinationUnavailable, 'coordination_unavailable'],
    [1006, ''],
    [CLOSE.tryAgainLater, 'something_else'],
  ])('reconnects with a fresh ticket after %i', async (code, reason) => {
    const t = await connected()
    t.drop(code, reason)
    expect(t.phase()).toBe('reconnecting')
    await vi.advanceTimersByTimeAsync(1000)
    expect(t.deps.mintTicket).toHaveBeenCalledTimes(2)
    expect(t.sockets).toHaveLength(2)
  })

  it.each([CLOSE.sessionNotFound, CLOSE.refused])(
    'does not retry a rejection (%i) and gives the submit back',
    async (code) => {
      const t = await connected()
      await t.stream.send('m1', 'kept')
      t.drop(code)
      expect(t.deps.onUndelivered).toHaveBeenCalledWith([{ clientMsgId: 'm1', text: 'kept' }], true)
      expect(t.statuses.at(-1)).toEqual({ phase: 'failed', message: RECONNECT_FAILED_COPY })
      await vi.advanceTimersByTimeAsync(60_000)
      expect(t.sockets).toHaveLength(1)
    },
  )

  it('keeps the draft and does not reconnect when the server shuts down (4512)', async () => {
    const t = await connected()
    await t.stream.send('m1', 'keep me')
    t.drop(CLOSE.shuttingDown)
    expect(t.phase()).toBe('closed')
    expect(t.deps.onUndelivered).toHaveBeenCalledWith(
      [{ clientMsgId: 'm1', text: 'keep me' }],
      true,
    )
    await vi.advanceTimersByTimeAsync(60_000)
    expect(t.sockets).toHaveLength(1)
  })

  it('treats a 1012 close as a restart: shows the notice and keeps retrying past three attempts', async () => {
    const t = await connected()
    t.drop(CLOSE.serviceRestart)
    expect(t.frames.some((f) => f.type === 'error' && f.kind === 'server_restarting')).toBe(true)
    const mint = vi.mocked(t.deps.mintTicket)
    mint.mockRejectedValue(new Error('down'))
    await vi.advanceTimersByTimeAsync(30_000)
    expect(mint.mock.calls.length).toBeGreaterThan(4)
    expect(t.phase()).toBe('reconnecting')
  })

  it('waits out a quiescing turn (1013) and reopens with its own backoff', async () => {
    const t = await connected()
    t.drop(CLOSE.tryAgainLater, 'chat_turn_quiescing')
    expect(t.statuses.at(-1)).toEqual({
      phase: 'quiescing',
      message: QUIESCE_COPY.chat_turn_quiescing,
    })
    await vi.advanceTimersByTimeAsync(1999)
    expect(t.sockets).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(t.sockets).toHaveLength(2)
  })

  it.each(['session_plugins_changed', 'session_awaiting_import'])(
    'becomes read-only after %s and 4409, with no reconnect',
    async (kind) => {
      const t = await connected()
      await t.stream.send('m1', 'refused')
      t.serve({
        type: 'error',
        kind,
        message: 'Cannot continue.',
        persisted: false,
        seq: 1,
      })
      t.drop(CLOSE.refused, kind)
      expect(t.phase()).toBe('readOnly')
      expect(t.deps.onReadOnly).toHaveBeenCalledWith(readOnlyCopy(kind))
      expect(await t.stream.send('m2', 'more')).toBe(false)
      await vi.advanceTimersByTimeAsync(60_000)
      expect(t.sockets).toHaveLength(1)
    },
  )

  it('stays closed after a normal close (1000)', async () => {
    const t = await connected()
    t.drop(CLOSE.normal)
    expect(t.phase()).toBe('closed')
    await vi.advanceTimersByTimeAsync(60_000)
    expect(t.sockets).toHaveLength(1)
  })
})

describe('chat stream: ack and nack', () => {
  it.each<ServerFrame>([
    { type: 'user_message_ack', client_msg_id: 'm1', message_id: 'db1' },
    { type: 'user_message_nack', client_msg_id: 'm1', reason: 'topic_closed' },
    { type: 'error', kind: 'delivery_failed', client_msg_id: 'm1', persisted: true },
  ])('settles the submit on $type', async (frame) => {
    const t = await connected()
    await t.stream.send('m1', 'hi')
    expect(t.stream.pendingCount()).toBe(1)
    t.serve(frame)
    expect(t.stream.pendingCount()).toBe(0)
    t.drop(CLOSE.shuttingDown)
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
  })
})

describe('chat stream: a co-driver', () => {
  it.each<ServerFrame>([
    { type: 'user_message_ack', client_msg_id: 'theirs', message_id: 'db9' },
    { type: 'user_message_nack', client_msg_id: 'theirs', reason: 'topic_closed' },
    { type: 'error', kind: 'delivery_failed', client_msg_id: 'theirs', persisted: true },
    { type: 'done', turn_id: 't9' },
  ])('never settles this tab submit on $type', async (frame) => {
    const t = await connected()
    await t.stream.send('mine', 'hi')
    t.serve(frame)
    expect(t.stream.pendingCount()).toBe(1)
  })
})

describe('chat stream: cancel', () => {
  it('sends cancel on the socket and stops there once the turn ends', async () => {
    const t = await connected()
    t.stream.stop()
    expect(t.last().sent.at(-1)).toEqual({ type: 'cancel' })
    t.serve({ type: 'cancelled', seq: 1 })
    await vi.advanceTimersByTimeAsync(STOP_FALLBACK_MS)
    expect(t.deps.cancelTurns).not.toHaveBeenCalled()
  })

  it('falls back to POST /turns/cancel for the running turn when the socket stop goes unanswered', async () => {
    const t = await connected()
    t.serve({ type: 'token', text: 'a', seq: 1, turn_id: 'turn-7' })
    t.stream.stop()
    await vi.advanceTimersByTimeAsync(STOP_FALLBACK_MS)
    expect(t.deps.cancelTurns).toHaveBeenCalledWith('c1', ['turn-7'])
  })

  it('falls back at once when the runner is not there', async () => {
    const t = await connected()
    t.stream.stop()
    t.serve({ type: 'cancel_result', outcome: 'no_runner' })
    expect(t.deps.cancelTurns).toHaveBeenCalledWith('c1', [])
  })

  it('stops over HTTP when there is no socket', async () => {
    const t = await connected()
    t.drop(CLOSE.normal)
    t.stream.stop()
    expect(t.deps.cancelTurns).toHaveBeenCalledWith('c1', [])
  })

  it('polls a durable stop until the server confirms it', async () => {
    const t = await connected({
      cancelTurns: vi.fn(async (): Promise<TurnCancel> => ({
        durable: true,
        poll_url: '',
        turns: [{ turn_id: 'turn-7', state: 'requested' }],
      })),
      turnStatus: vi.fn(async (): Promise<TurnStatus> => ({
        state: 'idle',
        turns: [
          {
            turn_id: 'turn-7',
            state: 'stopped',
            exec_state: 'ended',
            evidence: '',
            seq: 1,
            stop: 'confirmed',
          },
        ],
      })),
    })
    t.drop(CLOSE.normal)
    t.stream.stop()
    await flush()
    expect(t.deps.onStopCopy).toHaveBeenLastCalledWith(STOP_COPY.requested, 'info')
    await vi.advanceTimersByTimeAsync(3000)
    expect(t.deps.turnStatus).toHaveBeenCalledWith('c1', ['turn-7'])
    expect(t.deps.onStopCopy).toHaveBeenLastCalledWith(STOP_COPY.confirmed, 'info')
  })

  it('says Stop could not be sent when the cancel request fails', async () => {
    const t = await connected({
      cancelTurns: vi.fn(async () => Promise.reject(new Error('down'))),
    })
    t.drop(CLOSE.normal)
    t.stream.stop()
    await flush()
    expect(t.deps.onStopCopy).toHaveBeenLastCalledWith(STOP_COPY.failed, 'error')
  })
})
