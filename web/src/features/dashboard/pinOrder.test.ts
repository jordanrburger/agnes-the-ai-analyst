import { describe, expect, it } from 'vitest'
import type { HomePinList } from './api'
import { inOrder, pinOrderToRestore } from './Tiles'

describe('pin order while moving', () => {
  it('puts the pins in the new order at once', () => {
    const pin = (id: string, position: number) => ({ id, position }) as HomePinList['pins'][number]
    const list = { pins: [pin('a', 0), pin('b', 1), pin('c', 2)], limit: 8 } as HomePinList
    const next = inOrder(list, ['c', 'a', 'b'])
    expect(next.pins.map((p) => [p.id, p.position])).toEqual([
      ['c', 0],
      ['a', 1],
      ['b', 2],
    ])
  })

  it('puts back the order from before Customize, keeping numbers added since at the end', () => {
    expect(pinOrderToRestore(['a', 'b', 'c'], ['c', 'a', 'b'])).toEqual(['a', 'b', 'c'])
    expect(pinOrderToRestore(['a', 'b', 'c'], ['b', 'd', 'a'])).toEqual(['a', 'b', 'd'])
    expect(pinOrderToRestore(['a', 'b'], ['a', 'b'])).toBeNull()
  })
})
