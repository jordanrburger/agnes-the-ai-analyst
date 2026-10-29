import { describe, expect, it } from 'vitest'
import type { AgentReach } from '../agents-list/api'
import { chatBlocked, parseAbout, reachView, stateCallouts, viaLine, whoLine } from './aboutModel'

const about = (ownership: object, extra: object = {}) =>
  parseAbout({ card: { status: 'ready', role: 'Answers', ownership }, ...extra })

const words = (info: ReturnType<typeof about>) =>
  viaLine(info)
    .map((p) => p.text)
    .join('')

describe('aboutModel', () => {
  it('words the via line for each way an agent was shared', () => {
    expect(
      words(
        about({ owner_name: 'Dana Novak', via_groups: [{ name: 'Finance' }, { name: 'Ops' }] }),
      ),
    ).toBe('Shared with you by Dana Novak · via Finance and Ops')
    expect(
      words(
        about({
          owner_name: 'Dana',
          via_groups: [
            { name: 'A', added_by: 'Eva' },
            { name: 'B', added_by: 'Jan' },
            { name: 'C', added_by: 'Eva' },
          ],
        }),
      ),
    ).toBe('Shared with you via A +2 · added by admins')
    expect(words(about({ owner_name: 'Dana', via_everyone: true }))).toBe(
      'Shared with everyone by Dana',
    )
    expect(words(about({ owner_name: 'Dana', owner_active: false }))).toBe(
      'Shared with you by Dana (deactivated)',
    )
  })

  it('says who can change it and why chat is blocked', () => {
    const gone = about({ owner_name: 'Dana Novak', owner_active: false })
    expect(whoLine(gone)).toBe('Nobody can change it while Dana’s account is deactivated.')
    expect(chatBlocked(gone, { chat_enabled: true, can_chat: true })).toMatch(/deactivated/)
    expect(
      stateCallouts(about({ owner_name: 'Dana' }), { chat_enabled: true, can_chat: false }).map(
        (c) => c.kind,
      ),
    ).toEqual(['no-chat'])
  })

  it('orders reach areas and words the acts-as callout', () => {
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
    expect(view.heading).toBe('It answers with your access, limited to')
    expect(view.rows.map((row) => [row.label, row.hidden])).toEqual([
      ['Data', '2 items you can’t see'],
      ['Skills', ''],
    ])
    expect(view.callouts[0]?.title).toBe('Keboola acts as Dana')
  })
})
