import { afterEach, describe, expect, it } from 'vitest'
import type { ConnectionSource } from '../my-connections/api'
import {
  DEFAULT_LAYOUT,
  customizeGroups,
  layoutKey,
  moved,
  readLayout,
  rowsOf,
  sectionChosen,
  sectionOn,
  sectionOrder,
  todayOn,
  toggled,
  writeLayout,
} from './homeLayout'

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
    const order = sectionOrder(moved(DEFAULT_LAYOUT, 'section:new', 1))
    const rows = rowsOf(order, { numbers: 'N', needs: 'A', today: 'T', new: 'F', pickup: 'P' })
    expect(rows.map((row) => (row.kind === 'pair' ? row.keys.join('+') : row.key))).toEqual([
      'numbers',
      'new+needs',
      'today',
      'pickup',
    ])
    const all = rowsOf(sectionOrder(DEFAULT_LAYOUT), {
      numbers: 'N',
      needs: 'A',
      today: 'T',
      tasks: 'K',
      new: 'F',
      pickup: 'P',
    })
    expect(all.map((row) => (row.kind === 'pair' ? row.keys.join('+') : row.key))).toEqual([
      'numbers',
      'needs+today',
      'tasks+new',
      'pickup',
    ])
    const hidden = rowsOf(sectionOrder(DEFAULT_LAYOUT), { needs: 'A', today: null, new: 'F' })
    expect(hidden.map((row) => (row.kind === 'pair' ? row.keys.join('+') : row.key))).toEqual([
      'needs+new',
    ])
  })
})
