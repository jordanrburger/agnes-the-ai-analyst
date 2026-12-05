import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ServerFrame } from '../../api/chatFrames'
import { ApiError } from '../../api/errors'
import type { TurnCancel, TurnStatus } from './api'
import { CONVERSATION_GONE_COPY, QUIESCE_COPY, readOnlyCopy } from './errorCopy'
import { STOP_COPY } from './turnStatus'
import {
  CLOSE,
  createChatStream,
  IDLE_RETRY_FIRST_MS,
  OUTBOX_DEADLINE_MS,
  QUIESCE_DEADLINE_MS,
  READY_TIMEOUT_MS,
  RESTART_RECONNECT_DEADLINE_MS,
  STOP_FALLBACK_MS,
  type OpenSocket,
  type SocketHandlers,
  type StreamDeps,
  type StreamStatus,
  type Ticket,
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
    mintTicket: vi.fn(async (): Promise<Ticket> => {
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
    onRefused: vi.fn(),
    isTurnInFlight: () => false,
    onFrame: (frame: ServerFrame) => frames.push(frame),
    onFullRefresh: vi.fn(),
    onStatus: (status: StreamStatus) => statuses.push(status),
    onUndelivered: vi.fn(),
    onAdmitting: vi.fn(),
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
  const accept = (socket = last(), frame: ServerFrame = { type: 'ready' }) => {
    socket.open = true
    socket.handlers.onOpen()
    serve(frame, socket)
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

const BROWSER_ZONE = 'Asia/Tokyo'

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubEnv('TZ', BROWSER_ZONE)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllEnvs()
})

describe('chat stream: connect and send', () => {
  it.each(['reconnect', 'pong'] as const)(
    'retires a completed admission from %s status after its terminal frame is lost',
    async (source) => {
      const t = await connected()
      t.serve({ type: 'admission_ready', protocol: 1 })
      await t.stream.send('question', 'Run this once')
      t.serve({
        type: 'user_message_ack',
        client_msg_id: 'question',
        turn_id: 'turn',
        state: 'queued',
      })
      const turnStatus: TurnStatus = {
        state: 'idle',
        turns: [
          { turn_id: 'turn', state: 'completed', exec_state: 'ended', evidence: 'done', seq: 2 },
        ],
      }
      vi.mocked(t.deps.mintTicket).mockResolvedValueOnce({
        wsUrl: '/stream?ticket=next',
        turnInFlight: false,
        turnStatus,
      })
      if (source === 'reconnect') {
        t.drop(1006)
        await vi.advanceTimersByTimeAsync(1000)
        t.accept()
      } else {
        t.deps.isTurnInFlight = () => true
        vi.mocked(t.deps.turnStatus).mockResolvedValueOnce(turnStatus)
        t.serve({ type: 'pong', turn_in_flight: false })
        t.serve({ type: 'pong', turn_in_flight: false })
        await flush()
      }
      expect(t.frames).toContainEqual(
        expect.objectContaining({ type: 'turn_state', turn_id: 'turn', outcome: 'completed' }),
      )
      t.serve({
        type: 'user_message_ack',
        client_msg_id: 'question',
        turn_id: 'turn',
        state: 'queued',
      })
      t.stream.stop()
      expect(t.last().sent.at(-1)).toEqual({ type: 'cancel' })
      expect(t.deps.cancelTurns).not.toHaveBeenCalled()
      expect(
        t.sockets
          .flatMap((socket) => socket.sent)
          .filter((frame) => (frame as { type: string }).type === 'user_msg'),
      ).toHaveLength(1)
      t.stream.close()
    },
  )

  it.each([false, true])(
    'stops every queued and running turn in bounded batches and follows every decision, failed last batch: %s',
    async (failedLastBatch) => {
      const targets = ['running', ...Array.from({ length: 8 }, (_, i) => `queued-${i}`)]
      const t = await connected({
        trackedTurnIds: () => targets,
        cancelTurns: vi.fn(async (_id: string, ids: string[]): Promise<TurnCancel> => {
          if (failedLastBatch && ids.includes('queued-7')) throw new Error('Unavailable')
          return {
            durable: true,
            poll_url: '',
            turns: ids.map((turn_id) => ({ turn_id, state: 'requested' })),
          }
        }),
        turnStatus: vi.fn(async (_id: string, ids: string[]): Promise<TurnStatus> => ({
          state: 'idle',
          turns: ids.map((turn_id) => ({
            turn_id,
            state: 'stopped',
            exec_state: 'ended',
            evidence: 'runner_ended',
            seq: 1,
            stop: 'confirmed',
          })),
        })),
      })
      t.serve({ type: 'admission_ready', protocol: 1 })
      await t.stream.send('follow-up', 'Wait for the runner')
      t.serve({
        type: 'user_message_ack',
        client_msg_id: 'follow-up',
        turn_id: 'queued-7',
        state: 'queued',
      })
      t.stream.stop()
      await flush()
      expect(vi.mocked(t.deps.cancelTurns).mock.calls.map((call) => call[1])).toEqual([
        targets.slice(0, 8),
        targets.slice(8),
      ])
      expect(t.deps.onStopCopy).toHaveBeenLastCalledWith(
        failedLastBatch ? STOP_COPY.failed : STOP_COPY.requested,
        failedLastBatch ? 'error' : 'info',
      )
      await vi.advanceTimersByTimeAsync(3000)
      expect(vi.mocked(t.deps.turnStatus).mock.calls.flatMap((call) => call[1])).toEqual(
        failedLastBatch ? targets.slice(0, 8) : targets,
      )
      expect(t.deps.onStopCopy).toHaveBeenLastCalledWith(
        failedLastBatch ? STOP_COPY.unconfirmed : STOP_COPY.confirmed,
        'info',
      )
      t.stream.close()
    },
  )

  it('keeps healthy idle pongs while an admitted question waits for execution', async () => {
    const t = await connected({ isTurnInFlight: () => true })
    t.serve({ type: 'admission_ready', protocol: 1 })
    await t.stream.send('question', 'Wait for the runner')
    t.serve({
      type: 'user_message_ack',
      client_msg_id: 'question',
      turn_id: 'queued',
      state: 'queued',
    })
    for (let i = 0; i < 3; i += 1) {
      await vi.advanceTimersByTimeAsync(20_000)
      t.serve({ type: 'pong', turn_in_flight: false })
    }
    expect(t.last().closed).toBe(false)
    expect(t.sockets).toHaveLength(1)
    t.serve({ type: 'turn_state', turn_id: 'queued', exec_state: 'delivered' })
    t.serve({ type: 'pong', turn_in_flight: false })
    t.serve({ type: 'pong', turn_in_flight: false })
    expect(t.last().closed).toBe(true)
    t.stream.close()
  })

  it('stops the reopened running turn together with its newly admitted follow-up', async () => {
    const t = await connected({ trackedTurnIds: () => ['running-a'] })
    t.serve({ type: 'admission_ready', protocol: 1 })
    expect(await t.stream.send('follow-up', 'Continue with this too')).toBe(true)
    t.serve({
      type: 'user_message_ack',
      client_msg_id: 'follow-up',
      message_id: 'saved-b',
      turn_id: 'queued-b',
      state: 'queued',
    })
    t.stream.stop()
    await flush()
    expect(t.deps.cancelTurns).toHaveBeenCalledWith('c1', ['running-a', 'queued-b'])
    expect(t.last().sent).not.toContainEqual({ type: 'cancel' })
    t.stream.close()
  })

  it.each([true, false])(
    'adopts the hidden first socket with readiness already received: %s',
    async (ready) => {
      const t = setup()
      const prepared = t.stream.preconnect('c1', '/stream?ticket=initial')
      t.last().open = true
      t.last().handlers.onOpen()
      if (ready) {
        t.serve({ type: 'admission_ready', protocol: 1 })
        t.serve({ type: 'ready', steering_supported: true, turn_in_flight: false })
      }
      expect(t.statuses).toEqual([])
      expect(t.frames).toEqual([])
      expect(t.deps.onConnected).not.toHaveBeenCalled()
      expect(t.deps.onTicket).not.toHaveBeenCalled()
      expect(
        t.stream.sendFrame({ type: 'approval_decision', request_id: 'r', decision: 'allow' }),
      ).toBe(false)
      t.stream.stop()
      expect(t.last().sent).toEqual([{ type: 'ping' }])
      expect(t.deps.cancelTurns).not.toHaveBeenCalled()
      expect(prepared.adopt()).toBe(true)
      const sent = t.stream.send('first', 'Actual question')
      if (!ready) t.serve({ type: 'admission_ready', protocol: 1 })
      expect(await sent).toBe(true)
      expect(t.sockets).toHaveLength(1)
      expect(t.deps.mintTicket).not.toHaveBeenCalled()
      expect(t.last().sent.filter((f) => (f as { type: string }).type === 'user_msg')).toHaveLength(
        1,
      )
      prepared.close()
      expect(t.last().closed).toBe(false)
      await t.stream.open('c1')
      expect(t.sockets).toHaveLength(2)
      expect(t.sockets[0]!.closed).toBe(true)
      expect(t.deps.mintTicket).toHaveBeenCalledTimes(1)
      t.stream.close()
    },
  )

  it.each(['rejected', 'timeout', 'unexpected frame'] as const)(
    'requires a fresh ticket after an unclaimed handshake is %s',
    async (failure) => {
      const t = setup()
      const prepared = t.stream.preconnect('c1', '/stream?ticket=initial')
      const old = t.last()
      if (failure === 'rejected') t.drop(CLOSE.ticketRejected)
      else if (failure === 'timeout') await vi.advanceTimersByTimeAsync(READY_TIMEOUT_MS)
      else t.serve({ type: 'full_refresh' })
      expect(t.statuses).toEqual([])
      expect(t.frames).toEqual([])
      expect(t.deps.mintTicket).not.toHaveBeenCalled()
      expect(prepared.adopt()).toBe(false)
      await t.stream.open('c1')
      t.accept()
      t.serve({ type: 'ready' }, old)
      prepared.close()
      expect(t.sockets).toHaveLength(2)
      expect(t.last().url).toContain('ticket=t1')
      expect(t.last().closed).toBe(false)
      expect(t.frames).toHaveLength(1)
      t.stream.close()
    },
  )

  it('fences an abandoned handle and its late frames from the replacement and claimed socket', async () => {
    const t = setup()
    const abandoned = t.stream.preconnect('c1', '/stream?ticket=old')
    const old = t.last()
    const replacement = t.stream.preconnect('c2', '/stream?ticket=new')
    abandoned.close()
    expect(abandoned.adopt()).toBe(false)
    t.serve({ type: 'ready' }, old)
    old.handlers.onClose(CLOSE.ticketRejected, '')
    expect(t.frames).toEqual([])
    expect(t.last().closed).toBe(false)
    t.last().open = true
    t.serve({ type: 'admission_ready', protocol: 1 })
    expect(replacement.adopt()).toBe(true)
    await vi.advanceTimersByTimeAsync(READY_TIMEOUT_MS)
    abandoned.close()
    replacement.close()
    expect(t.last().closed).toBe(false)
    expect(await t.stream.send('first', 'Keep this connection')).toBe(true)
    expect(t.sockets).toHaveLength(2)
    t.stream.close()
  })

  it.each([
    { type: 'ready' },
    { type: 'ready', heartbeat: true },
    { type: 'ready', steering_supported: true },
  ] as const)(
    'does not promote hidden readiness metadata to a running executor: %j',
    async (metadata) => {
      const t = setup({ requiresRuntimeReady: () => true })
      const prepared = t.stream.preconnect('c1', '/stream?ticket=initial')
      t.last().open = true
      t.serve({ type: 'admission_ready', protocol: 1 })
      t.serve(metadata)
      expect(prepared.adopt()).toBe(true)
      expect(t.phase()).toBe('starting')
      expect(t.frames).toContainEqual(metadata)
      expect(await t.stream.send('early', 'Save this question')).toBe(true)
      expect(t.last().sent).toContainEqual(
        expect.objectContaining({
          type: 'user_msg',
          client_msg_id: 'early',
          admission_protocol: 1,
          timezone: BROWSER_ZONE,
        }),
      )
      t.serve({ type: 'runner_ready' })
      expect(t.phase()).toBe('open')
      t.stream.close()
    },
  )

  it('saves through admission readiness while engine startup and recovery stay separate', async () => {
    const t = setup({ requiresRuntimeReady: () => true })
    await t.stream.open('c1')
    t.last().open = true
    t.last().handlers.onOpen()
    const sent = t.stream.send('early', 'Save this question')
    await flush()
    expect(t.last().sent).not.toContainEqual(expect.objectContaining({ type: 'user_msg' }))
    t.serve({ type: 'admission_ready', protocol: 1 })
    await flush()
    expect(t.last().sent).toContainEqual({
      type: 'user_msg',
      client_msg_id: 'early',
      text: 'Save this question',
      admission_protocol: 1,
      timezone: BROWSER_ZONE,
    })
    expect(await sent).toBe(true)
    expect(t.phase()).toBe('starting')
    t.serve({ type: 'ready', steering_supported: true })
    expect(t.phase()).toBe('starting')
    expect(t.frames).toContainEqual({ type: 'ready', steering_supported: true })
    t.serve({ type: 'pong', turn_in_flight: false })
    expect(t.phase()).toBe('starting')
    t.serve({
      type: 'user_message_ack',
      client_msg_id: 'early',
      message_id: 'saved',
      turn_id: 'queued-turn',
      state: 'queued',
    })
    t.serve({ type: 'turn_state', turn_id: 'queued-turn', exec_state: 'reserved' })
    t.stream.stop()
    await flush()
    expect(t.deps.cancelTurns).toHaveBeenCalledWith('c1', ['queued-turn'])
    expect(t.last().sent).not.toContainEqual({ type: 'cancel' })
    t.serve({ type: 'error', kind: 'subprocess_crashed', auto_respawn: true })
    expect(t.phase()).toBe('reconnecting')
    t.serve({ type: 'admission_ready', protocol: 1 })
    t.serve({ type: 'ready', heartbeat: true })
    expect(t.phase()).toBe('reconnecting')
    t.serve({ type: 'runner_ready' })
    expect(t.phase()).toBe('open')
    t.drop(CLOSE.tryAgainLater, 'server_upgrading')
    await vi.advanceTimersByTimeAsync(2_000)
    t.accept()
    expect(
      t.sockets.flatMap((s) => s.sent).filter((f) => (f as { type: string }).type === 'user_msg'),
    ).toEqual([
      {
        type: 'user_msg',
        client_msg_id: 'early',
        text: 'Save this question',
        admission_protocol: 1,
        timezone: BROWSER_ZONE,
      },
    ])
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
    t.stream.close()
  })

  it('keeps a reconnected legacy executor usable without Copilot admission or a second boot frame', async () => {
    const t = setup()
    await t.stream.open('c1')
    t.last().open = true
    t.last().handlers.onOpen()
    t.serve({ type: 'ready', heartbeat: true, turn_in_flight: false })
    t.serve({ type: 'ready', steering_supported: false })
    expect(t.phase()).toBe('open')
    expect(await t.stream.send('follow-up', 'Continue this conversation')).toBe(true)
    expect(t.last().sent).toContainEqual({
      type: 'user_msg',
      client_msg_id: 'follow-up',
      text: 'Continue this conversation',
      timezone: BROWSER_ZONE,
    })
    t.stream.close()
  })

  it.each([
    { hidden: false, admission: true },
    { hidden: true, admission: true },
    { hidden: false, admission: false },
  ])(
    'invalidates native readiness when its executor is replaced: %j',
    async ({ hidden, admission }) => {
      const t = setup({ requiresRuntimeReady: () => true })
      const prepared = hidden ? t.stream.preconnect('c1', '/stream?ticket=initial') : null
      if (!hidden) await t.stream.open('c1')
      t.last().open = true
      if (admission) t.serve({ type: 'admission_ready', protocol: 1 })
      t.serve({ type: 'runner_ready' })
      expect(t.stream.isRuntimeReady('c1')).toBe(true)
      t.serve({ type: 'ready' })
      t.serve({ type: 'ready', heartbeat: true })
      t.serve({ type: 'ready', steering_supported: true })
      if (prepared) expect(prepared.adopt()).toBe(true)
      expect(t.stream.isRuntimeReady('c1')).toBe(false)
      expect(t.phase()).toBe('starting')
      const sent = t.stream.send('replacement', 'Continue with the replacement')
      await flush()
      if (admission) {
        expect(await sent).toBe(true)
        expect(t.last().sent).toContainEqual(expect.objectContaining({ admission_protocol: 1 }))
      } else {
        expect(t.last().sent).not.toContainEqual(expect.objectContaining({ type: 'user_msg' }))
      }
      t.serve({ type: 'runner_ready' })
      expect(t.stream.isRuntimeReady('c1')).toBe(true)
      expect(t.phase()).toBe('open')
      expect(await sent).toBe(true)
      t.stream.close()
    },
  )

  it('waits for the pending admission identity before stopping and reconciles a lost ACK', async () => {
    const t = setup()
    await t.stream.open('c1')
    t.last().open = true
    t.last().handlers.onOpen()
    t.serve({ type: 'admission_ready', protocol: 1 })
    const sent = t.stream.send('early', 'Save this question')
    await flush()
    expect(t.last().sent).toContainEqual({
      type: 'user_msg',
      client_msg_id: 'early',
      text: 'Save this question',
      admission_protocol: 1,
      timezone: BROWSER_ZONE,
    })
    expect(await sent).toBe(true)
    t.stream.stop()
    expect(t.last().sent).not.toContainEqual({ type: 'cancel' })
    expect(t.deps.cancelTurns).not.toHaveBeenCalled()
    t.stream.noteAccepted('c1', [{ clientMsgId: 'early', turnId: 'saved-turn' }])
    await flush()
    expect(t.stream.pendingCount()).toBe(0)
    expect(t.deps.cancelTurns).toHaveBeenCalledWith('c1', ['saved-turn'])
    t.drop(CLOSE.shuttingDown)
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
    expect(t.phase()).toBe('closed')
    t.stream.close()
  })

  it('keeps unknown admission protocols behind actual engine readiness', async () => {
    const t = setup()
    await t.stream.open('c1')
    t.last().open = true
    t.last().handlers.onOpen()
    const sent = t.stream.send('legacy', 'Wait for the runner')
    t.last().handlers.onMessage(JSON.stringify({ type: 'admission_ready', protocol: 2 }))
    await flush()
    expect(t.last().sent).not.toContainEqual(expect.objectContaining({ type: 'user_msg' }))
    t.serve({ type: 'runner_ready' })
    expect(await sent).toBe(true)
    expect(t.last().sent.filter((f) => (f as { type: string }).type === 'user_msg')).toHaveLength(1)
    t.stream.close()
  })

  it('does not admit a new message during runner recovery until actual readiness', async () => {
    const t = await connected()
    t.serve({ type: 'error', kind: 'subprocess_crashed', auto_respawn: true })
    const sent = t.stream.send('new-question', 'Continue here')
    await flush()
    expect(t.last().sent).not.toContainEqual(expect.objectContaining({ type: 'user_msg' }))
    t.serve({ type: 'ready', heartbeat: true })
    await flush()
    expect(t.last().sent).not.toContainEqual(expect.objectContaining({ type: 'user_msg' }))
    t.serve({ type: 'runner_ready' })
    expect(await sent).toBe(true)
    expect(t.last().sent.filter((row) => (row as { type: string }).type === 'user_msg')).toEqual([
      {
        type: 'user_msg',
        client_msg_id: 'new-question',
        text: 'Continue here',
        timezone: BROWSER_ZONE,
      },
    ])
    t.stream.close()
  })

  it('keeps idle runner recovery visible across transport readiness until the runner is ready', async () => {
    let active = false
    const t = await connected({ isTurnInFlight: () => active })
    t.serve({ type: 'error', kind: 'subprocess_crashed', auto_respawn: true })
    expect(t.phase()).toBe('reconnecting')
    t.serve({ type: 'pong', turn_in_flight: false })
    expect(t.phase()).toBe('reconnecting')
    t.serve({ type: 'error', kind: 'engine_error', message: 'A separate engine fault' })
    expect(t.phase()).toBe('reconnecting')
    t.drop(1006)
    await vi.advanceTimersByTimeAsync(1000)
    t.accept(t.last(), { type: 'ready', heartbeat: true })
    expect(t.phase()).toBe('reconnecting')
    t.serve({ type: 'ready', turn_in_flight: false })
    expect(t.phase()).toBe('open')
    for (const error of [
      { type: 'error', kind: 'subprocess_crashed', auto_respawn: false },
      { type: 'error', kind: 'engine_error', auto_respawn: true },
    ] as const) {
      t.serve(error)
      expect(t.phase()).toBe('open')
    }
    active = true
    t.serve({
      type: 'error',
      kind: 'subprocess_crashed',
      auto_respawn: true,
      turn_id: 'older-turn',
    })
    expect(t.phase()).toBe('open')
    expect(
      t.sockets
        .flatMap((socket) => socket.sent)
        .filter((value) => (value as { type: string }).type === 'user_msg'),
    ).toEqual([])
    t.stream.close()
  })

  it('reconnects when idle runner recovery outlasts its bound despite healthy heartbeats', async () => {
    const t = await connected()
    t.serve({ type: 'error', kind: 'subprocess_crashed', auto_respawn: true })
    for (let elapsed = 0; elapsed < QUIESCE_DEADLINE_MS; elapsed += 20_000) {
      await vi.advanceTimersByTimeAsync(20_000)
      t.serve({ type: 'pong', turn_in_flight: false })
    }
    expect(t.statuses.some((status) => status.phase === 'failed')).toBe(false)
    expect(t.sockets[0]?.closed).toBe(true)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(t.deps.mintTicket).toHaveBeenCalledTimes(2)
    t.accept()
    expect(t.phase()).toBe('open')
    t.stream.close()
  })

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
      { type: 'user_msg', text: 'hello', client_msg_id: 'm1', timezone: BROWSER_ZONE },
    ])
    expect(t.phase()).toBe('open')
  })

  it('uses the ticket a new session came with instead of minting one', async () => {
    const t = setup()
    await t.stream.open('c1', '/api/chat/sessions/c1/stream?ticket=fresh')
    expect(t.deps.mintTicket).not.toHaveBeenCalled()
    expect(t.last().url).toBe('/api/chat/sessions/c1/stream?ticket=fresh')
  })

  it('gives a submit back when the server never says ready within the outbox deadline', async () => {
    const t = setup()
    await t.stream.open('c1')
    const sent = t.stream.send('m1', 'hello')
    await vi.advanceTimersByTimeAsync(30_000)
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(OUTBOX_DEADLINE_MS + READY_TIMEOUT_MS)
    expect(await sent).toBe(false)
    expect(t.deps.onUndelivered).toHaveBeenCalledWith([{ clientMsgId: 'm1', text: 'hello' }], false)
  })

  it('drops a held message silently when its conversation is closed', async () => {
    const t = await connected()
    vi.mocked(t.deps.mintTicket).mockRejectedValue(new ApiError('Internal Server Error', 500))
    t.drop(CLOSE.normal)
    const sent = t.stream.send('m1', 'old chat')
    await vi.advanceTimersByTimeAsync(10_000)
    t.stream.close()
    expect(await sent).toBe(false)
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
  })

  it('stops holding a message once the conversation is refused as gone', async () => {
    const t = await connected()
    vi.mocked(t.deps.mintTicket).mockRejectedValue(new ApiError('Not Found', 404))
    t.drop(CLOSE.normal)
    const sent = t.stream.send('m1', 'to nowhere')
    await vi.advanceTimersByTimeAsync(10_000)
    expect(await sent).toBe(false)
    const minted = vi.mocked(t.deps.mintTicket).mock.calls.length
    await vi.advanceTimersByTimeAsync(OUTBOX_DEADLINE_MS * 2)
    expect(t.deps.mintTicket).toHaveBeenCalledTimes(minted)
    expect(t.statuses.at(-1)).toEqual({ phase: 'failed', message: CONVERSATION_GONE_COPY })
  })

  it('withdraws a held message on Stop without asking the server to cancel', async () => {
    const t = await connected()
    vi.mocked(t.deps.mintTicket).mockRejectedValue(new ApiError('Internal Server Error', 500))
    t.drop(CLOSE.normal)
    const sent = t.stream.send('m1', 'never mind')
    await vi.advanceTimersByTimeAsync(10_000)
    t.stream.stop()
    expect(await sent).toBe(false)
    expect(t.deps.onUndelivered).toHaveBeenCalledWith(
      [{ clientMsgId: 'm1', text: 'never mind' }],
      false,
    )
    expect(t.deps.cancelTurns).not.toHaveBeenCalled()
    expect(t.stream.isQueued('m1')).toBe(false)
  })

  it('does not count a long sleep against the outbox deadline', async () => {
    const t = await connected()
    vi.mocked(t.deps.mintTicket).mockRejectedValue(new ApiError('Internal Server Error', 500))
    t.drop(CLOSE.normal)
    void t.stream.send('m1', 'before sleep')
    await vi.advanceTimersByTimeAsync(10_000)
    vi.setSystemTime(Date.now() + 10 * 60_000)
    t.stream.wake()
    await vi.advanceTimersByTimeAsync(10_000)
    expect(t.stream.isQueued('m1')).toBe(true)
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
  })

  it('does not count time offline against the outbox deadline', async () => {
    let online = false
    const t = await connected({ isOnline: () => online })
    const mint = vi.mocked(t.deps.mintTicket)
    const ticket = mint.getMockImplementation()
    mint.mockRejectedValue(new ApiError('Internal Server Error', 500))
    t.drop(CLOSE.normal)
    const sent = t.stream.send('m1', 'held')
    await vi.advanceTimersByTimeAsync(OUTBOX_DEADLINE_MS * 3)
    expect(t.stream.isQueued('m1')).toBe(true)
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
    online = true
    if (ticket) mint.mockImplementation(ticket)
    t.stream.wake()
    await flush()
    t.accept()
    expect(await sent).toBe(true)
  })

  it('holds a message while the connection is down and sends it once it is back', async () => {
    const t = await connected()
    const mint = vi.mocked(t.deps.mintTicket)
    const ticket = mint.getMockImplementation()
    mint.mockRejectedValue(new ApiError('Internal Server Error', 500))
    t.drop(CLOSE.normal)
    const sent = t.stream.send('m1', 'queued')
    await vi.advanceTimersByTimeAsync(20_000)
    expect(t.stream.isQueued('m1')).toBe(true)
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
    expect(t.statuses.some((status) => status.phase === 'failed')).toBe(false)
    if (ticket) mint.mockImplementation(ticket)
    t.stream.wake()
    await flush()
    t.accept()
    expect(await sent).toBe(true)
    expect(t.last().sent).toContainEqual(
      expect.objectContaining({ type: 'user_msg', client_msg_id: 'm1', text: 'queued' }),
    )
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
  })

  it('sends a held message as soon as a wake mid-backoff reconnects', async () => {
    const t = await connected()
    const mint = vi.mocked(t.deps.mintTicket)
    const ticket = mint.getMockImplementation()
    mint.mockRejectedValue(new ApiError('Internal Server Error', 500))
    t.drop(1006)
    const sent = t.stream.send('m1', 'held')
    await vi.advanceTimersByTimeAsync(1_500)
    if (ticket)
      mint.mockImplementation(
        (id) => new Promise((resolve) => setTimeout(() => resolve(ticket(id)), 100)),
      )
    t.stream.wake()
    await vi.advanceTimersByTimeAsync(100)
    t.accept(t.last(), { type: 'admission_ready', protocol: 1 })
    await flush()
    expect(t.last().sent).toContainEqual(
      expect.objectContaining({ type: 'user_msg', client_msg_id: 'm1', text: 'held' }),
    )
    expect(await sent).toBe(true)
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
  it.each([['ready'], ['pong']])(
    'resets the retry budget on %s without another answer',
    async (kind) => {
      const t = await connected()
      for (let attempt = 0; attempt < 4; attempt += 1) {
        t.drop(1006)
        await vi.advanceTimersByTimeAsync(1000)
        expect(t.sockets).toHaveLength(attempt + 2)
        t.last().open = true
        if (kind === 'ready') t.serve({ type: 'ready', heartbeat: true })
        else t.serve({ type: 'pong', turn_in_flight: false })
      }
      expect(t.statuses.some((status) => status.phase === 'failed')).toBe(false)
    },
  )

  it.each([
    [CLOSE.tryAgainLater, 'takeover_deferred'],
    [1006, ''],
  ])(
    'recovers automatically after %i and temporary upgrade tickets without replaying an admitted message',
    async (code, reason) => {
      const t = await connected()
      await t.stream.send('m1', 'calculate total')
      t.serve({ type: 'user_message_ack', client_msg_id: 'm1', message_id: 'db1' })
      t.serve({ type: 'assistant_message', content: '400 USD', turn_id: 'turn1' })
      t.serve({ type: 'done', turn_id: 'turn1' })
      const restartAt = Date.now()
      vi.mocked(t.deps.mintTicket).mockImplementation(async () => {
        if (Date.now() - restartAt < 15_000)
          throw new ApiError('503 Service Unavailable', 503, [], { error: 'server_upgrading' })
        return { wsUrl: '/api/chat/sessions/c1/stream?ticket=recovered', turnInFlight: false }
      })
      t.drop(code, reason)
      await vi.advanceTimersByTimeAsync(15_000)
      expect(t.statuses.some((status) => status.phase === 'failed')).toBe(false)
      await vi.advanceTimersByTimeAsync(10_000)
      expect(t.sockets).toHaveLength(2)
      t.accept()
      expect(t.phase()).toBe('open')
      expect(
        t.sockets
          .flatMap((socket) => socket.sent)
          .filter(
            (frame) =>
              typeof frame === 'object' &&
              frame !== null &&
              'type' in frame &&
              frame.type === 'user_msg',
          ),
      ).toEqual([
        { type: 'user_msg', text: 'calculate total', client_msg_id: 'm1', timezone: BROWSER_ZONE },
      ])
      expect(t.deps.onUndelivered).not.toHaveBeenCalled()
      expect(t.deps.onSendFailure).not.toHaveBeenCalled()
    },
  )

  it('waits through transient initial tickets before admitting a draft exactly once', async () => {
    const t = setup()
    vi.mocked(t.deps.mintTicket).mockRejectedValueOnce(new ApiError('503 Service Unavailable', 503))
    await t.stream.open('c1')
    const sent = t.stream.send('m1', 'kept draft')
    await vi.advanceTimersByTimeAsync(2_000)
    expect(t.sockets).toHaveLength(1)
    t.accept()
    expect(await sent).toBe(true)
    expect(t.last().sent).toEqual([
      { type: 'ping' },
      { type: 'user_msg', text: 'kept draft', client_msg_id: 'm1', timezone: BROWSER_ZONE },
    ])
    expect(t.deps.mintTicket).toHaveBeenCalledTimes(2)
    expect(t.deps.onUndelivered).not.toHaveBeenCalled()
  })

  it('keeps retrying temporary ticket failures quietly past the recovery deadline', async () => {
    const t = await connected()
    const mint = vi.mocked(t.deps.mintTicket)
    const ticket = mint.getMockImplementation()
    mint.mockRejectedValue(new ApiError('503 Service Unavailable', 503))
    t.drop(1006)
    await vi.advanceTimersByTimeAsync(135_000)
    expect(t.phase()).toBe('idle')
    const attempts = mint.mock.calls.length
    if (ticket) mint.mockImplementation(ticket)
    await vi.advanceTimersByTimeAsync(IDLE_RETRY_FIRST_MS)
    expect(mint.mock.calls.length).toBeGreaterThan(attempts)
    t.accept()
    expect(t.phase()).toBe('open')
    expect(t.statuses.some((status) => status.phase === 'failed')).toBe(false)
  })

  it.each([401, 403])(
    'hands a refused initial ticket (%i) to the access handler',
    async (status) => {
      const t = setup()
      const error = new ApiError('refused', status)
      vi.mocked(t.deps.mintTicket).mockRejectedValue(error)
      await t.stream.open('c1')
      await vi.advanceTimersByTimeAsync(120_000)
      expect(t.phase()).toBe('closed')
      expect(t.deps.mintTicket).toHaveBeenCalledTimes(1)
      expect(t.deps.onRefused).toHaveBeenCalledWith(error)
    },
  )

  it('says a conversation is gone when its initial ticket is not found', async () => {
    const t = setup()
    vi.mocked(t.deps.mintTicket).mockRejectedValue(new ApiError('Not Found', 404))
    await t.stream.open('c1')
    await vi.advanceTimersByTimeAsync(120_000)
    expect(t.statuses.at(-1)).toEqual({ phase: 'failed', message: CONVERSATION_GONE_COPY })
    expect(t.deps.mintTicket).toHaveBeenCalledTimes(1)
  })

  it('keeps retrying quietly when the initial ticket fails for another reason', async () => {
    const t = setup()
    const mint = vi.mocked(t.deps.mintTicket)
    const ticket = mint.getMockImplementation()
    mint.mockRejectedValueOnce(new ApiError('Internal Server Error', 500))
    await t.stream.open('c1')
    expect(t.phase()).toBe('idle')
    if (ticket) mint.mockImplementation(ticket)
    await vi.advanceTimersByTimeAsync(IDLE_RETRY_FIRST_MS)
    expect(t.sockets).toHaveLength(1)
    expect(t.statuses.some((status) => status.message)).toBe(false)
  })

  it('retries three times with backoff, then rests quietly, gives the submit back and wakes on demand', async () => {
    const t = await connected()
    await t.stream.send('m1', 'pending')
    t.drop(CLOSE.ticketRejected)
    expect(t.phase()).toBe('reconnecting')
    for (const delay of [1000, 2000, 4000]) {
      await vi.advanceTimersByTimeAsync(delay - 1)
      const before = t.sockets.length
      await vi.advanceTimersByTimeAsync(1)
      expect(t.sockets.length).toBe(before + 1)
      t.drop(CLOSE.ticketRejected)
    }
    expect(t.statuses.at(-1)).toEqual({ phase: 'idle', message: undefined })
    expect(t.deps.onUndelivered).toHaveBeenCalledWith(
      [{ clientMsgId: 'm1', text: 'pending' }],
      true,
    )
    await vi.advanceTimersByTimeAsync(IDLE_RETRY_FIRST_MS - 1)
    expect(t.sockets).toHaveLength(4)
    t.stream.wake()
    await vi.advanceTimersByTimeAsync(0)
    expect(t.sockets).toHaveLength(5)
    t.accept()
    expect(t.phase()).toBe('open')
  })

  it('keeps recovering through repeated abnormal socket failures within a bounded window', async () => {
    const t = await connected()
    t.drop(1006)
    for (let elapsed = 0; elapsed < 20_000; elapsed += 1_000) {
      await vi.advanceTimersByTimeAsync(1_000)
      if (!t.last().closed) t.drop(1006)
    }
    expect(t.phase()).not.toBe('failed')
    for (let elapsed = 0; elapsed < 120_000; elapsed += 1_000) {
      await vi.advanceTimersByTimeAsync(1_000)
      if (!t.last().closed) t.drop(1006)
    }
    expect(t.phase()).toBe('idle')
    const sockets = t.sockets.length
    await vi.advanceTimersByTimeAsync(IDLE_RETRY_FIRST_MS)
    expect(t.sockets).toHaveLength(sockets + 1)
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

  it('stops quietly on a companion refusal (4409) and gives the submit back', async () => {
    const t = await connected()
    await t.stream.send('m1', 'kept')
    t.drop(CLOSE.refused)
    expect(t.deps.onUndelivered).toHaveBeenCalledWith([{ clientMsgId: 'm1', text: 'kept' }], true)
    expect(t.phase()).toBe('closed')
    await vi.advanceTimersByTimeAsync(600_000)
    expect(t.sockets).toHaveLength(1)
  })

  it('lets a fresh ticket decide after 4404: reconnects, or says the conversation is gone', async () => {
    const t = await connected()
    t.drop(CLOSE.sessionNotFound)
    await vi.advanceTimersByTimeAsync(1000)
    expect(t.sockets).toHaveLength(2)
    t.accept()
    expect(t.phase()).toBe('open')
    vi.mocked(t.deps.mintTicket).mockRejectedValue(new ApiError('Not Found', 404))
    t.drop(CLOSE.sessionNotFound)
    await vi.advanceTimersByTimeAsync(1000)
    expect(t.statuses.at(-1)).toEqual({ phase: 'failed', message: CONVERSATION_GONE_COPY })
    const minted = vi.mocked(t.deps.mintTicket).mock.calls.length
    await vi.advanceTimersByTimeAsync(600_000)
    expect(t.deps.mintTicket).toHaveBeenCalledTimes(minted)
  })

  it('hands a sign-in refusal during a reconnect to the access handler', async () => {
    const t = await connected()
    const error = new ApiError('Unauthorized', 401)
    vi.mocked(t.deps.mintTicket).mockRejectedValue(error)
    t.drop(1006)
    await vi.advanceTimersByTimeAsync(1000)
    expect(t.deps.onRefused).toHaveBeenCalledWith(error)
    expect(t.phase()).toBe('closed')
    await vi.advanceTimersByTimeAsync(600_000)
    expect(t.deps.mintTicket).toHaveBeenCalledTimes(2)
  })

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

  it.each([
    ['during a normal reconnect', null],
    ['while recovering from a restart', CLOSE.serviceRestart],
  ])(
    'rests quietly after the bound when the sandbox cannot start %s and gives a waiting message back, even though pongs arrive before ready',
    async (_label, firstClose) => {
      const t = await connected()
      await t.stream.send('m1', 'waiting')
      if (firstClose !== null) {
        t.drop(firstClose)
        await vi.advanceTimersByTimeAsync(10_000)
        const reopened = t.last()
        reopened.open = true
        reopened.handlers.onOpen()
        t.serve({ type: 'admission_ready', protocol: 1 })
        t.serve({ type: 'pong', turn_in_flight: false })
      }
      t.drop(CLOSE.sandboxStartFailed, 'sandbox_start_failed')
      for (let attempt = 0; attempt < 10 && t.phase() !== 'idle'; attempt += 1) {
        await vi.advanceTimersByTimeAsync(10_000)
        const next = t.last()
        if (next.closed) continue
        next.open = true
        next.handlers.onOpen()
        t.serve({ type: 'admission_ready', protocol: 1 })
        t.serve({ type: 'pong', turn_in_flight: false })
        t.drop(CLOSE.sandboxStartFailed, 'sandbox_start_failed')
      }
      expect(t.phase()).toBe('idle')
      expect(t.statuses.some((status) => status.phase === 'failed')).toBe(false)
      expect(t.deps.onUndelivered).toHaveBeenCalledWith(
        [{ clientMsgId: 'm1', text: 'waiting' }],
        true,
      )
      const opened = t.sockets.length
      expect(opened).toBeLessThanOrEqual(6)
      await vi.advanceTimersByTimeAsync(IDLE_RETRY_FIRST_MS)
      expect(t.sockets).toHaveLength(opened + 1)
    },
  )

  it('rests quietly when an idle conversation cannot start, and gives a newly opened one its own budget', async () => {
    const t = await connected()
    for (let attempt = 0; attempt < 10 && t.phase() !== 'idle'; attempt += 1) {
      t.drop(CLOSE.sandboxStartFailed, 'sandbox_start_failed')
      await vi.advanceTimersByTimeAsync(10_000)
      const next = t.last()
      if (next.closed) continue
      next.open = true
      next.handlers.onOpen()
    }
    expect(t.phase()).toBe('idle')
    expect(t.statuses.some((status) => status.phase === 'failed')).toBe(false)
    const sockets = t.sockets.length
    await vi.advanceTimersByTimeAsync(IDLE_RETRY_FIRST_MS)
    expect(t.sockets).toHaveLength(sockets + 1)
    await t.stream.open('c2')
    t.accept(t.last(), { type: 'admission_ready', protocol: 1 })
    t.drop(CLOSE.sandboxStartFailed, 'sandbox_start_failed')
    expect(t.phase()).toBe('reconnecting')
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

  it('outlasts a restart longer than its deadline: waits for the server, then reconnects', async () => {
    let serverBack = () => {}
    const waitForServer = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          serverBack = resolve
        }),
    )
    const t = await connected({ waitForServer })
    t.drop(CLOSE.serviceRestart)
    const mint = vi.mocked(t.deps.mintTicket)
    const ticket = mint.getMockImplementation()
    mint.mockRejectedValue(new Error('down'))
    await vi.advanceTimersByTimeAsync(RESTART_RECONNECT_DEADLINE_MS + 15_000)
    expect(waitForServer).toHaveBeenCalledTimes(1)
    expect(t.phase()).toBe('reconnecting')
    if (ticket) mint.mockImplementation(ticket)
    serverBack()
    await vi.advanceTimersByTimeAsync(2_000)
    expect(t.sockets.length).toBeGreaterThan(1)
    expect(t.phase()).not.toBe('failed')
  })

  it('keeps waiting for the server when a turn-cleanup close takes over an upgrade quiesce', async () => {
    const waitForServer = vi.fn(() => new Promise<void>(() => {}))
    const t = await connected({ waitForServer })
    t.drop(CLOSE.tryAgainLater, 'server_upgrading')
    await vi.advanceTimersByTimeAsync(2_000)
    vi.mocked(t.deps.mintTicket).mockRejectedValue(new ApiError('500', 500, [], {}))
    t.drop(CLOSE.tryAgainLater, 'chat_turn_quiescing')
    await vi.advanceTimersByTimeAsync(QUIESCE_DEADLINE_MS + 15_000)
    expect(waitForServer).toHaveBeenCalledTimes(1)
    expect(t.phase()).not.toBe('failed')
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

  it.each(['session_plugins_changed', 'session_awaiting_import', 'computers_disabled'])(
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

  it.each([
    ['after', ['provider_not_configured', 'session_awaiting_import']],
    ['before', ['session_awaiting_import', 'provider_not_configured']],
  ])(
    'does not lock the conversation when "awaiting import" comes %s a missing chat engine',
    async (_order, kinds) => {
      const t = await connected()
      await t.stream.send('m1', 'Why did revenue drop?')
      kinds.forEach((kind, index) =>
        t.serve({
          type: 'error',
          kind,
          message: 'Cannot continue.',
          persisted: true,
          seq: index + 1,
        }),
      )
      t.drop(CLOSE.refused, 'session_awaiting_import')
      expect(t.phase()).not.toBe('readOnly')
      expect(t.deps.onReadOnly).not.toHaveBeenCalled()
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

describe('chat stream: frames for another message', () => {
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
