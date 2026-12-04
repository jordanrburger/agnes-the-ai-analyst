import { describe, expect, it } from 'vitest'
import { joinNames, monthWord, trustView } from './trustModel'
import type { AppTrust } from './useAppTrust'
import { trustCovers, trustPeriod } from './useAppTrust'

const NOW = new Date(2026, 11, 3, 10, 0)

const base: AppTrust = {
  app: 'fin',
  period: '2026-11',
  applies: true,
  verdict: 'ok',
  stale_tables: [],
  missing: [],
  no_data: false,
  failed_count: 0,
  reasons: [],
  freshness_measured: true,
  details_tab: 'closing',
  sources_tab: 'sources',
}

describe('trust wording', () => {
  it('names the month, with the year only when it is not this year', () => {
    expect(monthWord('2026-11', NOW)).toBe('November')
    expect(monthWord('2025-11', NOW)).toBe('November 2025')
  })

  it('joins names the way a person would', () => {
    expect(joinNames(['A'])).toBe('A')
    expect(joinNames(['A', 'B'])).toBe('A and B')
    expect(joinNames(['A', 'B', 'C'])).toBe('A, B and C')
    expect(joinNames(['A', 'B', 'C', 'D'])).toBe('A, B and 2 more')
  })

  it('shows nothing when the data is fine, the page is not covered or the app could not answer', () => {
    expect(trustView(base).kind).toBe('none')
    expect(trustView({ ...base, applies: false, verdict: null }).kind).toBe('none')
    expect(trustView(null).kind).toBe('none')
  })

  it('says which table is old and when it was imported', () => {
    const at = new Date(2026, 11, 1, 4, 0).toISOString()
    const view = trustView(
      {
        ...base,
        verdict: 'stale',
        stale_tables: [{ key: 'journal', label: 'Journal', last_import: at }],
      },
      { now: NOW },
    )
    expect(view.kind).toBe('stale')
    if (view.kind !== 'stale') return
    expect(view.text).toMatch(
      /^November's journal was last imported on .+ at .+\. Postings after that/,
    )
    expect(view.link).toBe('sources')
  })

  it('names several old tables with the oldest import', () => {
    const view = trustView(
      {
        ...base,
        verdict: 'stale',
        stale_tables: [
          { key: 'journal', label: 'Journal', last_import: null },
          { key: 'balance_sheet', label: 'Balance sheet', last_import: null },
        ],
      },
      { now: NOW },
    )
    expect(view.kind === 'stale' && view.text).toBe(
      "November's journal and balance sheet weren't imported recently. Newer postings may be missing.",
    )
  })

  it('gives the oldest import when several tables are old, without dating every one', () => {
    const view = trustView(
      {
        ...base,
        verdict: 'stale',
        stale_tables: [
          { key: 'journal', label: 'Journal', last_import: new Date(2026, 11, 1, 4).toISOString() },
          { key: 'vat', label: 'VAT ledger', last_import: new Date(2026, 11, 2, 4).toISOString() },
        ],
      },
      { now: NOW },
    )
    expect(view.kind === 'stale' && view.text).toMatch(
      /^November's journal and VAT ledger are old\. The oldest was imported on .+\. Newer postings/,
    )
  })

  it('stops on failed checks with the reasons and a deliberate way through', () => {
    const blocked: AppTrust = {
      ...base,
      verdict: 'blocked',
      failed_count: 4,
      reasons: [
        'ACME: the trial balance is off by Kč12,400.',
        '14 of 220 expected invoices are missing.',
        'X: y',
      ],
    }
    const stop = trustView(blocked, { now: NOW })
    expect(stop).toEqual({
      kind: 'stop',
      title: "November's numbers aren't ready",
      message: '4 data checks failed, so the numbers on this page could be wrong.',
      reasons: blocked.reasons,
      more: 1,
      link: 'details',
    })
    expect(trustView(blocked, { now: NOW, shownAnyway: true })).toEqual({
      kind: 'not_ready',
      text: '4 data checks failed for November. These numbers could be wrong.',
      link: 'details',
    })
  })

  it('says whose books have not arrived and sends people to the data sources', () => {
    const blocked: AppTrust = {
      ...base,
      verdict: 'blocked',
      missing: [
        { entity: 'A_01', label: 'ACME Czechia' },
        { entity: 'B_01', label: 'ACME Germany' },
      ],
    }
    expect(trustView(blocked, { now: NOW })).toEqual({
      kind: 'stop',
      title: "November's books haven't arrived yet",
      message:
        'ACME Czechia and ACME Germany have no November data yet, so this page would be incomplete.',
      reasons: [],
      more: 0,
      link: 'sources',
    })
    const one = trustView(
      { ...blocked, missing: [blocked.missing![0]!] },
      { now: NOW, shownAnyway: true },
    )
    expect(one.kind === 'not_ready' && one.text).toBe(
      'ACME Czechia has no November data yet. These numbers are incomplete.',
    )
  })

  it('stays plain when the app says not ready without saying why', () => {
    const view = trustView({ ...base, verdict: 'blocked' }, { now: NOW })
    expect(view.kind === 'stop' && view.message).toBe(
      "The app's data check didn't pass, so the numbers on this page could be wrong.",
    )
  })

  it('leaves the button out when the app names no page for it', () => {
    const view = trustView(
      { ...base, verdict: 'stale', sources_tab: null, details_tab: null },
      { now: NOW },
    )
    expect(view.kind === 'stale' && view.link).toBeNull()
  })
})

describe('which month and page', () => {
  const trust = { tabs: ['income'], month_parameter: 'month' }

  it('reads the month the app reports, in either format', () => {
    expect(trustPeriod(trust, { month: '2026-10' })).toBe('2026-10')
    expect(trustPeriod(trust, { month: '202610' })).toBe('2026-10')
    expect(trustPeriod(trust, { month: 'October' })).toBeNull()
    expect(trustPeriod(trust, { month: '2026-13' })).toBeNull()
    expect(trustPeriod({ tabs: [] }, { month: '2026-10' })).toBeNull()
  })

  it('covers only the pages the app lists', () => {
    expect(trustCovers(trust, 'income')).toBe(true)
    expect(trustCovers(trust, 'closing')).toBe(false)
    expect(trustCovers(trust, null)).toBe(false)
    expect(trustCovers(null, 'income')).toBe(false)
  })
})
