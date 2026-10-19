import { describe, expect, it } from 'vitest'
import { entry, SECTION } from './fixtures'
import { brandInitial, orbitItems, placeKeys } from './LibraryOrbit'

const file = (id: string) => entry(id)

const skill = (id: string, installed: number, overrides = {}) =>
  entry(
    id,
    { usage: { installed } as never, stack_state: 'in_stack', ...overrides },
    { section: { ...SECTION, key: 'skill' } },
  )

const connection = (id: string, state: string) =>
  entry(
    id,
    { stack_state: 'in_stack', stack_locked: true },
    { section: { ...SECTION, key: 'mcp_source' }, connection: { scope: 'per_user', state } },
  )

describe('library orbit', () => {
  it('mixes kinds and shows the most used first', () => {
    const items = orbitItems([
      file('f1'),
      skill('rare', 1),
      skill('popular', 9),
      connection('ready', 'connected'),
    ])
    expect(items.map((i) => i.entry.id)).toEqual(['popular', 'ready', 'f1', 'rare'])
  })

  it('leaves out skills that are not added and required ones', () => {
    const items = orbitItems([
      skill('added', 1),
      skill('not-added', 5, { stack_state: 'available' }),
      skill('required', 9, { requirement: 'required' }),
    ])
    expect(items.map((i) => i.entry.id)).toEqual(['added'])
  })

  it('always keeps tools that wait for a sign-in, even past the limit', () => {
    const files = Array.from({ length: 6 }, (_, i) => file(`f${i}`))
    const items = orbitItems([...files, connection('a', 'sign_in_needed')], 3)
    expect(items).toHaveLength(3)
    expect(items.find((i) => i.entry.id === 'a')?.waiting).toBe(true)
  })

  it('keeps every tile on its ring when items change, and puts a new one in the widest gap', () => {
    const memory = new Map([
      ['a', { ring: 0, angle: 0 }],
      ['b', { ring: 1, angle: 1 }],
      ['c', { ring: 0, angle: Math.PI / 2 }],
    ])
    const out = placeKeys(['new', 'c', 'a', 'b'], memory)
    expect(out.get('a')).toEqual({ ring: 0, angle: 0 })
    expect(out.get('c')).toEqual({ ring: 0, angle: Math.PI / 2 })
    expect(out.get('new')?.ring).toBe(1)
    expect(out.get('new')?.angle).toBeCloseTo(1 + Math.PI)
  })

  it("shows a branded instance's initial when it has no mark of its own", () => {
    expect(brandInitial('  acme analyst')).toBe('A')
    expect(brandInitial('')).toBe('A')
  })
})
