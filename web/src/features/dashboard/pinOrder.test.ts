import { describe, expect, it } from 'vitest'
import type { HomePinList } from './api'
import { inOrder } from './Tiles'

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
})
