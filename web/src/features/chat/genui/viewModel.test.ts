import { describe, expect, it } from 'vitest'
import { parseView, type View } from './schema'
import {
  ALL,
  activeFilters,
  describeView,
  fillPrompt,
  filterRows,
  scheduleDefault,
} from './viewModel'

const NOW = new Date(2026, 10, 24, 9)

const viewOf = (blocks: unknown[]): View => {
  const parsed = parseView(JSON.stringify({ title: 'Plan', blocks }))
  if (!parsed) throw new Error('invalid view')
  return parsed.view
}

const plan = viewOf([
  {
    type: 'checklist',
    id: 'todo',
    title: 'Before Thursday',
    items: [
      { id: 'a', label: 'Pull numbers', done: true },
      { id: 'b', label: 'Draft update' },
      { id: 'c', label: 'Send update' },
    ],
  },
  {
    type: 'compare',
    id: 'host',
    options: [
      { id: 'x', name: 'Artifact' },
      { id: 'y', name: 'Data app' },
    ],
  },
  {
    type: 'schedule',
    id: 'day',
    days: [
      { date: '2026-11-23', items: [] },
      { date: '2026-11-24', items: [{ title: 'Call' }] },
    ],
  },
  {
    type: 'control',
    id: 'region',
    label: 'Region',
    kind: 'segmented',
    field: 'region',
    options: [
      { label: 'All', value: null },
      { label: 'CZ', value: 'CZ' },
    ],
  },
])

describe('describeView', () => {
  it('says nothing while the view is as Agnes drew it', () => {
    expect(describeView(plan, {}, NOW)).toBe('')
    expect(describeView(plan, { todo: ['a'] }, NOW)).toBe('')
  })

  it('names what the person changed, in plain words', () => {
    const text = describeView(
      plan,
      { todo: ['a', 'b'], host: 'y', region: '"CZ"', day: '2026-11-23' },
      NOW,
    )
    expect(text).toContain('“Before Thursday”: ticked 2 of 3 (“Pull numbers”, “Draft update”)')
    expect(text).toContain('picked “Data app”')
    expect(text).toContain('Region: CZ')
    expect(text).not.toMatch(/Mon/)
  })
})

describe('fillPrompt', () => {
  it('fills placeholders with the readable current value', () => {
    expect(fillPrompt('Plan {todo} on {day}', plan, { todo: ['b'] }, {}, NOW)).toBe(
      'Plan “Draft update” on {day}',
    )
    expect(fillPrompt('Use {choice} in {region}', plan, {}, { choice: 'Data app' }, NOW)).toBe(
      'Use Data app in All',
    )
  })

  it('leaves unknown placeholders alone', () => {
    expect(fillPrompt('Keep {nope}', plan, {}, {}, NOW)).toBe('Keep {nope}')
  })
})

describe('filters', () => {
  const rows = [
    { region: 'CZ', revenue: 1 },
    { region: 'DE', revenue: 2 },
  ]
  const keys = new Set(['region', 'revenue'])

  it('treats the null option as all rows', () => {
    expect(activeFilters(plan, {}, undefined, keys)).toEqual([])
    expect(activeFilters(plan, { region: ALL }, undefined, keys)).toEqual([])
  })

  it('filters rows by the picked option', () => {
    const active = activeFilters(plan, { region: '"CZ"' }, undefined, keys)
    expect(filterRows(rows, (row) => row, active)).toEqual([{ region: 'CZ', revenue: 1 }])
  })

  it('does not filter a block that has no such field unless bound', () => {
    expect(activeFilters(plan, { region: '"CZ"' }, undefined, new Set(['month']))).toEqual([])
    expect(activeFilters(plan, { region: '"CZ"' }, ['region'], new Set(['month']))).toHaveLength(1)
  })
})

describe('scheduleDefault', () => {
  it('opens on today when the plan includes it, else the first day', () => {
    const [, , schedule] = plan.blocks
    if (schedule?.type !== 'schedule') throw new Error('no schedule')
    expect(scheduleDefault(schedule, NOW)).toBe('2026-11-24')
    expect(scheduleDefault(schedule, new Date(2026, 0, 1))).toBe('2026-11-23')
  })
})
