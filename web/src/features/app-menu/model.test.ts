import { describe, expect, it } from 'vitest'
import { itemIsActive, moveItem, pinsBesideSections, sectionOf } from './model'
import type { AppMenuSection } from './types'

const financial: AppMenuSection = {
  app_slug: 'finance',
  app_name: 'Finance app',
  label: 'Financial',
  items: [
    {
      tab_id: 'income-statement',
      label: 'Income statement',
      path: '/app/financials?lens=income',
      href: '/apps/view/finance?tab=income-statement',
    },
    {
      tab_id: 'cash-flow',
      label: 'Cash flow',
      path: '/app/cash',
      href: '/apps/view/finance?tab=cash-flow',
    },
  ],
}
const [income, cash] = financial.items as [AppMenuSection['items'][0], AppMenuSection['items'][0]]

describe('itemIsActive', () => {
  it('marks the page the app view shows, and only in that app', () => {
    expect(itemIsActive(financial, income, '/apps/view/finance', '?tab=income-statement')).toBe(
      true,
    )
    expect(itemIsActive(financial, cash, '/apps/view/finance', '?tab=income-statement')).toBe(false)
    expect(itemIsActive(financial, income, '/apps/view/other', '?tab=income-statement')).toBe(false)
    expect(
      itemIsActive(financial, income, '/apps/view/finance', '?tab=income-statement&chat=1'),
    ).toBe(true)
  })
})

describe('itemIsActive with a duplicate page', () => {
  it('marks the item whose screen the duplicate opens', () => {
    const withAlias = { ...income, aliases: ['financials'] }
    expect(itemIsActive(financial, withAlias, '/apps/view/finance', '?tab=financials')).toBe(true)
    expect(itemIsActive(financial, cash, '/apps/view/finance', '?tab=financials')).toBe(false)
  })
})

describe('sectionOf', () => {
  it('finds the section of one app', () => {
    expect(sectionOf([financial], 'finance')?.label).toBe('Financial')
    expect(sectionOf([financial], 'other')).toBeNull()
    expect(sectionOf(undefined, 'finance')).toBeNull()
  })
})

describe('moveItem', () => {
  it('moves one entry without touching the original', () => {
    const list = ['a', 'b', 'c']
    expect(moveItem(list, 0, 2)).toEqual(['b', 'c', 'a'])
    expect(list).toEqual(['a', 'b', 'c'])
  })
})

describe('pinsBesideSections', () => {
  const pin = (id: string, kind: 'app' | 'app_tab', slug: string, tab: string | null) => ({
    id,
    kind,
    app_slug: slug,
    app_name: 'Finance app',
    tab_id: tab,
    tab_label: tab,
    href: `/apps/view/${slug}${tab ? `?tab=${tab}` : ''}`,
  })
  it('drops pins of pages a section already lists and keeps the rest', () => {
    const pins = [
      pin('1', 'app_tab', 'finance', 'income-statement'),
      pin('2', 'app_tab', 'finance', 'signals'),
      pin('3', 'app', 'finance', null),
      pin('4', 'app_tab', 'other', 'income-statement'),
    ]
    expect(pinsBesideSections(pins, [financial]).map((p) => p.id)).toEqual(['2', '3', '4'])
    expect(pinsBesideSections(pins, []).map((p) => p.id)).toEqual(['1', '2', '3', '4'])
  })

  it('also drops pins of pages a section item covers, and brings them back without it', () => {
    const covering = { ...financial, covers: ['financials'] }
    const pins = [
      pin('1', 'app_tab', 'finance', 'financials'),
      pin('2', 'app_tab', 'finance', 'signals'),
    ]
    expect(pinsBesideSections(pins, [covering]).map((p) => p.id)).toEqual(['2'])
    expect(pinsBesideSections(pins, []).map((p) => p.id)).toEqual(['1', '2'])
  })
})
