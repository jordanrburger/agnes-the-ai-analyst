import { describe, expect, it } from 'vitest'
import { accessChip, type AccessChipInput } from './accessSummary'

const owner: AccessChipInput = {
  visibility: 'shared',
  dataIdentity: 'owner',
  ownerName: 'Roman Novák',
  isOwner: true,
  canManage: true,
  agents: { enabled: true, ready: true, allowed: 2 },
}

describe('accessChip', () => {
  it('warns an owner when a shared app reads data as the owner', () => {
    const chip = accessChip(owner)
    expect(chip.warn).toBe(true)
    expect(chip.section).toBe('identity')
    expect(chip.text).toBe('Groups · reads as you · 2 agents')
    expect(chip.detail).toBe('Everyone who can open this app sees the data you can see.')
  })

  it('stays neutral when each viewer reads with their own access', () => {
    const chip = accessChip({ ...owner, dataIdentity: 'viewer' })
    expect(chip.warn).toBe(false)
    expect(chip.section).toBe('access')
    expect(chip.text).toBe("Groups · reads with each person's access · 2 agents")
  })

  it('does not warn about a private app', () => {
    expect(accessChip({ ...owner, visibility: 'private' }).warn).toBe(false)
  })

  it('names the owner for an admin managing someone else’s app', () => {
    const chip = accessChip({ ...owner, isOwner: false })
    expect(chip.text).toContain('reads as Roman Novák')
    expect(chip.detail).toContain('the data Roman Novák can see')
  })

  it('gives viewers a calm version without agents and without the warning', () => {
    const chip = accessChip({ ...owner, isOwner: false, canManage: false })
    expect(chip.warn).toBe(false)
    expect(chip.text).toBe("Groups · you see Roman Novák's data")
  })

  it('describes agent access states', () => {
    expect(
      accessChip({ ...owner, agents: { enabled: false, ready: false, allowed: null } }).text,
    ).toContain('no agents')
    expect(
      accessChip({ ...owner, agents: { enabled: true, ready: true, allowed: null } }).text,
    ).toContain('all agents')
    expect(
      accessChip({ ...owner, agents: { enabled: true, ready: true, allowed: 1 } }).text,
    ).toContain('1 agent')
    expect(accessChip({ ...owner, agents: null }).text).toBe('Groups · reads as you')
  })

  it('shows who can open it as the short form', () => {
    expect(accessChip({ ...owner, visibility: 'workspace' }).short).toBe('Everyone')
    expect(
      accessChip({ ...owner, visibility: 'private', isOwner: false, canManage: false }).short,
    ).toBe('Only Roman Novák')
  })
})
