import { describe, expect, it } from 'vitest'
import { storeSavedCopy } from './uploadCopy'
import { storeHomeLabel } from './useStoreHome'

const switches = (plugins_destination: boolean, named_browse_destinations: boolean) => ({
  switches: { plugins_destination, named_browse_destinations, agents_inbox_next: false },
})

describe('store upload copy', () => {
  it('names the destination the sidebar shows', () => {
    for (const [plugins, named, rail] of [
      [true, false, 'Plugins'],
      [true, true, 'Marketplace'],
      [false, false, 'Library'],
    ] as const) {
      const label = storeHomeLabel(switches(plugins, named))
      expect(label).toBe(rail)
      expect(storeSavedCopy({ share: false, stack: 'failed' }, label)).toContain(rail)
    }
  })
})

describe('store upload copy wording', () => {
  it('never uses the retired Stack word', () => {
    for (const stack of ['added', 'pending', 'failed'] as const) {
      expect(storeSavedCopy({ share: true, stack }, 'Library')).not.toMatch(/stack/i)
    }
  })
})
