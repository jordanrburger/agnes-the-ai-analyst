import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  useSavedViews,
  useViewDrafts,
  type SavedView,
  type SavedViewsConfig,
  type ViewDraftsConfig,
} from './savedViews'

interface Search {
  status?: string
  q?: string
}
type Display = { group: boolean }

const CONFIG: SavedViewsConfig<Search, Display> = {
  storageKey: 'test.views',
  parse: ({ search, display }) => ({
    search: (search ?? {}) as Search,
    display: { group: (display as Display | undefined)?.group === true },
  }),
  viewSearch: ({ q: _q, ...rest }) => rest,
}

beforeEach(() => window.localStorage.clear())

describe('useSavedViews', () => {
  it('creates a view without the query, stores it and reads it back', () => {
    const first = renderHook(() => useSavedViews(CONFIG))
    let created: ReturnType<typeof first.result.current.create> | undefined
    act(() => {
      created = first.result.current.create(
        { name: 'Finals', description: '' },
        { status: 'final', q: 'kpi' },
        { group: true },
      )
    })
    expect(created?.stored).toBe(true)
    expect(created?.view.search).toEqual({ status: 'final' })
    expect(created?.view.description).toBeUndefined()
    const second = renderHook(() => useSavedViews(CONFIG))
    expect(second.result.current.views.map((v) => v.name)).toEqual(['Finals'])
    expect(second.result.current.views[0]?.display).toEqual({ group: true })
  })

  it('keeps every view of the visit when the browser refuses to store them', () => {
    const refuse = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    const { result } = renderHook(() => useSavedViews(CONFIG))
    act(() => void result.current.create({ name: 'Mine' }, {}, { group: false }))
    act(() => void result.current.create({ name: 'Team' }, {}, { group: false }))
    expect(result.current.views.map((v) => v.name)).toEqual(['Mine', 'Team'])
    refuse.mockRestore()
  })

  it('adds to views another tab saved meanwhile instead of overwriting them', () => {
    const tabA = renderHook(() => useSavedViews(CONFIG))
    const tabB = renderHook(() => useSavedViews(CONFIG))
    act(() => void tabA.result.current.create({ name: 'Mine' }, {}, { group: false }))
    act(() => void tabB.result.current.create({ name: 'Team' }, {}, { group: false }))
    const reloaded = renderHook(() => useSavedViews(CONFIG))
    expect(reloaded.result.current.views.map((v) => v.name)).toEqual(['Mine', 'Team'])
  })

  it('updates, removes and restores a view at its old position', () => {
    const { result } = renderHook(() => useSavedViews(CONFIG))
    let a = ''
    act(() => {
      a = result.current.create({ name: 'A' }, {}, { group: false }).view.id
      result.current.create({ name: 'B' }, {}, { group: false })
    })
    act(() => void result.current.update(a, { name: 'A2', search: { status: 'draft', q: 'x' } }))
    expect(result.current.views[0]).toMatchObject({ name: 'A2', search: { status: 'draft' } })
    const removed = result.current.views[0]!
    act(() => void result.current.remove(a))
    expect(result.current.views.map((v) => v.name)).toEqual(['B'])
    act(() => void result.current.restore(removed, 0))
    expect(result.current.views.map((v) => v.name)).toEqual(['A2', 'B'])
  })
})

describe('useViewDrafts', () => {
  const views: SavedView<Search, Display>[] = [
    { id: 'v1', name: 'A', search: { status: 'final' }, display: { group: false } },
  ]
  const base = {
    views,
    baseDisplay: { group: false },
    onBaseDisplay: () => {},
    viewSearch: CONFIG.viewSearch,
    sameSearch: (a: Search, b: Search) => a.status === b.status,
    sameDisplay: (a: Display, b: Display) => a.group === b.group,
    defaultChanged: (s: Search) => Boolean(s.status),
  }

  it('flags the open view as changed and keeps its draft when you leave it', () => {
    const { result, rerender } = renderHook((props) => useViewDrafts<Search, Display>(props), {
      initialProps: {
        ...base,
        activeId: 'v1',
        search: { status: 'draft' },
      } as ViewDraftsConfig<Search, Display>,
    })
    expect(result.current.viewChanged).toBe(true)
    expect([...result.current.changedIds]).toEqual(['v1'])
    act(() => result.current.leaveView())
    rerender({ ...base, activeId: undefined, search: {} })
    expect([...result.current.changedIds]).toEqual(['v1'])
    expect(result.current.draftSearch('v1')).toEqual({ status: 'draft' })
    act(() => result.current.clearDraft('v1'))
    expect(result.current.changedIds.size).toBe(0)
  })

  it('edits display as a draft of the open view, and as the base when no view is open', () => {
    const baseCalls: Display[] = []
    const { result } = renderHook(() =>
      useViewDrafts<Search, Display>({
        ...base,
        activeId: 'v1',
        search: { status: 'final' },
        onBaseDisplay: (d) => baseCalls.push(d),
      }),
    )
    act(() => result.current.setDisplay({ group: true }))
    expect(result.current.display).toEqual({ group: true })
    expect(baseCalls).toEqual([])
    const plain = renderHook(() =>
      useViewDrafts<Search, Display>({
        ...base,
        activeId: undefined,
        search: {},
        onBaseDisplay: (d) => baseCalls.push(d),
      }),
    )
    act(() => plain.result.current.setDisplay({ group: true }))
    expect(baseCalls).toEqual([{ group: true }])
  })
})
