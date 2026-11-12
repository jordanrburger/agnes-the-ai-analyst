import { describe, expect, it } from 'vitest'
import { slashEmptyText, slashItems } from './slashCommands'

describe('slashItems', () => {
  it('lists skills before commands with their source', () => {
    const items = slashItems({
      skills: [{ name: 'deck', description: 'Make a deck', source: 'bundled' }],
      commands: [{ name: 'sync', source: 'marketplace' }],
    })
    expect(items.map((i) => [i.name, i.source, i.description])).toEqual([
      ['deck', 'bundled', 'Make a deck'],
      ['sync', 'marketplace', ''],
    ])
  })
})

describe('slashEmptyText', () => {
  it('names the typed command when something is available', () => {
    expect(slashEmptyText(3, '/zzz')).toContain('/zzz')
  })

  it('says nothing is available when the list is empty or nothing is typed', () => {
    const nothing = slashEmptyText(0, '/zzz')
    expect(nothing).not.toContain('/zzz')
    expect(slashEmptyText(3, '/')).toBe(nothing)
  })
})
