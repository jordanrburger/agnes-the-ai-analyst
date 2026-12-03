import { describe, expect, it } from 'vitest'
import { askHref, askText, withFlag, type AgentFlag } from './agentFlagModel'

const flag = (over: Partial<AgentFlag> = {}) =>
  ({
    id: 'flag_1',
    key: 'k',
    kind: 'finding',
    state: 'open',
    title: 'Closing cash doesn’t match the balance sheet',
    entity_label: 'Acme CZ',
    report_label: 'Cash flow',
    line: 'Closing cash',
    link: '/apps/view/finance?tab=cash-flow&entity=ACME-CZ',
    agent: { id: 'a', name: 'Reporting' },
    to: { type: 'user' },
    created_at: '2026-12-02T10:00:00Z',
    updated_at: '2026-12-02T10:00:00Z',
    ...over,
  }) as AgentFlag

describe('Ask about this', () => {
  it('asks about the flag, its company and where it sits', () => {
    expect(askText(flag())).toBe(
      'About the flag “Closing cash doesn’t match the balance sheet” (Acme CZ, Cash flow › Closing cash): what does it mean, and what should I do?',
    )
  })

  it('opens the flag’s app page with the question waiting, keeping its own parameters', () => {
    const href = askHref(flag())!
    const url = new URL(href, 'https://x.invalid')
    expect(url.pathname).toBe('/apps/view/finance')
    expect(url.searchParams.get('tab')).toBe('cash-flow')
    expect(url.searchParams.get('entity')).toBe('ACME-CZ')
    expect(url.searchParams.get('ask')).toContain('Closing cash')
  })

  it('prefers the action’s page and offers nothing for a flag outside an app', () => {
    expect(
      askHref(flag({ action: { label: 'Open', link: '/apps/view/finance?tab=closing' } })),
    ).toContain('tab=closing')
    expect(askHref(flag({ link: '/inbox', action: null }))).toBeNull()
    expect(askHref(flag({ link: null, action: null }))).toBeNull()
  })
})

describe('withFlag', () => {
  it('marks an app page opened from a flag, once, and leaves other links alone', () => {
    expect(withFlag('/apps/view/fin?tab=closing', 'f1')).toBe('/apps/view/fin?tab=closing&flag=f1')
    expect(withFlag('/apps/view/fin', 'f1')).toBe('/apps/view/fin?flag=f1')
    expect(withFlag('/apps/view/fin?flag=f0', 'f1')).toBe('/apps/view/fin?flag=f0')
    expect(withFlag('/inbox', 'f1')).toBe('/inbox')
    expect(withFlag('/apps/view/fin?tab=x#top', 'f1')).toBe('/apps/view/fin?tab=x&flag=f1#top')
  })
})
