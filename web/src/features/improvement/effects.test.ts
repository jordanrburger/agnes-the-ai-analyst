import { describe, expect, it } from 'vitest'
import { itemsRetired, skipsChecks } from './effects'
import type { ProposalSummary } from './types'

type Effects = NonNullable<ProposalSummary['effects']>

const effects = (retires: Effects['retires']): Effects => ({
  retires,
  reason: null,
  result: null,
  moved_to_memory: false,
  moved_to: null,
})

const proposal = (fx: Effects | null) => ({
  effects: fx,
  statement: 'Quotas follow the calendar year.',
  target_kind: 'memory',
})

describe('decision effects', () => {
  it('counts only the items an approval would still retire', () => {
    const retired = itemsRetired(
      proposal(
        effects([
          { id: 'mem_1', title: 'Quota attainment period', active: true, retired_by_this: false },
          { id: null, title: null, active: true, retired_by_this: false },
          { id: 'mem_2', title: 'Already gone', active: false, retired_by_this: false },
        ]),
      ),
    )
    expect(retired.map((item) => item.id)).toEqual(['mem_1', null])
  })

  it('treats only a changed statement as skipping the checks, and only while effects are on', () => {
    expect(skipsChecks(proposal(effects([])), 'Quotas follow the fiscal year.')).toBe(true)
    expect(skipsChecks(proposal(effects([])), ' Quotas follow  the calendar year. ')).toBe(false)
    expect(skipsChecks(proposal(null), 'Quotas follow the fiscal year.')).toBe(false)
  })
})
