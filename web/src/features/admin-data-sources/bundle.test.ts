import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { commitBundle, existingValue, planOf, seedByBucket, writeGrants } from './bundle'

const tables = [
  { id: 'orders', bucket: 'in.c-sales' },
  { id: 'refunds', bucket: 'in.c-sales' },
  { id: 'tickets', bucket: 'in.c-support_desk' },
]

describe('bundle', () => {
  it('splits by bucket, then creates each package once and adds its tables', async () => {
    const board = seedByBucket(tables, (n) => `t${n}`)
    expect(board.trays.map((t) => t.name)).toEqual(['Sales', 'Support Desk'])
    const plan = planOf(board.trays, board.tables, { ...board.assign, tickets: 'out' })
    const calls: string[] = []
    const client = {
      createPackage: vi.fn(async (name: string, slug: string) => {
        calls.push(`create ${name} ${slug}`)
        return 'p1'
      }),
      addTable: vi.fn(async (pkg: string, table: string) => calls.push(`add ${pkg} ${table}`)),
    }
    const committed = new Map<string, { id: string; name: string }>()
    const first = await commitBundle(client, plan, [], committed)
    expect(first.error).toBeNull()
    expect(first.bundled.leftOut).toBe(1)
    await commitBundle(client, plan, [], committed)
    expect(calls.filter((c) => c.startsWith('create'))).toEqual(['create Sales sales'])
    const late = await commitBundle(client, plan, [{ id: 'p1', name: 'Sales' }], new Map())
    expect(late.error).toContain('already exists')
  })

  it('retries a taken slug and stops at a package that cannot be created', async () => {
    const plan = planOf(
      [
        { key: 'a', name: 'Sales' },
        { key: 'b', name: 'Broken' },
      ],
      tables,
      { orders: 'tray:a', refunds: 'tray:b', tickets: existingValue('p9') },
    )
    const createPackage = vi
      .fn<(name: string, slug: string) => Promise<string>>()
      .mockRejectedValueOnce(new ApiError('slug_exists', 409))
      .mockResolvedValueOnce('p1')
      .mockRejectedValueOnce(new ApiError('boom', 500))
    const committed = new Map<string, { id: string; name: string }>()
    const result = await commitBundle(
      { createPackage, addTable: vi.fn(async () => ({})) },
      plan,
      [],
      committed,
    )
    expect(createPackage.mock.calls[1]?.[1]).toMatch(/^sales-\d+$/)
    expect(result.error).toContain('Broken')
    expect([...committed.keys()]).toEqual(['a'])
  })

  it('counts an existing grant as shared and reports the others', async () => {
    const grant = vi
      .fn<(pkg: string, group: string, requirement: string) => Promise<unknown>>()
      .mockRejectedValueOnce(new ApiError('exists', 409))
      .mockRejectedValueOnce(new ApiError('nope', 500))
    const failed = await writeGrants(
      { grant },
      [{ id: 'p1', name: 'Sales', tables: 1, failed: [] }],
      { p1: { g1: 'required', g2: 'available' } },
    )
    expect(failed).toEqual([{ pkg: 'p1', group: 'g2', error: 'nope' }])
  })
})
