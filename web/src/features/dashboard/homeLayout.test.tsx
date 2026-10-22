import { afterEach, describe, expect, it } from 'vitest'
import type { ConnectionSource } from '../my-connections/api'
import {
  DEFAULT_LAYOUT,
  customizeGroups,
  layoutKey,
  moved,
  readLayout,
  sectionWidth,
  reordered,
  sectionChosen,
  sectionOn,
  sectionOrder,
  todayOn,
  toggled,
  widened,
  writeLayout,
} from './homeLayout'
import { arrangeSpans } from '../../patterns'

const source = (over: Partial<ConnectionSource>) =>
  ({ id: 'x', name: 'X', offered: true, ...over }) as ConnectionSource

afterEach(() => localStorage.clear())

describe('home layout', () => {
  it('shows every section, agent runs and meetings by default', () => {
    expect(sectionOn(DEFAULT_LAYOUT, 'pickup')).toBe(true)
    expect(sectionOn(DEFAULT_LAYOUT, 'tasks')).toBe(true)
    expect(sectionChosen(DEFAULT_LAYOUT, 'tasks')).toBe(false)
    expect(todayOn(DEFAULT_LAYOUT, 'runs')).toBe(true)
    expect(todayOn(DEFAULT_LAYOUT, 'meeting')).toBe(true)
    const next = toggled(DEFAULT_LAYOUT, 'section:today', false)
    expect(sectionOn(next, 'today')).toBe(false)
  })

  it('carries an earlier Tasks choice in Today over to the Tasks section', () => {
    expect(sectionChosen({ ...DEFAULT_LAYOUT, today: { task: true } }, 'tasks')).toBe(true)
    expect(sectionOn({ ...DEFAULT_LAYOUT, today: { task: false } }, 'tasks')).toBe(false)
    const off = toggled({ ...DEFAULT_LAYOUT, today: { task: true } }, 'section:tasks', false)
    expect(sectionOn(off, 'tasks')).toBe(false)
  })

  it('keeps each person’s choices apart and falls back to defaults on bad data', () => {
    writeLayout('dana', toggled(DEFAULT_LAYOUT, 'section:numbers', false))
    expect(sectionOn(readLayout('dana'), 'numbers')).toBe(false)
    expect(sectionOn(readLayout('nora'), 'numbers')).toBe(true)
    localStorage.setItem(layoutKey('nora'), '{not json')
    expect(readLayout('nora')).toEqual(DEFAULT_LAYOUT)
    writeLayout('dana', DEFAULT_LAYOUT)
    expect(localStorage.getItem(layoutKey('dana'))).toBeNull()
  })

  it('offers the person’s other sources as coming, once each', () => {
    const groups = customizeGroups(DEFAULT_LAYOUT, [
      source({ id: 's1', catalog_slug: 'slack', display_name: 'Slack' }),
      source({ id: 's2', catalog_slug: 'slack', display_name: 'Slack' }),
      source({ id: 'k', catalog_slug: 'keboola' }),
    ])
    expect(groups[0]?.items.map((i) => i.label)).toEqual([
      'Your numbers',
      'Needs you',
      'Today',
      'Tasks',
      'New for you',
      'Recent artifacts',
    ])
    expect(groups[1]?.items.map((i) => [i.label, i.checked, !!i.disabled])).toEqual([
      ['Agent runs', true, false],
      ['Meetings · Google Calendar', true, false],
      ['Messages · Slack', false, true],
    ])
    expect(groups[1]?.items[2]?.description).toBe('Coming with Slack')
  })

  it('moves a section and keeps the order across visits', () => {
    expect(sectionOrder(DEFAULT_LAYOUT)).toEqual([
      'numbers',
      'needs',
      'today',
      'tasks',
      'new',
      'pickup',
    ])
    const next = moved(DEFAULT_LAYOUT, 'section:pickup', 0)
    const order = ['pickup', 'numbers', 'needs', 'today', 'tasks', 'new']
    expect(sectionOrder(next)).toEqual(order)
    writeLayout('u1', next)
    expect(sectionOrder(readLayout('u1'))).toEqual(order)
  })

  it('puts Tasks right after Today for someone who saved an order before it existed', () => {
    const saved = { ...DEFAULT_LAYOUT, order: ['pickup', 'today', 'numbers', 'needs', 'new'] }
    expect(sectionOrder(saved as typeof DEFAULT_LAYOUT)).toEqual([
      'pickup',
      'today',
      'tasks',
      'numbers',
      'needs',
      'new',
    ])
  })

  it('pairs neighbouring half-width sections and gives a lone one the full row', () => {
    const widths = (layout: typeof DEFAULT_LAYOUT, keys = sectionOrder(layout)) =>
      keys.map((key) => sectionWidth(layout, key))
    const order = sectionOrder(moved(DEFAULT_LAYOUT, 'section:new', 1))
    expect(order).toEqual(['numbers', 'new', 'needs', 'today', 'tasks', 'pickup'])
    expect(arrangeSpans(widths(DEFAULT_LAYOUT, order), false)).toEqual([
      'full',
      'half',
      'half',
      'half',
      'half',
      'full',
    ])
    expect(arrangeSpans(widths(DEFAULT_LAYOUT, ['numbers', 'needs', 'pickup']), false)).toEqual([
      'full',
      'full',
      'full',
    ])
    expect(arrangeSpans(widths(DEFAULT_LAYOUT, ['numbers', 'needs', 'pickup']), true)).toEqual([
      'full',
      'alone',
      'full',
    ])
  })

  it('keeps a width per section and drops it again at the default', () => {
    const half = widened(DEFAULT_LAYOUT, 'pickup', 'half')
    expect(sectionWidth(half, 'pickup')).toBe('half')
    writeLayout('dana', half)
    expect(readLayout('dana').widths).toEqual({ pickup: 'half' })
    const back = widened(half, 'pickup', 'full')
    expect(back.widths).toBeUndefined()
    writeLayout('dana', back)
    expect(localStorage.getItem(layoutKey('dana'))).toBeNull()
    localStorage.setItem(
      layoutKey('nora'),
      JSON.stringify({ sections: {}, today: {}, widths: { needs: 'wide' } }),
    )
    expect(readLayout('nora').widths).toBeUndefined()
    localStorage.setItem(
      layoutKey('nora'),
      JSON.stringify({ sections: { numbers: false }, today: {} }),
    )
    expect(readLayout('nora')).toEqual({ sections: { numbers: false }, today: {} })
  })

  it('reorders the shown sections and leaves hidden ones in their place', () => {
    const layout = toggled(DEFAULT_LAYOUT, 'section:today', false)
    const next = reordered(layout, ['numbers', 'pickup', 'needs', 'tasks', 'new'])
    expect(sectionOrder(next)).toEqual(['numbers', 'pickup', 'today', 'needs', 'tasks', 'new'])
  })
})
