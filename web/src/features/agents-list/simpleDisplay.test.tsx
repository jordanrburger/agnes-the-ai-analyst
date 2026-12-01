import { beforeEach, describe, expect, it } from 'vitest'
import type { AgentIndexRow } from './model'
import { simpleListOrder } from './activity'
import {
  DEFAULT_SIMPLE_DISPLAY,
  readSimpleDisplay,
  rememberSimpleDisplay,
  shownFields,
  simpleDisplayChanged,
  simpleDisplaySearch,
  withShownFields,
} from './simpleDisplay'

const agent = (id: string, name: string, isDefault = false) =>
  ({ id, name, is_default: isDefault }) as AgentIndexRow

describe('simple list display', () => {
  beforeEach(() => window.localStorage.clear())

  it('uses the last display this browser chose when the address names none', () => {
    rememberSimpleDisplay({ order: 'name', topics: true, done: true, preview: false })
    expect(readSimpleDisplay({})).toEqual({
      order: 'name',
      topics: true,
      done: true,
      preview: false,
    })
  })

  it('lets the address win over the remembered display', () => {
    rememberSimpleDisplay({ order: 'name', topics: true, done: true, preview: false })
    expect(readSimpleDisplay({ preview: 'hide' })).toEqual({
      order: 'activity',
      topics: true,
      done: false,
      preview: false,
    })
  })

  it('shows topics and the preview, hides done topics and orders by activity by default', () => {
    expect(readSimpleDisplay({})).toEqual({
      order: 'activity',
      topics: true,
      done: false,
      preview: true,
    })
    expect(simpleDisplayChanged(DEFAULT_SIMPLE_DISPLAY)).toBe(false)
  })

  it('keeps the address clean for the default and names every change', () => {
    expect(simpleDisplaySearch(DEFAULT_SIMPLE_DISPLAY)).toEqual({
      order: undefined,
      topics: undefined,
      done: undefined,
      preview: undefined,
    })
    const changed = { order: 'name', topics: true, done: true, preview: false } as const
    const search = simpleDisplaySearch(changed)
    expect(search).toEqual({ order: 'name', topics: undefined, done: 'show', preview: 'hide' })
    expect(readSimpleDisplay(search)).toEqual(changed)
    expect(simpleDisplayChanged(changed)).toBe(true)
  })

  it('ignores an order value the classic list uses', () => {
    expect(readSimpleDisplay({ order: 'status' }).order).toBe('activity')
  })

  it('maps the Show checkboxes both ways', () => {
    expect(shownFields(DEFAULT_SIMPLE_DISPLAY)).toEqual(['topics', 'preview'])
    expect(withShownFields(DEFAULT_SIMPLE_DISPLAY, ['topics', 'done'])).toEqual({
      order: 'activity',
      topics: true,
      done: true,
      preview: false,
    })
  })

  it('shows done topics only while topics are shown', () => {
    expect(withShownFields(DEFAULT_SIMPLE_DISPLAY, ['done']).done).toBe(false)
    expect(readSimpleDisplay({ topics: 'hide', done: 'show' }).done).toBe(false)
  })

  it('orders by name with the default agent kept first', () => {
    const agnes = agent('a0', 'Agnes', true)
    const rows = [agent('a1', 'Zed'), agent('a2', 'alpha')]
    const activity = new Map([['a1', '2026-12-01T10:00:00Z']])
    expect(simpleListOrder(agnes, rows, activity, 'Agnes').map((a) => a.id)).toEqual([
      'a0',
      'a1',
      'a2',
    ])
    expect(simpleListOrder(agnes, rows, activity, 'Agnes', 'name').map((a) => a.id)).toEqual([
      'a0',
      'a2',
      'a1',
    ])
  })
})
