import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AgentAvatar, avatarStateFor, type AgentAvatarState } from './AgentAvatar'
import { avatarColors } from './aura/avatarSvg'
import { AGENT_COLORS, agentColorFor } from './identityColors'

describe('AgentAvatar', () => {
  it('draws the same colours for the same seed', () => {
    expect(avatarColors('agent-1')).toEqual(avatarColors('agent-1'))
  })

  it('spreads seeds across every agent colour', () => {
    const names = new Set(Array.from({ length: 400 }, (_, i) => agentColorFor(`agent-${i}`).name))
    expect([...names].sort()).toEqual(AGENT_COLORS.map((c) => c.name).sort())
  })

  it('renders a decorative avatar sized to the request, with two eyes', () => {
    const { container } = render(<AgentAvatar seed="agent-1" size={40} />)
    const avatar = container.querySelector<HTMLElement>('.aura')
    expect(avatar?.style.width).toBe('40px')
    expect(container.querySelectorAll('.aura-eye')).toHaveLength(2)
    expect(container.firstElementChild?.getAttribute('aria-hidden')).toBe('true')
  })

  it('gives every avatar its own gradient ids, so two on a page never share paint', () => {
    const { container } = render(
      <>
        <AgentAvatar seed="a" />
        <AgentAvatar seed="b" />
      </>,
    )
    const ids = [...container.querySelectorAll('clipPath, linearGradient, radialGradient')].map(
      (c) => c.id,
    )
    expect(new Set(ids).size).toBe(ids.length)
  })

  it('draws Agnes as the orb logo and each agent as round glass in its colour', () => {
    const agnes = render(<AgentAvatar seed="" kind="default" />).container
    expect(agnes.querySelector('.aura--agnes .aura-body image')?.getAttribute('href')).toBe(
      '/static/img/agnes-orb.webp',
    )
    const stops = (c: Element) =>
      [...c.querySelectorAll('.aura-body stop')].map((s) => s.getAttribute('stop-color'))
    const agent = render(<AgentAvatar seed="agent-1" />).container
    expect(agent.querySelector('image')).toBeNull()
    expect(stops(agent).length).toBeGreaterThan(0)
  })

  it('draws Agnes from the small image at small sizes and the large one when large', () => {
    const href = (size: number) =>
      render(<AgentAvatar seed="" kind="default" size={size} />)
        .container.querySelector('.aura-body image')
        ?.getAttribute('href')
    expect(href(24)).toBe('/static/img/agnes-orb.webp')
    expect(href(96)).toBe('/static/img/agnes-orb.webp')
    expect(href(192)).toBe('/static/img/agnes-orb-lg.webp')
  })

  it('carries the state on the avatar, with a glyph on the badge when someone needs to look', () => {
    const shown = (state: AgentAvatarState) =>
      render(<AgentAvatar seed="a" state={state} />).container
    expect(shown('working').querySelector('.aura.is-working')).not.toBeNull()
    expect(shown('working').querySelector('.aura-badge-glyph')).toBeNull()
    expect(shown('attention').querySelector('.aura-badge-glyph')).not.toBeNull()
    expect(shown('error').querySelector('.aura-badge-glyph')).not.toBeNull()
    expect(shown('success').querySelector('.aura-badge-glyph')).not.toBeNull()
  })

  it('shows a removed agent offline, whatever it was doing', () => {
    const { container } = render(<AgentAvatar seed="a" kind="gone" state="working" />)
    expect(container.querySelector('.aura.is-offline')).not.toBeNull()
    expect(container.querySelector('.aura.is-working')).toBeNull()
  })

  it('wears the same badge for a status everywhere: amber only when something waits on you', () => {
    expect(avatarStateFor('needs-you')).toBe('attention')
    expect(avatarStateFor('stuck')).toBe('working')
    expect(avatarStateFor('failed')).toBe('error')
    expect(avatarStateFor('running')).toBe('working')
    expect(avatarStateFor('ready')).toBe('idle')
    expect(avatarStateFor('draft')).toBe('idle')
    expect(avatarStateFor('unavailable')).toBe('idle')
  })

  it('glows only when asked, and never as a removed agent', () => {
    const glow = (c: Element) => c.querySelector('.aura--glow')
    expect(glow(render(<AgentAvatar seed="a" track />).container)).toBeNull()
    expect(glow(render(<AgentAvatar seed="a" track glow />).container)).not.toBeNull()
    expect(glow(render(<AgentAvatar seed="a" kind="gone" track glow />).container)).toBeNull()
  })

  it('never turns a ring, Agnes or not, now that avatars are round', () => {
    const ring = (c: Element) => c.querySelector('.aura-ring')?.getAttribute('transform') ?? ''
    expect(ring(render(<AgentAvatar seed="a" state="working" />).container)).toBe('')
    expect(ring(render(<AgentAvatar seed="" kind="default" state="working" />).container)).toBe('')
  })
})
