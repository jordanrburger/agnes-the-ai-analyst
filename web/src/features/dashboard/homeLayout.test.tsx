import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ConnectionSource } from '../my-connections/api'
import {
  DEFAULT_LAYOUT,
  LAYOUT_PRESETS,
  presetOf,
  withPreset,
  layoutKey,
  readLayout,
  readSync,
  reconcileLayout,
  useHomeLayout,
  writeSync,
  LAYOUT_SAVE_DELAY_MS,
  RETRY_DELAYS_MS,
  mergeLayout,
  type RemoteLayoutStore,
  type SavedLayout,
  sectionWidth,
  todaySources,
  reordered,
  sectionChosen,
  sectionOn,
  sectionOrder,
  todayOn,
  toggled,
  widened,
  writeLayout,
} from './homeLayout'
import { arrangeSpans } from '../../patterns/LandingArrange'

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

  it.each([
    {
      id: 'Tasks on in Today',
      saved: { ...DEFAULT_LAYOUT, today: { task: true } },
      expected: [true, true, ['numbers', 'needs', 'today', 'tasks', 'new', 'pickup']],
    },
    {
      id: 'Tasks off in Today',
      saved: { ...DEFAULT_LAYOUT, today: { task: false } },
      expected: [false, false, ['numbers', 'needs', 'today', 'tasks', 'new', 'pickup']],
    },
    {
      id: 'carried-over Tasks turned off',
      saved: toggled({ ...DEFAULT_LAYOUT, today: { task: true } }, 'section:tasks', false),
      expected: [false, false, ['numbers', 'needs', 'today', 'tasks', 'new', 'pickup']],
    },
    {
      id: 'order saved before Tasks existed',
      saved: { ...DEFAULT_LAYOUT, order: ['pickup', 'today', 'numbers', 'needs', 'new'] },
      expected: [false, true, ['pickup', 'today', 'tasks', 'numbers', 'needs', 'new']],
    },
  ])('migrates a layout saved before the Tasks section: $id', ({ saved, expected }) => {
    const layout = saved as typeof DEFAULT_LAYOUT
    expect([
      sectionChosen(layout, 'tasks'),
      sectionOn(layout, 'tasks'),
      sectionOrder(layout),
    ]).toEqual(expected)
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

  it('offers the person’s other sources in Today as coming, once each', () => {
    const items = todaySources(DEFAULT_LAYOUT, [
      source({ id: 's1', catalog_slug: 'slack', display_name: 'Slack' }),
      source({ id: 's2', catalog_slug: 'slack', display_name: 'Slack' }),
      source({ id: 'k', catalog_slug: 'keboola' }),
    ])
    expect(items.map((i) => [i.label, i.checked, !!i.disabled])).toEqual([
      ['Agent runs', true, false],
      ['Meetings · Google Calendar', true, false],
      ['Messages · Slack', false, true],
    ])
    expect(items[2]?.description).toBe('Coming with Slack')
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
    const order = ['pickup', 'numbers', 'needs', 'today', 'tasks', 'new'] as const
    const next = reordered(DEFAULT_LAYOUT, [...order])
    expect(sectionOrder(next)).toEqual(order)
    writeLayout('u1', next)
    expect(sectionOrder(readLayout('u1'))).toEqual(order)
  })

  it('pairs neighbouring half-width sections and marks a lone one, which fills its row', () => {
    const widths = (layout: typeof DEFAULT_LAYOUT, keys = sectionOrder(layout)) =>
      keys.map((key) => sectionWidth(layout, key))
    const order = sectionOrder(
      reordered(DEFAULT_LAYOUT, ['numbers', 'new', 'needs', 'today', 'tasks', 'pickup']),
    )
    expect(order).toEqual(['numbers', 'new', 'needs', 'today', 'tasks', 'pickup'])
    expect(arrangeSpans(widths(DEFAULT_LAYOUT, order))).toEqual([
      'full',
      'half',
      'half',
      'half',
      'half',
      'full',
    ])
    expect(arrangeSpans(widths(DEFAULT_LAYOUT, ['numbers', 'needs', 'pickup']))).toEqual([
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

const moved = reordered(DEFAULT_LAYOUT, ['pickup', 'numbers', 'needs', 'today', 'tasks', 'new'])
const hidden = toggled(DEFAULT_LAYOUT, 'section:new', false)
const T1 = '2026-10-22T08:00:00Z'
const T2 = '2026-10-22T09:00:00Z'

function fakeRemote(saved: SavedLayout | Error) {
  let current = saved
  const remote = {
    load: vi.fn(() =>
      current instanceof Error ? Promise.reject(current) : Promise.resolve(current),
    ),
    save: vi.fn((layout: Record<string, unknown>) => {
      current = { layout, updated_at: T2 }
      return Promise.resolve(current)
    }),
    clear: vi.fn(() => {
      current = { layout: null, updated_at: null }
      return Promise.resolve()
    }),
  } satisfies RemoteLayoutStore
  return remote
}

describe('home layout follows the account', () => {
  it('takes the server copy when it changed since this browser last synced', () => {
    const plan = reconcileLayout(
      hidden,
      { at: T1, dirty: true },
      { layout: { version: 1, ...moved }, updated_at: T2 },
    )
    expect(plan).toEqual({ kind: 'take', layout: moved, at: T2 })
  })

  it('pushes a local change the server has not seen yet', () => {
    expect(
      reconcileLayout(
        hidden,
        { at: T1, dirty: true },
        { layout: { version: 1, ...moved }, updated_at: T1 },
      ),
    ).toEqual({ kind: 'push' })
    expect(
      reconcileLayout(
        DEFAULT_LAYOUT,
        { at: T1, dirty: true },
        { layout: { version: 1, ...moved }, updated_at: T1 },
      ),
    ).toEqual({ kind: 'clear' })
  })

  it('moves an older local layout to an empty server once', () => {
    expect(
      reconcileLayout(moved, { at: null, dirty: true }, { layout: null, updated_at: null }),
    ).toEqual({
      kind: 'push',
    })
    expect(reconcileLayout(DEFAULT_LAYOUT, { at: null, dirty: false }, {})).toEqual({
      kind: 'keep',
    })
  })

  it('follows a reset made on another device', () => {
    expect(
      reconcileLayout(moved, { at: T1, dirty: false }, { layout: null, updated_at: null }),
    ).toEqual({
      kind: 'take',
      layout: DEFAULT_LAYOUT,
      at: null,
    })
  })

  it('treats a layout saved before syncing existed as unsent', () => {
    writeLayout('old', moved)
    expect(readSync('old')).toEqual({ at: null, dirty: true })
    expect(readSync('nobody')).toEqual({ at: null, dirty: false })
  })

  it('shows the local copy first, then the newer server copy', async () => {
    writeLayout('dana', hidden)
    writeSync('dana', { at: T1, dirty: false })
    const remote = fakeRemote({ layout: { version: 1, ...moved }, updated_at: T2 })
    const { result } = renderHook(() => useHomeLayout('dana', remote))
    expect(result.current.layout).toEqual(hidden)
    await waitFor(() => expect(result.current.layout).toEqual(moved))
    expect(readLayout('dana')).toEqual(moved)
    expect(remote.save).not.toHaveBeenCalled()
  })

  it('migrates a local layout to an empty server, then saves changes after a pause', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    writeLayout('nora', moved)
    const remote = fakeRemote({ layout: null, updated_at: null })
    const { result } = renderHook(() => useHomeLayout('nora', remote))
    await waitFor(() => expect(remote.save).toHaveBeenCalledTimes(1))
    expect(remote.save.mock.calls[0]?.[0]).toEqual({ version: 1, ...moved })
    act(() => result.current.update(hidden))
    act(() => result.current.update(moved))
    expect(remote.save).toHaveBeenCalledTimes(1)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LAYOUT_SAVE_DELAY_MS)
    })
    expect(remote.save).toHaveBeenCalledTimes(2)
    await waitFor(() => expect(readSync('nora')).toEqual({ at: T2, dirty: false }))
    act(() => result.current.update(DEFAULT_LAYOUT))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(remote.clear).toHaveBeenCalledTimes(1)
    vi.useRealTimers()
  })

  it('stays on this browser when the server has no layouts', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const remote = fakeRemote(new Error('501'))
    const { result } = renderHook(() => useHomeLayout('admin', remote))
    await waitFor(() => expect(remote.load).toHaveBeenCalled())
    act(() => result.current.update(moved))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LAYOUT_SAVE_DELAY_MS * 2)
    })
    expect(remote.save).not.toHaveBeenCalled()
    expect(readLayout('admin')).toEqual(moved)
    expect(readSync('admin').dirty).toBe(true)
    vi.useRealTimers()
  })

  it('follows a change another tab made in this browser and does not save it again', async () => {
    writeSync('tabs', { at: T1, dirty: false })
    const remote = fakeRemote({ layout: null, updated_at: T1 })
    const { result } = renderHook(() => useHomeLayout('tabs', remote))
    await waitFor(() => expect(remote.load).toHaveBeenCalled())
    writeLayout('tabs', moved)
    act(() => {
      window.dispatchEvent(new StorageEvent('storage', { key: layoutKey('tabs') }))
    })
    expect(result.current.layout).toEqual(moved)
    expect(remote.save).not.toHaveBeenCalled()
  })

  it('re-applies its own change on top of a newer save from elsewhere', async () => {
    const server = { layout: { version: 1, ...hidden } as Record<string, unknown>, at: T1 }
    const conflict = Object.assign(new Error('409'), { status: 409 })
    const remote = {
      load: vi.fn(() => Promise.resolve({ layout: server.layout, updated_at: server.at })),
      save: vi.fn((layout: Record<string, unknown>, base: string | null) => {
        if (base !== server.at) return Promise.reject(conflict)
        server.layout = layout
        server.at = base === T1 ? T2 : '2026-10-22T10:00:00Z'
        return Promise.resolve({ layout, updated_at: server.at })
      }),
      clear: vi.fn(() => Promise.resolve()),
    } satisfies RemoteLayoutStore
    const { result } = renderHook(() => useHomeLayout('race', remote))
    await waitFor(() => expect(result.current.layout).toEqual(hidden))
    server.layout = { version: 1, ...toggled(hidden, 'section:needs', false) }
    server.at = T2
    vi.useFakeTimers({ shouldAdvanceTime: true })
    act(() => result.current.update(widened(hidden, 'pickup', 'half')))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LAYOUT_SAVE_DELAY_MS)
    })
    await waitFor(() => expect(remote.save).toHaveBeenCalledTimes(2))
    const saved = remote.save.mock.calls[1]?.[0] as Record<string, unknown>
    expect(saved.sections).toEqual({ new: false, needs: false })
    expect(saved.widths).toEqual({ pickup: 'half' })
    expect(result.current.layout.sections).toEqual({ new: false, needs: false })
    vi.useRealTimers()
  })

  it('merges only what this browser changed', () => {
    const local = widened(hidden, 'pickup', 'half')
    const server = toggled(DEFAULT_LAYOUT, 'section:needs', false)
    expect(mergeLayout(hidden, local, server)).toEqual({
      sections: { needs: false },
      today: {},
      widths: { pickup: 'half' },
    })
  })

  it('keeps trying after a failed save and again when the network returns', async () => {
    const remote = fakeRemote({ layout: null, updated_at: null })
    let fail = 2
    const save = remote.save.getMockImplementation()!
    remote.save.mockImplementation((layout: Record<string, unknown>) =>
      fail-- > 0 ? Promise.reject(new Error('offline')) : save(layout),
    )
    const { result } = renderHook(() => useHomeLayout('flaky', remote))
    await waitFor(() => expect(remote.load).toHaveBeenCalled())
    vi.useFakeTimers({ shouldAdvanceTime: true })
    act(() => result.current.update(moved))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(LAYOUT_SAVE_DELAY_MS)
    })
    expect(remote.save).toHaveBeenCalledTimes(1)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(RETRY_DELAYS_MS[0]!)
    })
    expect(remote.save).toHaveBeenCalledTimes(2)
    act(() => {
      window.dispatchEvent(new Event('online'))
    })
    await waitFor(() => expect(remote.save).toHaveBeenCalledTimes(3))
    await waitFor(() => expect(readSync('flaky')).toEqual({ at: T2, dirty: false }))
    vi.useRealTimers()
  })

  it('keeps a change made before the saved layout arrived', async () => {
    let answer: (saved: SavedLayout) => void = () => undefined
    const remote = fakeRemote({ layout: null, updated_at: null })
    remote.load.mockImplementation(() => new Promise<SavedLayout>((done) => (answer = done)))
    writeSync('early', { at: T1, dirty: false })
    const { result } = renderHook(() => useHomeLayout('early', remote))
    act(() => result.current.update(hidden))
    await act(async () => answer({ layout: { version: 1, ...moved }, updated_at: T2 }))
    await waitFor(() => expect(remote.save).toHaveBeenCalledTimes(1))
    expect(result.current.layout).toEqual({ ...moved, sections: { new: false } })
  })
})

describe('layout presets', () => {
  const start = toggled(toggled(DEFAULT_LAYOUT, 'section:new', false), 'runs', false)
  it.each(LAYOUT_PRESETS.map((preset) => ({ key: preset.key, order: preset.order })))(
    'applies the $key preset, keeps Today sources and marks it as current',
    ({ key, order }) => {
      const next = withPreset(start, key)
      expect(sectionOrder(next)).toEqual(order)
      expect(sectionOn(next, 'new')).toBe(true)
      expect(next.today).toEqual({ runs: false })
      expect(presetOf(next)).toBe(key)
      expect(presetOf(start)).toBeUndefined()
    },
  )
})
