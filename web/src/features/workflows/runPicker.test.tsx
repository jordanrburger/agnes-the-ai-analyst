import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { OverflowMenu } from '../../patterns'
import { runMenu, stopTitle, runName, momentWhen } from './RunStrip'
import { RUN_LIVE } from './testing/fixtures'
import type { WorkflowRun } from './types'
import { rememberRun, runToShow } from './runPick'

const NOW = new Date('2026-12-01T12:00:00')

function runAt(id: string, hour: number, extra: Partial<WorkflowRun> = {}): WorkflowRun {
  return {
    id,
    mode: 'test',
    state: 'succeeded',
    created_at: `2026-11-${String(hour).padStart(2, '0')}T09:00:00`,
    started_at: `2026-11-${String(hour).padStart(2, '0')}T09:00:00`,
    definition_version: 1,
    ...extra,
  } as WorkflowRun
}

const runStarted = (id: string, startedAt: string, mode = 'live'): WorkflowRun =>
  ({
    id,
    mode,
    state: 'succeeded',
    started_at: startedAt,
    created_at: startedAt,
    definition_version: 1,
  }) as unknown as WorkflowRun

const runNumbered = (index: number): WorkflowRun =>
  ({
    id: `wfr_${index}`,
    mode: 'live',
    state: 'succeeded',
    started_at: `2026-12-01T${String(index).padStart(2, '0')}:00:00Z`,
    created_at: `2026-12-01T${String(index).padStart(2, '0')}:00:00Z`,
    definition_version: 1,
  }) as unknown as WorkflowRun

describe('the run picker', () => {
  it('keeps the shown run and every waiting run, then fills up to ten', () => {
    const runs = Array.from({ length: 14 }, (_, i) => runAt(`r${i}`, i + 1))
    const items = runMenu(
      {
        runs,
        runHref: (id) => `?run=${id}`,
        allRunsHref: '?all=1',
        waiting: new Set(['r1']),
      },
      'r0',
      NOW,
    )
    const labels = items.map((item) => item.label)
    expect(items.length).toBe(10 + 1)
    expect(labels.some((label) => label.includes('shown now'))).toBe(true)
    expect(labels.some((label) => label.includes('Needs you'))).toBe(true)
    expect(labels.at(-1)).toBe('All runs')
  })
})

describe('the stop dialog title', () => {
  it('is in sentence case and adds the short id only for twins', () => {
    const one = runAt('wfr_aaaaaa11', 3)
    expect(stopTitle(one, NOW, [one])).toMatch(/^Stop the test run of .+\?$/)
    const twin = runAt('wfr_bbbbbb22', 3)
    expect(stopTitle(one, NOW, [one, twin])).toContain('(aaaaaa)')
  })
})

describe('run picker memory', () => {
  it('shows the run you looked at last before the one that waits', () => {
    const runs = [
      { id: 'w', state: 'waiting_for_approval', mode: 'live', created_at: '2026-12-01T10:00:00Z' },
      { id: 'seen', state: 'succeeded', mode: 'live', created_at: '2026-12-01T09:00:00Z' },
    ] as never
    expect(runToShow('wf-r7', runs, 'w')).toBe('w')
    rememberRun('wf-r7', 'seen')
    expect(runToShow('wf-r7', runs, 'w')).toBe('seen')
  })
})

describe('the run picker', () => {
  const now = new Date('2026-12-02T10:00:00Z')

  it('names a run older than a week by its date', () => {
    const old = runStarted('wfr_a', '2026-11-24T12:41:00Z')
    const fresh = runStarted('wfr_b', '2026-12-01T12:41:00Z')
    expect(runName(old, now)).not.toMatch(/Tue/)
    expect(runName(fresh, now)).toMatch(/Tue/)
  })

  it('keeps All runs as the last entry, apart from the runs', () => {
    const items = runMenu(
      {
        runs: [runStarted('wfr_a', '2026-12-01T12:41:00Z')],
        runHref: (id) => `/r/${id}`,
        allRunsHref: '/all',
      },
      'wfr_a',
      now,
    )
    expect(items[items.length - 1]?.label).toBe('All runs')
  })
})

describe('the run picker with many runs', () => {
  it('keeps All runs in the footer, outside the scrolling list, and caps the list inside the menu', async () => {
    const items = runMenu(
      {
        runs: Array.from({ length: 12 }, (_, index) => runNumbered(index + 1)),
        runHref: (id) => `/r/${id}`,
        allRunsHref: '/all',
      },
      'wfr_1',
      new Date('2026-12-02T10:00:00Z'),
    )
    render(
      <OverflowMenu
        label="Show another run"
        items={items.slice(0, -1)}
        footer={{ label: 'All runs', href: '/all' }}
        open
      />,
    )
    const menu = await screen.findByRole('menu')
    const list = menu.querySelector<HTMLElement>('[data-menu-list]')
    expect(list).not.toBeNull()
    expect(list?.querySelectorAll('[role="menuitem"]').length).toBeGreaterThanOrEqual(10)
    const all = screen.getByRole('menuitem', { name: 'All runs' })
    expect(menu.contains(all)).toBe(true)
    expect(list?.contains(all)).toBe(false)
    expect(list?.style.overflowY).toBe('auto')
    expect(list?.style.maxHeight).toContain('24rem')
    expect(list?.style.maxHeight).toContain('4.5rem')
    expect(menu.style.overflow).toBe('hidden')
  })
})

describe('dates in handoffs and the picker', () => {
  const now = new Date('2026-12-02T10:00:00Z')

  it('names a day six or more days back by its date, never by a weekday that reads as today', () => {
    expect(momentWhen('2026-11-25T18:47:00Z', now)).not.toMatch(/Wed/)
    expect(momentWhen('2026-11-23T11:06:00Z', now)).not.toMatch(/Mon/)
    expect(momentWhen('2026-12-01T11:06:00Z', now)).toMatch(/Tue/)
  })
})

describe('the run picker', () => {
  const run = (id: string, at: string) =>
    ({
      id,
      mode: 'live',
      state: 'succeeded',
      created_at: at,
      started_at: at,
      definition_version: 1,
    }) as never
  const runs = Array.from({ length: 12 }, (_, i) =>
    run(`new${i}`, `2026-11-${String(30 - i).padStart(2, '0')}T10:00:00Z`),
  )
  const picker = { runs, runHref: (id: string) => `/r/${id}`, allRunsHref: '/all' }

  it('lists the shown run as shown now even when it came from an older page', () => {
    const older = run('old', '2026-01-01T10:00:00Z')
    const items = runMenu(picker, 'old', new Date('2026-12-01T10:00:00Z'), older)
    expect(items.some((item) => /shown now/.test(item.label))).toBe(true)
  })
})

describe('run picker', () => {
  it('pins runs that need you above the newest and fills up to ten', () => {
    const runs = Array.from({ length: 14 }, (_, index) => {
      const at = `2026-12-01T10:${String(10 + index).padStart(2, '0')}:00Z`
      return { ...RUN_LIVE, id: `r${index}`, created_at: at, started_at: at }
    }) as unknown as WorkflowRun[]
    const items = runMenu(
      { runs, runHref: (id) => `/r/${id}`, allRunsHref: '/all', waiting: new Set(['r0']) },
      'r1',
      new Date('2026-12-02T00:00:00Z'),
    )
    const hrefs = items.map((item) => ('href' in item ? item.href : ''))
    expect(hrefs[0]).toBe('/r/r0')
    expect(hrefs).toContain('/r/r1')
    expect(hrefs.length).toBe(11)
  })
})
