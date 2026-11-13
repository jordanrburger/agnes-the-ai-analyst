import { describe, expect, it, vi } from 'vitest'
import { viewerMenu, type MenuHandlers } from './bar'
import type { ArtifactView } from './api'

const artifact = {
  id: 'a1',
  url: 'https://artifacts.example.com/p/a1',
  status: 'draft',
} as ArtifactView

const handlers = (over: Partial<MenuHandlers> = {}): MenuHandlers => ({
  narrow: false,
  brand: 'Agnes',
  copy: vi.fn(),
  watch: vi.fn(),
  settings: vi.fn(),
  rename: vi.fn(),
  rotate: vi.fn(),
  setPassword: vi.fn(),
  clearPassword: vi.fn(),
  trash: vi.fn(),
  purge: vi.fn(),
  ...over,
})

const labels = (items: ReturnType<typeof viewerMenu>) => items.map((i) => i.label)

describe('space menu item', () => {
  it('offers to make an editor’s artifact a space homepage', () => {
    const open = vi.fn()
    const items = viewerMenu(
      artifact,
      { level: 'manage' } as never,
      handlers({ space: { isSpace: false, open } }),
    )
    const item = items.find((i) => i.label === 'Use as space homepage…')
    item?.onSelect?.()
    expect(open).toHaveBeenCalled()
  })

  it('names the settings once the artifact is a space', () => {
    const items = viewerMenu(
      artifact,
      { level: 'owner' } as never,
      handlers({ space: { isSpace: true, open: vi.fn() } }),
    )
    expect(labels(items)).toContain('Space settings…')
  })

  it('stays out of the menu for readers and when spaces are off', () => {
    const spaceLabels = ['Space settings…', 'Use as space homepage…']
    for (const isSpace of [true, false]) {
      const reader = labels(
        viewerMenu(
          artifact,
          { level: 'read' } as never,
          handlers({ space: { isSpace, open: vi.fn() } }),
        ),
      )
      expect(reader.filter((l) => spaceLabels.includes(l))).toEqual([])
    }
    const off = labels(viewerMenu(artifact, { level: 'manage' } as never, handlers()))
    expect(off.filter((l) => spaceLabels.includes(l))).toEqual([])
  })
})

describe('offer ownership menu item', () => {
  it('opens the offer dialog for the owner', () => {
    const open = vi.fn()
    const items = viewerMenu(
      artifact,
      { level: 'owner' } as never,
      handlers({ offer: { open, review: vi.fn(), waiting: false } }),
    )
    const item = items.find((i) => i.label === 'Offer ownership…')
    item?.onSelect?.()
    expect(open).toHaveBeenCalled()
  })

  it('opens Settings › Ownership while an offer waits', () => {
    const open = vi.fn()
    const review = vi.fn()
    const items = viewerMenu(
      artifact,
      { level: 'owner' } as never,
      handlers({ offer: { open, review, waiting: true } }),
    )
    expect(labels(items)).not.toContain('Offer ownership…')
    const item = items.find((i) => i.label === 'Ownership offer waiting…')
    expect(item?.disabled).toBeFalsy()
    item?.onSelect?.()
    expect(review).toHaveBeenCalled()
    expect(open).not.toHaveBeenCalled()
  })

  it('stays out of the menu without a handler or in the trash', () => {
    const none = labels(viewerMenu(artifact, { level: 'owner' } as never, handlers()))
    expect(none).not.toContain('Offer ownership…')
    const trashed = labels(
      viewerMenu(
        { ...artifact, status: 'trashed' } as ArtifactView,
        { level: 'owner' } as never,
        handlers({ offer: { open: vi.fn(), review: vi.fn(), waiting: false } }),
      ),
    )
    expect(trashed).not.toContain('Offer ownership…')
  })
})
