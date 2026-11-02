import { describe, expect, it } from 'vitest'
import { storeSavedCopy } from './uploadCopy'

describe('store upload copy', () => {
  it('names Plugins as the destination when the Plugins destination is on', () => {
    expect(storeSavedCopy({ share: false, stack: 'failed' }, true)).toBe(
      'Saved to your Plugins, private to you. Could not add it to your stack — do it from Plugins.',
    )
    expect(storeSavedCopy({ share: true, stack: 'skipped' }, false)).toBe(
      "Submitted to the Store for review. It's in your Library now.",
    )
  })
})
