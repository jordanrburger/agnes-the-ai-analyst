import { render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AgentAvatar } from '../AgentAvatar'
import fixture from '../agentAvatarLooks.json'
import { gelCalm, gelShapeIndex, gelStateFor } from '../gel/gelLook'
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
    el.className = 'gel-bot'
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
  it('stays off and draws today’s avatar when the server sends no looks', () => {
    expect(glassEnabled()).toBe(false)
    const { container } = render(<AgentAvatar seed="agent-1" size={40} />)
    expect(container.querySelector('.aura--gel')).toBeNull()
  })

  it('falls back to today’s avatar without WebGL', () => {
    boot({ a1: ['amber', 'none'] })
    engine.supported = false
    const { container } = render(<AgentAvatar seed="a1" size={40} />)
    expect(container.querySelector('.aura--gel')).toBeNull()
    expect(container.querySelector('.aura-svg')).not.toBeNull()
  })

  it('picks the same colour as the server for every seed', () => {
    for (const row of fixture as { seed: string; glass: string; shape: string }[]) {
      expect(glassColourFor(row.seed)).toBe(row.glass)
      expect(glassShapeFor(row.seed)).toBe(row.shape)
    }
  })

  it('draws a live bot in the stored colour with a shape of its own', () => {
    boot({ a1: ['amber', 'none'] })
    expect(lookFor('a1').colour).toBe('amber')
    const { container } = render(<AgentAvatar seed="a1" size={40} />)
    expect(container.querySelector('.aura--gel .gel-bot')).not.toBeNull()
    expect(engine.created[0]).toMatchObject({
      color: '#ffbb3d',
      color2: '#f4541c',
      size: 40,
      calm: true,
      state: 'idle',
    })
    expect(engine.created[0]).toMatchObject({ shape: gelShapeIndex(glassShapeFor('a1')) })
  })

  it('stays calm in lists and comes alive in headers', () => {
    expect(gelCalm(40, false)).toBe(true)
    expect(gelCalm(40, true)).toBe(false)
    expect(gelCalm(56, false)).toBe(false)
  })

  it('maps agent states, drafts and paused agents onto the bot', () => {
    expect(gelStateFor('working')).toBe('working')
    expect(gelStateFor('attention')).toBe('attention')
    expect(gelStateFor('offline')).toBe('paused')
    expect(gelStateFor('idle', { draft: true })).toBe('draft')
    expect(gelStateFor('error', { draft: true })).toBe('error')
  })

  it('passes a new state to the running bot', () => {
    boot({ a1: ['teal', 'none'] })
    const { rerender } = render(<AgentAvatar seed="a1" size={56} state="idle" />)
    rerender(<AgentAvatar seed="a1" size={56} state="working" />)
    expect(engine.created[0]).toMatchObject({ state: 'working' })
  })

  it('keeps Agnes as her own mark', () => {
    boot({})
    const { container } = render(<AgentAvatar seed="" kind="default" />)
    expect(container.querySelector('.aura--gel')).toBeNull()
  })

  it('repaints when an owner picks a new colour', () => {
    boot({ a1: ['teal', 'none'] })
    const { container, rerender } = render(<AgentAvatar seed="a1" size={44} />)
    rememberLook('a1', { colour: 'violet', accessory: 'none', shape: 'cloud' })
    rerender(<AgentAvatar seed="a1" size={44} />)
    expect(container.querySelector('[data-glass-look]')?.getAttribute('data-glass-look')).toBe(
      'violet',
    )
    expect(engine.created[0]).toMatchObject({
      color: '#b97ef2',
      color2: '#7032d9',
      shape: gelShapeIndex('cloud'),
    })
  })
})
