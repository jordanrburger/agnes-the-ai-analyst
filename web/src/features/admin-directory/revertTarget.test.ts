import { describe, expect, it } from 'vitest'
import type { ImportHistoryItem } from './api'
import { laterApplied } from './revertTarget'

const item = (status: ImportHistoryItem['status'], noChange = false) =>
  ({ status, summary: { no_change: noChange } }) as ImportHistoryItem

describe('laterApplied', () => {
  it('counts the applied imports before it and leaves out the ones that changed nothing', () => {
    const items = [item('applied'), item('applied', true), item('reverted'), item('applied')]
    expect(laterApplied(items, 3)).toBe(1)
  })
})
