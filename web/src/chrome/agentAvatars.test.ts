import { describe, expect, it } from 'vitest'

describe('chat greeting avatar', () => {
  it('wears the live halo when it greets you, and only then', async () => {
    document.body.innerHTML = `
      <span id="hero" data-agent-avatar="a1" data-agent-avatar-size="76" data-agent-avatar-track="cursor"></span>
      <span id="row" data-agent-avatar="a2" data-agent-avatar-size="20"></span>
      <span id="gone" data-agent-avatar="a3" data-agent-avatar-kind="gone" data-agent-avatar-track="cursor"></span>
    `
    const { installAgentAvatars } = await import('./agentAvatars')
    installAgentAvatars()
    const aura = (id: string) => document.querySelector(`#${id} .aura`)
    expect(aura('hero')).toHaveClass('aura--hero', 'aura--glow')
    expect(aura('row')).not.toHaveClass('aura--glow')
    expect(aura('gone')).not.toHaveClass('aura--glow')
  })
})
