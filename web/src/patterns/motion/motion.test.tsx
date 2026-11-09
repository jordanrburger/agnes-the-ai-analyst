import { act, render, renderHook, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AiBeam } from './AiBeam'
import { useMotionEnv } from './motionEnv'
import { Iridescence } from './Iridescence'
import { ThinkingOrb } from './ThinkingOrb'
import { VoiceGlow } from './VoiceGlow'
import { gazeToward, useAvatarLife, type AvatarLifeInput } from './useAvatarLife'

vi.mock('thinking-orbs', () => ({
  ThinkingOrb: ({ state, paused }: { state: string; paused?: boolean }) => (
    <i data-testid="orb" data-state={state} data-paused={String(Boolean(paused))} />
  ),
}))

vi.mock('voice-glow', () => ({
  VoiceBeam: ({ children, paused }: { children: ReactNode; paused?: boolean }) => (
    <div data-testid="voice" data-paused={String(Boolean(paused))}>
      {children}
    </div>
  ),
}))

const root = document.documentElement

function newLook() {
  act(() => {
    root.dataset.look = 'next'
  })
}

function reduceMotion() {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query.includes('reduce'),
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
}

beforeEach(() => {
  delete root.dataset.look
})

afterEach(() => {
  vi.unstubAllGlobals()
  delete root.dataset.look
})

describe('motion kit: today’s look', () => {
  it('keeps every surface as it was', () => {
    render(
      <>
        <ThinkingOrb fallback={<span>Loading…</span>} />
        <VoiceGlow>
          <span>Voice call</span>
        </VoiceGlow>
      </>,
    )
    expect(screen.getByText('Loading…')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByText('Voice call')).toBeInTheDocument()
    expect(screen.queryByTestId('voice')).not.toBeInTheDocument()
  })
})

describe('AiBeam', () => {
  it('shows one beam per screen and hands it on when the first stops', () => {
    const { rerender } = render(
      <>
        <AiBeam active>
          <span>Composer</span>
        </AiBeam>
        <AiBeam active>
          <span>Card</span>
        </AiBeam>
      </>,
    )
    const beam = (text: string) => screen.getByText(text).closest('.ai-beam')
    expect(beam('Composer')).toHaveAttribute('data-ai-beam', 'on')
    expect(beam('Card')).toHaveAttribute('data-ai-beam', 'off')
    rerender(
      <>
        <AiBeam active={false}>
          <span>Composer</span>
        </AiBeam>
        <AiBeam active>
          <span>Card</span>
        </AiBeam>
      </>,
    )
    expect(beam('Composer')).toHaveAttribute('data-ai-beam', 'off')
    expect(beam('Card')).toHaveAttribute('data-ai-beam', 'on')
  })

  it('takes the surface radius so the beam follows its corners', () => {
    render(
      <AiBeam active radius={12}>
        <span>Card</span>
      </AiBeam>,
    )
    const style = screen.getByText('Card').closest<HTMLElement>('.ai-beam')?.style
    expect(style?.getPropertyValue('--ai-beam-radius')).toBe('12px')
  })
})

describe('ThinkingOrb', () => {
  it('names the moment for screen readers and maps it to the orb', async () => {
    newLook()
    render(<ThinkingOrb moment="searching" />)
    expect(screen.getByRole('status', { name: 'Searching' })).toBeInTheDocument()
    expect(await screen.findByTestId('orb')).toHaveAttribute('data-state', 'searching')
  })

  it('holds still under reduced motion', async () => {
    reduceMotion()
    newLook()
    render(<ThinkingOrb />)
    expect(await screen.findByTestId('orb')).toHaveAttribute('data-paused', 'true')
  })
})

describe('VoiceGlow in the new look', () => {
  it('wraps the call and keeps reacting under reduced motion', async () => {
    reduceMotion()
    newLook()
    render(
      <VoiceGlow level={0.4}>
        <span>Voice call</span>
      </VoiceGlow>,
    )
    expect(await screen.findByTestId('voice')).toHaveAttribute('data-paused', 'false')
  })
})

