import { describe, expect, it } from 'vitest'
import type { AgentFlag } from '../notifications/panels/agentFlagModel'
import { flagsOnPage } from './PageFlags'

const flag = (id: string, link: string | null, over: Partial<AgentFlag> = {}) =>
  ({
    id,
    key: id,
    kind: 'finding',
    state: 'open',
    title: id,
    link,
    agent: { id: 'a', name: 'Agent' },
    to: { type: 'user' },
    created_at: '2026-12-02T10:00:00Z',
    updated_at: '2026-12-02T10:00:00Z',
    ...over,
  }) as AgentFlag

describe('flags on an app page', () => {
  const flags = [
    flag('other-tab', '/apps/view/finance?tab=balance-sheet&entity=B'),
    flag('other-app', '/apps/view/sales?tab=income-statement'),
    flag('not-an-app', '/inbox'),
    flag('b', '/apps/view/finance?tab=income-statement&entity=B'),
    flag('a', '/apps/view/finance?tab=income-statement&entity=A'),
    flag('blocker', null, {
      blocks_close: true,
      action: { label: 'Open', link: '/apps/view/finance?tab=income-statement&entity=C' },
    }),
  ]

  it('keeps only this app and page, the company on screen first, then blockers', () => {
    expect(flagsOnPage(flags, 'finance', 'income-statement', 'A').map((f) => f.id)).toEqual([
      'a',
      'blocker',
      'b',
    ])
  })

  it('puts blockers, then decisions, then other flags', () => {
    const page = '/apps/view/finance?tab=closing&entity=A'
    const mixed = [
      flag('flag', page),
      flag('decide', page, { kind: 'action', report: 'close' }),
      flag('blocks', page, { blocks_close: true }),
    ]
    expect(flagsOnPage(mixed, 'finance', 'closing', 'A').map((f) => f.id)).toEqual([
      'blocks',
      'decide',
      'flag',
    ])
  })

  it('shows nothing for a page no flag points at', () => {
    expect(flagsOnPage(flags, 'finance', 'cash-flow', null)).toEqual([])
  })
})
