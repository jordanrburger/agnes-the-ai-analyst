import { describe, expect, it } from 'vitest'
import { askHref, flagPageOn, type AgentFlag } from '../notifications/panels/agentFlagModel'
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

  it('lists a flag on the page that shows it and on the page its button opens', () => {
    const moved = [
      flag('fix-elsewhere', '/apps/view/finance?tab=closing&focus=A', {
        blocks_close: true,
        action: { label: 'Fix', link: '/apps/view/entries?tab=journal&entity=A' },
      }),
      flag('broken', '/apps/view/%E0%A4%A?tab=closing'),
    ]
    expect(flagsOnPage(moved, 'finance', 'closing', 'A').map((f) => f.id)).toEqual([
      'fix-elsewhere',
    ])
    expect(flagsOnPage(moved, 'entries', 'journal', 'A').map((f) => f.id)).toEqual([
      'fix-elsewhere',
    ])
  })

  it('opens the flagged figure and asks about the page you are on', () => {
    const sameTab = flag('scoped', '/apps/view/finance?tab=balance-sheet', {
      action: {
        label: 'Review',
        link: '/apps/view/finance?tab=balance-sheet&entity=A&line=Receivables',
      },
    })
    expect(flagPageOn(sameTab, 'finance', 'balance-sheet')?.href).toContain('line=Receivables')
    const moved = flag('moved', '/apps/view/finance?tab=closing&focus=A', {
      action: { label: 'Fix', link: '/apps/view/entries?tab=journal&entity=A' },
    })
    const page = flagPageOn(moved, 'finance', 'closing')
    expect(askHref(moved, page?.href)).toMatch(/^\/apps\/view\/finance\?/)
    expect(flagPageOn(moved, 'finance', null, null, true)?.slug).toBe('finance')
    expect(flagsOnPage([moved], 'finance', null, null, 'overview')).toEqual([])
  })

  it('shows nothing for a page no flag points at', () => {
    expect(flagsOnPage(flags, 'finance', 'cash-flow', null)).toEqual([])
  })
})
