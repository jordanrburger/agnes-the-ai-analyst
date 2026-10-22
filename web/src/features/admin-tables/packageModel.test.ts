import { describe, expect, it } from 'vitest'
import { packageSlug, planBuckets } from './packageModel'
import type { RegistryRow } from './types'

const row = (id: string, bucket: string | null) => ({ id, bucket }) as RegistryRow

describe('package model', () => {
  it('slugs a name the way the package builder does', () => {
    expect(packageSlug('  Sales & Ops: Q1! ')).toBe('sales-ops-q1')
    expect(packageSlug('---')).toBe('')
  })

  it('plans one package per bucket, skipping internal buckets and marking taken slugs', () => {
    const plan = planBuckets(
      [
        row('a', 'in.c-sales'),
        row('b', 'in.c-sales'),
        row('c', 'agnes_internal'),
        row('d', ' '),
        row('e', 'Ops'),
      ],
      new Set(['ops']),
    )
    expect(plan).toEqual([
      { bucket: 'Ops', slug: 'ops', tableIds: ['e'], slugExists: true },
      { bucket: 'in.c-sales', slug: 'in-c-sales', tableIds: ['a', 'b'], slugExists: false },
    ])
  })
})
