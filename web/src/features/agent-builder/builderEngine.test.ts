import { describe, expect, it, vi } from 'vitest'
import type { SocketHandlers } from '../chat/stream'
import { createBuilderEngine, EngineError, SessionRefused, type EngineDeps } from './builderEngine'

function harness(overrides: Partial<EngineDeps> = {}) {
  const sockets: { handlers: SocketHandlers; sent: string[]; open: boolean }[] = []
  const deps: EngineDeps = {
    createSession: vi.fn(async () => ({ id: 's1', ws_url: '/ws/s1' })),
    ticket: vi.fn(async () => '/ws/s1?t'),
    archive: vi.fn(),
    openSocket: (_url, handlers) => {
      const socket = { handlers, sent: [] as string[], open: false }
      sockets.push(socket)
      return { isOpen: () => socket.open, send: (data) => socket.sent.push(data), close: () => {} }
    },
    onPageHide: () => {},
    submitId: () => 'm1',
    ...overrides,
  }
  const handBack = vi.fn()
  const toolCalls = vi.fn()
  const engine = createBuilderEngine(deps, {
    label: 'test',
    noun: 'The assistant',
    resolveLabel: 'Preparing the assistant…',
    resolveSlug: () => '',
    sessionKey: () => 'agent-1',
    onAssistant: async (raw) => raw.toUpperCase(),
    onToolCall: toolCalls,
    onHandBack: handBack,
  })
  const connect = () => {
    const socket = sockets.at(-1)
    if (!socket) return
    socket.open = true
    socket.handlers.onOpen()
  }
  const frame = (data: object) => sockets.at(-1)?.handlers.onMessage(JSON.stringify(data))
  return { engine, deps, sockets, frame, connect, handBack, toolCalls }
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0))

describe('builder engine', () => {
  it('opens a session, streams, hands tool calls over and settles the reply', async () => {
    const { engine, sockets, frame, connect, toolCalls } = harness()
    const sent = engine.send('hello')
    expect(engine.getState().phase).toEqual({
      kind: 'resolving',
      label: 'Preparing the assistant…',
    })
    await flush()
    connect()
    await sent
    expect(JSON.parse(sockets[0]?.sent[0] ?? '{}')).toMatchObject({
      type: 'user_msg',
      text: 'hello',
    })
    frame({ type: 'token', text: 'Hi' })
    expect(engine.getState().stream).toBe('Hi')
    frame({ type: 'tool_call', tool: 'mcp__agnes__agent_builder_propose', args: { patch: {} } })
    expect(toolCalls).toHaveBeenCalledOnce()
    frame({ type: 'assistant_message', content: 'done' })
    await flush()
    expect(engine.getState().msgs.at(-1)).toEqual({ role: 'assistant', text: 'DONE' })
    expect(engine.getState().phase).toBeNull()
  })

  it('takes a refused message back out and hands it back', async () => {
    const { engine, frame, connect, handBack } = harness()
    const sent = engine.send('again')
    await flush()
    connect()
    await sent
    frame({ type: 'user_message_nack', reason: 'rate_limit', client_msg_id: 'm1' })
    expect(handBack).toHaveBeenCalledWith('again')
    expect(engine.getState().msgs).toEqual([])
    expect(engine.getState().err).toBe(
      'You have sent too many messages this hour. Try again later.',
    )
  })

  it('stops before the socket opens without an error', async () => {
    const { engine } = harness()
    const sent = engine.send('wait')
    await flush()
    engine.cancel()
    await expect(sent).rejects.toMatchObject({ kind: 'stopped' })
    expect(engine.getState().err).toBeNull()
  })

  it('reports a refused session with its status for the fallback', async () => {
    const { engine } = harness({
      createSession: async () => {
        throw new SessionRefused(403, 'chat_access_denied', '')
      },
    })
    const failure = await engine.send('x').catch((error: unknown) => error)
    expect(failure).toBeInstanceOf(EngineError)
    expect(failure).toMatchObject({ status: 403, kind: 'chat_access_denied' })
  })
})
