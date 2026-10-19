import { describe, expect, it } from 'vitest'
import baseline from './index-exceptions-baseline.json'
import bespoke from './bespoke.json'

const RULES =
  'Every list page is an IndexPage (D45 in .claude/rules/frontend-decisions.md). bespoke.json may only shrink.'

describe('bespoke route exceptions', () => {
  it('lets no new route opt out of the archetypes', () => {
    const added = Object.keys(bespoke.routes).filter((rel) => !baseline.routes.includes(rel))
    expect(added, `New pages use IndexPage, DetailPage or FormPage instead. ${RULES}`).toEqual([])
  })

  it('only shrinks the baseline: a route that migrated leaves it', () => {
    const stale = baseline.routes.filter((rel) => !(rel in bespoke.routes))
    expect(stale, `Remove these from index-exceptions-baseline.json. ${RULES}`).toEqual([])
  })
})
