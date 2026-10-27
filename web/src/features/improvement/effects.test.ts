import { describe, expect, it } from 'vitest'
import { approvedText, retiresText } from './effects'
import type { ProposalSummary } from './types'

type Effects = NonNullable<ProposalSummary['effects']>

const proposal = (effects: Effects | null, statement = 'Quotas follow the calendar year.') => ({
  effects,
  statement,
  target_kind: 'memory',
})

const effects = (retires: Effects['retires']): Effects => ({
  retires,
  reason: null,
  result: null,
  moved_to_memory: false,
  moved_to: null,
})

describe('decision effects', () => {
  it('names the active items an approval retires, hiding ones outside the reviewer’s domains', () => {
    const conflict = proposal(
      effects([
        { id: 'mem_1', title: 'Quota attainment period', active: true },
        { id: null, title: null, active: true },
        { id: 'mem_2', title: 'Already gone', active: false },
      ]),
    )
    expect(retiresText(conflict)).toBe('“Quota attainment period”, an item outside your domains')
  })

  it('says an edited statement was approved without checks, only while effects are on', () => {
    const edited = { decision: 'approve' as const, statement: 'Quotas follow the fiscal year.' }
    expect(approvedText(proposal(effects([])), edited)).toBe(
      'Approved without checks: the item is Not verified.',
    )
    expect(approvedText(proposal(null), edited)).toBe('Approved and applied.')
    expect(
      approvedText(proposal(effects([])), {
        decision: 'approve',
        statement: ' Quotas follow  the calendar year. ',
      }),
    ).toBe('Approved and applied.')
  })
})
