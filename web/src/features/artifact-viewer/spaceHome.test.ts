import { describe, expect, it } from 'vitest'
import { mergeIndex } from './spaceHome'

const page = (
  groups: { label: string | null; items: { id: string; title: string; cover_source?: string }[] }[],
) =>
  ({
    artifact_id: 'home',
    title: 'Handbook',
    home_mode: 'index',
    index_layout: 'cards',
    revision: 1,
    partial: false,
    next_offset: null,
    groups: groups.map((g) => ({
      label: g.label,
      items: g.items.map((i) => ({
        cover_source: 'generated',
        ...i,
        cover_url: '/p/x/cover.png',
        url: '/p/x',
      })),
    })),
  }) as never

describe('mergeIndex', () => {
  it('joins pages into one list per group, once per document, ungrouped as Other documents', () => {
    const groups = mergeIndex(
      [
        page([
          { label: 'Policies', items: [{ id: 'a', title: 'Expenses' }] },
          { label: null, items: [{ id: 'b', title: 'Loose' }] },
        ]),
        page([
          {
            label: 'Policies',
            items: [
              { id: 'c', title: 'Travel' },
              { id: 'a', title: 'Expenses' },
            ],
          },
        ]),
      ],
      'home',
      [],
    )
    expect(groups.map((g) => [g.label, g.items.map((i) => i.id)])).toEqual([
      ['Policies', ['a', 'c']],
      ['Other documents', ['b']],
    ])
  })

  it('opens documents inside the space and uses a real cover only', () => {
    const [group] = mergeIndex(
      [
        page([
          {
            label: 'P',
            items: [
              { id: 'a', title: 'A', cover_source: 'extracted' },
              { id: 'b', title: 'B' },
            ],
          },
        ]),
      ],
      'home',
      ['root'],
    )
    expect(group?.items[1]?.cover).toBeNull()
    expect(group?.items[0]?.href).toBe('/artifacts/a?space=home&space_path=root%2Chome')
    expect(group?.items[0]?.cover).toBe('/api/artifacts/a/cover?w=480')
  })

  it('links plainly while the path is still being checked', () => {
    const [group] = mergeIndex(
      [page([{ label: 'P', items: [{ id: 'a', title: 'A' }] }])],
      'home',
      null,
    )
    expect(group?.items[0]?.href).toBe('/artifacts/a')
  })

  it('keeps documents the reader cannot open, titled only, with Request access when they may ask', () => {
    const [group] = mergeIndex(
      [
        page([
          {
            label: null,
            items: [
              {
                id: 'l1',
                title: 'Board pack',
                locked: true,
                request_access_url: 'https://agnes.example.com/artifacts-access?share=s1',
              } as never,
              { id: 'l2', title: 'Payroll', locked: true } as never,
            ],
          },
        ]),
      ],
      null,
      null,
    )
    const [asked, closed] = group!.items
    expect(asked).toMatchObject({
      locked: true,
      href: 'https://agnes.example.com/artifacts-access?share=s1',
      meta: 'Request access',
    })
    expect(asked!.cover).toBeUndefined()
    expect(closed).toMatchObject({ locked: true, href: '' })
    expect(closed!.meta).toBeUndefined()
  })
})
