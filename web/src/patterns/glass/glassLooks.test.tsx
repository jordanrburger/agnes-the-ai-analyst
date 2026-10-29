import { render, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AgentAvatar } from '../AgentAvatar'
import fixture from '../agentAvatarLooks.json'
import { GEL_COLOR, gelCalm, gelShapeIndex, gelStateFor } from '../gel/gelLook'
import {
  glassColourFor,
  glassEnabled,
  glassShapeFor,
  lookFor,
  rememberLook,
  resetLooksForTests,
} from './glassLooks'

const engine = vi.hoisted(() => ({ supported: true, created: [] as Record<string, unknown>[] }))

vi.mock('../gel/engine', () => ({
  gelSupported: () => engine.supported,
  createGelBot: (options: Record<string, unknown>) => {
    const el = document.createElement('canvas')
    const entry = { ...options }
    engine.created.push(entry)
    return {
      el,
      update: (next: Record<string, unknown>) => Object.assign(entry, next),
      destroy: () => undefined,
    }
  },
}))

function boot(looks: Record<string, [string, string]>) {
  const node = document.createElement('script')
  node.id = 'agent-avatar-looks'
  node.type = 'application/json'
  node.textContent = JSON.stringify({ v: 1, looks })
  document.body.appendChild(node)
  resetLooksForTests()
}

afterEach(() => {
  document.getElementById('agent-avatar-looks')?.remove()
  resetLooksForTests()
  engine.supported = true
  engine.created.length = 0
})

describe('gel agent avatars', () => {
  it.each([
    {
      name: 'stays off when the server sends no looks',
      setup: () => expect(glassEnabled()).toBe(false),
      avatar: <AgentAvatar seed="agent-1" size={40} />,
    },
    {
      name: 'falls back without WebGL',
      setup: () => {
        boot({ a1: ['amber', 'none'] })
        engine.supported = false
      },
      avatar: <AgentAvatar seed="a1" size={40} />,
    },
    {
      name: 'keeps Agnes as her own mark',
      setup: () => boot({}),
      avatar: <AgentAvatar seed="" kind="default" />,
    },
  ])('draws today’s avatar: $name', ({ setup, avatar }) => {
    setup()
    render(avatar)
    expect(engine.created).toHaveLength(0)
  })

  it('picks the same colour as the server for every seed', () => {
    for (const row of fixture as { seed: string; glass: string; shape: string }[]) {
      expect(glassColourFor(row.seed)).toBe(row.glass)
      expect(glassShapeFor(row.seed)).toBe(row.shape)
    }
  })

  it('takes a look picked in another window of the app, such as the open conversation', async () => {
    boot({ a1: ['amber', 'none'] })
    expect(lookFor('a1').colour).toBe('amber')
    const other = new BroadcastChannel('agnes-agent-looks')
    other.postMessage({ seed: 'a1', look: ['cobalt', 'none', glassShapeFor('a1')] })
    await waitFor(() => expect(lookFor('a1').colour).toBe('cobalt'))
    other.close()
  })

  it.each([
    { size: 40, lively: false, calm: true, where: 'list' },
    { size: 40, lively: true, calm: false, where: 'lively list row' },
    { size: 56, lively: false, calm: false, where: 'header' },
  ])('is calm=$calm in a $where', ({ size, lively, calm }) => {
    expect(gelCalm(size, lively)).toBe(calm)
  })

  it.each([
    { state: 'working', draft: false, expected: 'working' },
    { state: 'attention', draft: false, expected: 'attention' },
    { state: 'offline', draft: false, expected: 'paused' },
    { state: 'idle', draft: true, expected: 'draft' },
    { state: 'error', draft: true, expected: 'error' },
  ] as const)(
    'maps $state (draft: $draft) onto the bot as $expected',
    ({ state, draft, expected }) => {
      expect(gelStateFor(state, { draft })).toBe(expected)
    },
  )

  it('passes a new state to the running bot', () => {
    boot({ a1: ['teal', 'none'] })
    const { rerender } = render(<AgentAvatar seed="a1" size={56} state="idle" />)
    rerender(<AgentAvatar seed="a1" size={56} state="working" />)
    expect(engine.created[0]).toMatchObject({ state: 'working' })
  })

  it('draws a live bot in the stored colour and repaints when an owner picks a new one', () => {
    boot({ a1: ['amber', 'none'] })
    expect(lookFor('a1').colour).toBe('amber')
    const { rerender } = render(<AgentAvatar seed="a1" size={40} />)
    expect(engine.created[0]).toMatchObject({
      color: GEL_COLOR.amber[0],
      color2: GEL_COLOR.amber[1],
      size: 40,
      calm: true,
      state: 'idle',
      shape: gelShapeIndex(glassShapeFor('a1')),
    })
    rememberLook('a1', { colour: 'violet', accessory: 'none', shape: 'cloud' })
    rerender(<AgentAvatar seed="a1" size={40} />)
    expect(engine.created[0]).toMatchObject({
      color: GEL_COLOR.violet[0],
      color2: GEL_COLOR.violet[1],
      shape: gelShapeIndex('cloud'),
    })
  })
})