function Avatar(props: AvatarLifeInput) {
  const life = useAvatarLife(props)
  return (
    <span ref={life.ref} className={life.className} data-testid="avatar">
      <span className="aura-eyes" />
    </span>
  )
}

describe('useAvatarLife', () => {
  it('hops when a run starts and flinches when it fails', () => {
    newLook()
    const { rerender } = render(<Avatar running={false} />)
    const avatar = screen.getByTestId('avatar')
    expect(avatar).toHaveClass('avatar-life')
    rerender(<Avatar running />)
    expect(avatar).toHaveClass('is-hop')
    rerender(<Avatar running={false} outcome="error" />)
    expect(avatar).toHaveClass('is-flinch')
  })

  it('blinks on success and dozes after a quiet spell', () => {
    vi.useFakeTimers()
    newLook()
    const { rerender } = render(<Avatar dozeAfterMs={1000} />)
    const avatar = screen.getByTestId('avatar')
    rerender(<Avatar dozeAfterMs={1000} outcome="success" />)
    expect(avatar).toHaveClass('is-blink')
    act(() => {
      vi.advanceTimersByTime(1200)
    })
    expect(avatar).not.toHaveClass('is-blink')
    expect(avatar).toHaveClass('is-dozing')
    vi.useRealTimers()
  })

  it('stays still in today’s look and under reduced motion', () => {
    const { rerender } = render(<Avatar running={false} />)
    rerender(<Avatar running />)
    expect(screen.getByTestId('avatar')).not.toHaveClass('is-hop')
    reduceMotion()
    newLook()
    rerender(<Avatar running={false} outcome="error" />)
    expect(screen.getByTestId('avatar')).not.toHaveClass('is-flinch')
  })

  it('turns the eyes toward what it looks at', () => {
    const from = new DOMRect(0, 0, 32, 32)
    const right = gazeToward(from, new DOMRect(400, 0, 32, 32))
    expect(right.gx).toBeCloseTo(6)
    expect(right.gy).toBeCloseTo(0)
    const below = gazeToward(from, new DOMRect(0, 130, 32, 32))
    expect(below.gx).toBeCloseTo(0)
    expect(below.gy).toBeCloseTo(2.5)
  })
})

describe('Iridescence', () => {
  it('draws nothing in today’s look', () => {
    const { container } = render(<Iridescence />)
    expect(container.querySelector('.iridescence')).toBeNull()
  })

  it('falls back to a still gradient when the browser cannot draw it', () => {
    newLook()
    const { container } = render(<Iridescence />)
    const surface = container.querySelector('.iridescence')
    expect(surface).toHaveAttribute('aria-hidden')
    expect(surface).toHaveClass('iridescence--static')
  })
})

describe('AiBeam ready', () => {
  it('shows the still ring while someone writes, and the beam takes over while working', () => {
    const { rerender } = render(
      <AiBeam active={false} ready>
        <span>Ask</span>
      </AiBeam>,
    )
    const beam = () => screen.getByText('Ask').closest('.ai-beam')
    expect(beam()).toHaveAttribute('data-ai-beam', 'ready')
    rerender(
      <AiBeam active ready>
        <span>Ask</span>
      </AiBeam>,
    )
    expect(beam()).toHaveAttribute('data-ai-beam', 'on')
  })
})

it('updates motion preferences through legacy media listeners and releases them', () => {
  const listeners = new Set<() => void>()
  const query = {
    matches: false,
    addListener: vi.fn((listener: () => void) => listeners.add(listener)),
    removeListener: vi.fn((listener: () => void) => listeners.delete(listener)),
  }
  vi.stubGlobal('matchMedia', () => query)
  const { result, unmount } = renderHook(useMotionEnv)
  expect(result.current.reduced).toBe(false)
  expect(listeners.size).toBe(1)
  act(() => {
    query.matches = true
    for (const listener of listeners) listener()
  })
  expect(result.current.reduced).toBe(true)
  unmount()
  expect(listeners.size).toBe(0)
  expect(query.removeListener).toHaveBeenCalledOnce()
})
