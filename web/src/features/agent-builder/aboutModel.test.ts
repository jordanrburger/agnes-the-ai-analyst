import { describe, expect, it } from 'vitest'
import type { AgentReach } from '../agents-list/api'
import {
  chatBlocked,
  parseAbout,
  REACH_LIMITED,
  reachView,
  stateCallouts,
  viaLine,
} from './aboutModel'

const about = (ownership: object, extra: object = {}) =>
  parseAbout({ card: { status: 'ready', role: 'Answers', ownership }, ...extra })

const strong = (info: ReturnType<typeof about>) =>
  viaLine(info)
    .filter((p) => p.strong)
    .map((p) => p.text)

describe('aboutModel', () => {
  it('names the owner, the groups or the admins who shared it', () => {
    expect(
      strong(
        about({ owner_name: 'Dana Novak', via_groups: [{ name: 'Finance' }, { name: 'Ops' }] }),
      ),
    ).toEqual(['Dana Novak', 'Finance and Ops'])
    expect(
      strong(
        about({
          owner_name: 'Dana',
          via_groups: [
            { name: 'A', added_by: 'Eva' },
            { name: 'B', added_by: 'Jan' },
            { name: 'C', added_by: 'Eva' },
          ],
        }),
      ),
    ).toEqual(['A +2'])
    expect(
      strong(about({ owner_name: 'Dana', via_groups: [{ name: 'A', added_by: 'Eva' }] })),
    ).toEqual(['A', 'Eva'])
  })

  it('blocks chat for a deactivated owner and calls out a missing chat group', () => {
    const viewer = { chat_enabled: true, can_chat: true }
    expect(chatBlocked(about({ owner_name: 'Dana', owner_active: false }), viewer)).not.toBe('')
    expect(chatBlocked(about({ owner_name: 'Dana' }), viewer)).toBe('')
    expect(
      stateCallouts(about({ owner_name: 'Dana' }), { chat_enabled: true, can_chat: false }).map(
        (c) => c.kind,
      ),
    ).toEqual(['no-chat'])
  })

  it('orders reach areas and raises the acts-as callout', () => {
    const reach: AgentReach = {
      agent_id: 'a1',
      missing: 0,
      areas: [
        {
          area: 'skills',
          items: [{ name: 'Write', type: 'skill' }],
          hidden: [],
          hidden_count: 0,
          open_ended: false,
        },
        {
          area: 'data',
          items: [{ name: 'orders', type: 'table' }],
          hidden: [],
          hidden_count: 2,
          open_ended: false,
        },
      ],
      acts_as_owner: [{ name: 'Keboola' }],
      acts_as_owner_hidden: 0,
    }
    const view = reachView(reach, about({ owner_name: 'Dana' }))
    expect(view.heading).toBe(REACH_LIMITED)
    expect(view.rows.map((row) => [row.area, row.hidden !== ''])).toEqual([
      ['data', true],
      ['skills', false],
    ])
    expect(view.callouts.map((c) => c.kind)).toEqual(['acts-as'])
  })
})
