import { describe, expect, it } from 'vitest'
import { quickPlan, type WatchChannel } from './watchChannelApi'

const channel = (id: string) =>
  ({
    id,
    name: 'Artifact watcher',
    target_kind: 'agent',
    agent_slug: 'artifact-watcher',
    deliver_to: 'agnes',
    digest_minutes: 15,
  }) as WatchChannel

describe('quickPlan', () => {
  it('says Agnes creates the watcher agent and makes it the default', () => {
    const plan = quickPlan([], null, [], false)
    expect(plan.kind).toBe('new')
    expect(plan.summary).toMatch(/Agnes creates this agent and makes it your default/)
  })

  it('says a reused agent becomes the default', () => {
    const plan = quickPlan([], null, [{ id: 'a1', name: 'Artifact watcher' }], false)
    expect(plan.summary).toMatch(/It also becomes your default for future watches\.$/)
  })

  it('says nothing about defaults when the channel already is the default', () => {
    expect(quickPlan([channel('c1')], 'c1', [], false).summary).not.toMatch(/default/)
    expect(quickPlan([channel('c1')], null, [], false).summary).toMatch(/becomes your default/)
  })

  it('says so when a channel already watches this artifact', () => {
    const plan = quickPlan([channel('c1'), channel('c2')], 'c1', [], false, new Set(['c1']))
    expect(plan.kind).toBe('watching')
    expect(plan.summary).toMatch(/You already watch this/)
  })

  it('names where an agent channel tells you, in plain words', () => {
    expect(quickPlan([channel('c1')], 'c1', [], false).summary).toBe(
      'New versions and comments go to “Artifact watcher”, which tells you in your Inbox, a summary every 15 minutes.',
    )
  })
})
